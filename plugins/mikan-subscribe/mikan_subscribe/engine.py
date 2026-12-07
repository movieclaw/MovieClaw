"""RSS 定时轮询引擎：串行拉取加抖动、ETag 条件请求、增量过滤、v1/v2 收敛与投递入队。"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from .config import Settings
from .delivery import MAX_CROSS_ROUND_RETRIES
from .mikan import TmdbSeasonMap, fetch_rss, fetch_tmdb_season_map
from .models import DeliverRequestedEvent, DeliveryFinishedEvent, RssItem, Subscription
from .parser import check_keywords, parse_episode, pick_best_revisions
from .storage import MikanStore

JOB_TYPE_DELIVER = "mikan-subscribe:deliver"
JITTER_MIN_SECONDS = 1.0
JITTER_MAX_SECONDS = 2.0
_SUBGROUP_TAG_RE = re.compile(r"^\s*[\[\【]([^\]\】]{1,60})[\]\】]")


def _extract_subgroup_tag(title: str) -> str:
    match = _SUBGROUP_TAG_RE.match(str(title or ""))
    return match.group(1).strip().casefold() if match else ""


def resolve_season_episode_detail(
    sub: Subscription,
    raw_episode: int,
    *,
    tmdb_seasons: TmdbSeasonMap | None = None,
    strict_season_check: bool = True,
) -> tuple[tuple[int, int] | None, str]:
    """将蜜柑解析出的集号换算为 ``((season, episode), reason)``，无法确定时返回 ``(None, 原因说明)``。"""
    if raw_episode <= 0:
        return None, "season_unresolved"

    # 严格季号存在性校验：TMDB / 宿主元数据明确只有 N 季而订阅指定了不存在的 M 季时拒绝
    if (
        strict_season_check
        and sub.season is not None
        and sub.season >= 1
        and tmdb_seasons is not None
    ):
        known = tmdb_seasons.known_season_count
        if known is not None and sub.season > known:
            return (
                None,
                f"TMDB 显示只有 {known} 季，season={sub.season} 不可用，请用绝对集号或等元数据补齐",
            )

    # 1a) 手动偏移覆盖
    if sub.episode_offset != 0:
        if sub.season is None:
            return None, "season_unresolved"
        mapped = raw_episode + sub.episode_offset
        return ((sub.season, mapped), "") if mapped >= 1 else (None, "season_unresolved")

    # 1b) 手动固定季号覆盖（offset == 0）
    if sub.season is not None:
        if sub.season == 0:
            return (0, raw_episode), ""
        if tmdb_seasons is not None and tmdb_seasons.seasons and sub.season >= 2:
            regular = {s: c for s, c in tmdb_seasons.seasons.items() if s >= 1}
            prior_seasons = list(range(1, sub.season))
            if prior_seasons and all(regular.get(s, 0) > 0 for s in prior_seasons):
                prev_total = sum(regular[s] for s in prior_seasons)
                this_count = regular.get(sub.season, 0)
                later_has_positive = any(c > 0 for s, c in regular.items() if s > sub.season)
                if this_count == 0 and not later_has_positive and tmdb_seasons.total_episodes:
                    inferred = tmdb_seasons.total_episodes - prev_total
                    if inferred > 0:
                        this_count = inferred
                if raw_episode > prev_total:
                    mapped = raw_episode - prev_total
                    return (sub.season, mapped), ""
                if sub.season in regular and this_count > 0:
                    return (sub.season, raw_episode), ""
                return None, "season_unresolved"
        return (sub.season, raw_episode), ""

    # 2) 纯自动换算（season is None）
    if sub.tmdb_id is None or tmdb_seasons is None:
        return None, "season_unresolved"

    if not tmdb_seasons.seasons:
        # 宿主 extent_label 明确只有 1 季（如「1 季」/「1 Season」）时，直接按 S01E{raw} 映射
        if tmdb_seasons.season_count == 1:
            return (1, raw_episode), ""
        return None, "season_unresolved"

    regular_list = sorted((s, c) for s, c in tmdb_seasons.seasons.items() if s >= 1)
    if not regular_list:
        return None, "season_unresolved"
    # 末季集数缺失（0）时尝试用 total_episodes - 前面各季集数 推算
    last_s, last_c = regular_list[-1]
    if last_c == 0 and tmdb_seasons.total_episodes:
        known_prev = [c for _, c in regular_list[:-1]]
        if all(c > 0 for c in known_prev):
            inferred = tmdb_seasons.total_episodes - sum(known_prev)
            if inferred > 0:
                regular_list[-1] = (last_s, inferred)

    acc = 0
    for s, c in regular_list:
        if c <= 0:
            return None, "season_unresolved"
        if acc < raw_episode <= acc + c:
            return (s, raw_episode - acc), ""
        acc += c
    return None, "season_unresolved"


def resolve_season_episode(
    sub: Subscription,
    raw_episode: int,
    *,
    tmdb_seasons: TmdbSeasonMap | None = None,
    strict_season_check: bool = True,
) -> tuple[int, int] | None:
    """将蜜柑解析出的集号换算为 ``(season, episode)``，无法确定时返回 ``None``（不猜 season=1）。"""
    resolved, _ = resolve_season_episode_detail(
        sub,
        raw_episode,
        tmdb_seasons=tmdb_seasons,
        strict_season_check=strict_season_check,
    )
    return resolved


def evaluate_rss_items(
    sub: Subscription,
    items: list[RssItem],
    *,
    global_exclude: list[str],
    season_episodes: dict[str, dict],
    seen_btihs: dict[str, dict],
    now: int | None = None,
    same_episode_policy: str = "first_only",
    tmdb_seasons: TmdbSeasonMap | None = None,
    season_episodes_by_season: dict[int, dict[str, dict]] | None = None,
    strict_season_check: bool = True,
    max_event_retries: int | None = None,
) -> tuple[list[dict], list[dict]]:
    """纯函数评估 RSS 条目：返回 ``(to_deliver_list, skipped_list)``。"""
    current_ts = int(time.time()) if now is None else now
    merged_exclude = list(dict.fromkeys([*global_exclude, *sub.exclude_keywords]))

    skipped: list[dict] = []
    parsed_candidates: list[tuple[tuple[int, int], int, RssItem]] = []

    for item in items:
        seen = seen_btihs.get(item.btih)
        if seen is not None:
            st = seen.get("status")
            if st in ("delivered", "queued", "pending", "failed", "give_up"):
                continue
            if st == "retry_pending":
                attempts = int(seen.get("attempts") or 0)
                next_retry_at = int(seen.get("next_retry_at") or 0)
                if max_event_retries is not None and seen.get("via") == "pan-deliver":
                    if attempts >= max_event_retries:
                        continue
                elif attempts > MAX_CROSS_ROUND_RETRIES:
                    continue
                if current_ts < next_retry_at:
                    continue

        kw_reason = check_keywords(
            item.title,
            include_keywords=sub.include_keywords,
            exclude_keywords=merged_exclude,
            exclude_batch=sub.exclude_batch,
        )
        if kw_reason:
            skipped.append({"item": item, "reason": kw_reason})
            continue

        parsed = parse_episode(item.title)
        if parsed is None:
            skipped.append({"item": item, "reason": "无法识别集号"})
            continue
        if parsed.is_batch:
            skipped.append({"item": item, "reason": "命中合集过滤"})
            continue
        if parsed.is_special:
            skipped.append({"item": item, "reason": "非正片/特别篇跳过"})
            continue

        resolved, detail_reason = resolve_season_episode_detail(
            sub,
            parsed.raw_episode,
            tmdb_seasons=tmdb_seasons,
            strict_season_check=strict_season_check,
        )
        if resolved is None:
            skipped.append(
                {
                    "item": item,
                    "code": "season_unresolved",
                    "reason": detail_reason or "season_unresolved",
                    "raw_episode": parsed.raw_episode,
                }
            )
            continue

        target_season, target_ep = resolved
        if target_ep < sub.start_episode or target_ep <= 0:
            skipped.append(
                {
                    "item": item,
                    "reason": f"目标集号 S{target_season:02d}E{target_ep:02d} 低于起始集 E{sub.start_episode:02d}",
                    "season": target_season,
                    "episode": target_ep,
                }
            )
            continue

        parsed_candidates.append(((target_season, target_ep), parsed.revision, item))

    # 同批次收敛：first_only 每集只取最高版本；allow_alternatives 允许不同字幕组同集各自保留最高版本
    if same_episode_policy == "allow_alternatives":
        best_by_ep_group: dict[tuple[int, int, str], tuple[tuple[int, int], int, RssItem]] = {}
        for se_key, rev, item in parsed_candidates:
            key = (se_key[0], se_key[1], _extract_subgroup_tag(item.title) or item.btih)
            cur = best_by_ep_group.get(key)
            if cur is None or rev > cur[1]:
                best_by_ep_group[key] = (se_key, rev, item)
        best_per_ep = sorted(best_by_ep_group.values(), key=lambda x: (x[0][0], x[0][1], x[2].btih))
    else:
        best_by_se: dict[tuple[int, int], tuple[tuple[int, int], int, RssItem]] = {}
        for se_key, rev, item in parsed_candidates:
            cur = best_by_se.get(se_key)
            if cur is None or rev > cur[1]:
                best_by_se[se_key] = (se_key, rev, item)
        best_per_ep = sorted(best_by_se.values(), key=lambda x: x[0])

    to_deliver: list[dict] = []
    for (target_season, target_ep), revision, item in best_per_ep:
        ep_key = f"{target_ep:02d}"
        if season_episodes_by_season is not None:
            eps_for_season = season_episodes_by_season.get(target_season) or {}
        elif sub.season is None or sub.season == target_season:
            eps_for_season = season_episodes
        else:
            eps_for_season = {}
        existing = eps_for_season.get(ep_key)
        replace_existing = False
        if existing and existing.get("status") in ("delivered", "pending"):
            if same_episode_policy == "allow_alternatives":
                pass
            elif existing.get("status") == "pending":
                skipped.append(
                    {
                        "item": item,
                        "reason": f"S{target_season:02d}E{target_ep:02d} 正在等待投递回执（pending），跳过重复投递",
                        "season": target_season,
                        "episode": target_ep,
                    }
                )
                continue
            else:
                old_rev = int(existing.get("revision") or 1)
                existing_tag = str(
                    existing.get("subgroup_tag")
                    or _extract_subgroup_tag(str(existing.get("raw_title") or ""))
                )
                incoming_tag = _extract_subgroup_tag(item.title)
                same_group = bool(sub.subgroup_id) or (bool(existing_tag) and existing_tag == incoming_tag)
                if revision > old_rev and same_group:
                    replace_existing = True
                else:
                    skipped.append(
                        {
                            "item": item,
                            "reason": f"S{target_season:02d}E{target_ep:02d} 已投递（first_only 策略跳过其他版本）",
                            "season": target_season,
                            "episode": target_ep,
                        }
                    )
                    continue

        to_deliver.append(
            {
                "sub_id": sub.id,
                "category": sub.category,
                "season": target_season,
                "episode": target_ep,
                "revision": revision,
                "btih": item.btih,
                "magnet": item.magnet,
                "raw_title": item.title,
                "replace_existing": replace_existing,
            }
        )

    return to_deliver, skipped


def build_deliver_request(
    sub: Subscription,
    task: dict[str, Any],
    settings: Settings,
    log: logging.Logger | None = None,
) -> DeliverRequestedEvent:
    """将发现的新集构造为与 pan-deliver DeliveryNote 对齐的事件载荷。"""
    raw_target = (sub.target_dir_id or "").strip() or settings.resolve_target_dir(sub.category)
    target_directory_id: str | None = None
    if raw_target:
        if raw_target.isdecimal():
            target_directory_id = raw_target
        elif log is not None:
            log.warning(
                "《%s》目标目录 %r 不是纯数字 115 CID，事件投递将省略 target_directory_id（由 pan-deliver 默认目录兜底）",
                sub.title,
                raw_target,
            )
    library_id = sub.library_id if sub.library_id is not None else settings.resolve_library_id(sub.category)
    raw_poster = (sub.poster_url or "").strip()
    poster_url = raw_poster if raw_poster.startswith(("http://", "https://")) else None
    season_val = task.get("season") if task.get("season") is not None else sub.season
    ep_val = task.get("episode")
    rev_val = task.get("revision")
    return DeliverRequestedEvent(
        link=str(task["magnet"]),
        title=sub.title,
        media_type="tv",
        year=sub.year,
        tmdb_id=sub.tmdb_id,
        target_directory_id=target_directory_id,
        poster_url=poster_url,
        directory_name=sub.show_dir_name(),
        season=int(season_val) if season_val is not None else None,
        episode=int(ep_val) if ep_val is not None else None,
        revision=int(rev_val) if rev_val is not None else None,
        library_id=library_id,
    )


async def poll_once(
    mikan_store: MikanStore,
    settings: Settings,
    jobs: Any,
    client: httpx.AsyncClient,
    log: logging.Logger,
    *,
    jitter_fn: Callable[[], float] | None = None,
    sub_ids: list[str] | None = None,
    emit_deliver_request: Callable[[DeliverRequestedEvent], Awaitable[None]] | None = None,
    ops: Any = None,
    tmdb_season_resolver: Callable[[int], Awaitable[TmdbSeasonMap | None]] | None = None,
    now: int | None = None,
) -> dict:
    """串行轮询启用的订阅，按增量结果创建持久化投递任务或发布跨插件事件。"""
    started_at = int(time.time()) if now is None else int(now)
    if not settings.enabled and not sub_ids:
        return {
            "started_at": started_at,
            "finished_at": int(time.time()),
            "checked": 0,
            "not_modified": 0,
            "queued": 0,
            "skipped": 0,
            "errors": [],
            "disabled": True,
        }

    all_subs = await mikan_store.list_subscriptions()
    if sub_ids:
        wanted = set(sub_ids)
        targets = [s for s in all_subs if s.id in wanted]
    else:
        targets = [s for s in all_subs if s.enabled and not s.completed]

    global_exclude = settings.exclude_keywords()
    checked = 0
    not_modified = 0
    queued = 0
    skipped_count = 0
    errors: list[str] = []
    tmdb_cache: dict[int, TmdbSeasonMap | None] = {}

    for idx, sub in enumerate(targets):
        if idx > 0:
            delay = jitter_fn() if jitter_fn is not None else random.uniform(JITTER_MIN_SECONDS, JITTER_MAX_SECONDS)
            if delay > 0:
                await asyncio.sleep(delay)

        checked += 1
        poll_ts = int(time.time()) if now is None else int(now)
        timed_out = await reconcile_timed_out_pendings(mikan_store, settings, sub, log, now=poll_ts)
        cache = await mikan_store.get_feed_cache(sub.id)
        try:
            items, new_etag, new_lm, is_304 = await fetch_rss(
                client,
                sub.rss_url,
                etag="" if timed_out > 0 else str(cache.get("etag") or ""),
                last_modified="" if timed_out > 0 else str(cache.get("last_modified") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            msg = f"《{sub.title}》RSS 拉取失败：{exc}"
            log.warning(msg)
            errors.append(msg)
            continue

        if is_304 or items is None:
            not_modified += 1
            continue

        if new_etag or new_lm:
            await mikan_store.set_feed_cache(sub.id, etag=new_etag, last_modified=new_lm)

        tmdb_seasons: TmdbSeasonMap | None = None
        need_tmdb_lookup = sub.tmdb_id is not None and (
            sub.season is None
            or (sub.season >= 2 and (sub.episode_offset == 0 or settings.strict_season_check))
        )
        if need_tmdb_lookup and sub.tmdb_id is not None:
            if sub.tmdb_id not in tmdb_cache:
                if tmdb_season_resolver is not None:
                    tmdb_cache[sub.tmdb_id] = await tmdb_season_resolver(sub.tmdb_id)
                elif ops is not None:
                    pref_lib = sub.library_id or settings.resolve_library_id(sub.category)
                    tmdb_cache[sub.tmdb_id] = await fetch_tmdb_season_map(
                        ops,
                        sub.tmdb_id,
                        preferred_library_ids=[pref_lib] if pref_lib else None,
                    )
                else:
                    tmdb_cache[sub.tmdb_id] = None
            tmdb_seasons = tmdb_cache[sub.tmdb_id]

        all_season_eps = await mikan_store.get_all_season_episodes(sub.id, hint_season=sub.season)
        season_eps = all_season_eps.get(sub.season, {}) if sub.season is not None else {}
        seen_btihs = await mikan_store.get_seen_btihs(sub.id)
        to_deliver, skipped = evaluate_rss_items(
            sub,
            items,
            global_exclude=global_exclude,
            season_episodes=season_eps,
            seen_btihs=seen_btihs,
            now=poll_ts,
            same_episode_policy=settings.same_episode_policy,
            tmdb_seasons=tmdb_seasons,
            season_episodes_by_season=all_season_eps,
            strict_season_check=settings.strict_season_check,
            max_event_retries=settings.max_event_retries,
        )
        skipped_count += len(skipped)

        now_ts = int(time.time()) if now is None else int(now)
        for skip_entry in skipped:
            if skip_entry.get("code") == "season_unresolved":
                s_item: RssItem = skip_entry["item"]
                raw_ep = skip_entry.get("raw_episode")
                skip_reason = str(skip_entry.get("reason") or "season_unresolved")
                log.warning(
                    "《%s》第 %s 集无法投递（season_unresolved）：%s [%s]",
                    sub.title,
                    raw_ep,
                    skip_reason,
                    s_item.title,
                )
                await mikan_store.record_history(
                    sub.id,
                    f"unresolved:e{raw_ep}:{s_item.btih[:8]}",
                    {
                        "title": sub.title,
                        "season": sub.season,
                        "episode": raw_ep,
                        "revision": 1,
                        "subgroup": sub.subgroup_name,
                        "raw_title": s_item.title,
                        "btih": s_item.btih,
                        "status": "season_unresolved",
                        "reason": skip_reason,
                        "at": now_ts,
                    },
                )

        use_event_handoff = settings.delivery_mode == "event" and emit_deliver_request is not None
        for task in to_deliver:
            target_season = int(task["season"])
            ep = task["episode"]
            btih = task["btih"]
            if use_event_handoff:
                assert emit_deliver_request is not None
                event_payload = build_deliver_request(sub, task, settings, log=log)
                try:
                    await emit_deliver_request(event_payload)
                except Exception as exc:  # noqa: BLE001
                    msg = f"《{sub.title}》S{target_season:02d}E{ep:02d} 发送投递事件失败：{exc}"
                    log.warning(msg)
                    errors.append(msg)
                    continue
                queued += 1
                prev = seen_btihs.get(btih) or {}
                attempts = int(prev.get("attempts") or 0) + 1
                subgroup_tag = _extract_subgroup_tag(task["raw_title"])
                await mikan_store.mark_episode(
                    sub,
                    ep,
                    {
                        "season": target_season,
                        "episode": ep,
                        "revision": task["revision"],
                        "btih": btih,
                        "raw_title": task["raw_title"],
                        "subgroup_tag": subgroup_tag,
                        "status": "pending",
                        "attempts": attempts,
                        "via": "pan-deliver",
                        "pending_since": now_ts,
                        "queued_at": now_ts,
                    },
                    season=target_season,
                )
                await mikan_store.update_seen_btih(
                    sub.id,
                    btih,
                    {
                        "btih": btih,
                        "season": target_season,
                        "episode": ep,
                        "revision": task["revision"],
                        "raw_title": task["raw_title"],
                        "subgroup_tag": subgroup_tag,
                        "status": "pending",
                        "attempts": attempts,
                        "via": "pan-deliver",
                        "pending_since": now_ts,
                        "updated_at": now_ts,
                    },
                )
                await mikan_store.record_history(
                    sub.id,
                    f"s{target_season:02d}e{ep:02d}:{btih[:8]}",
                    {
                        "title": sub.title,
                        "season": target_season,
                        "episode": ep,
                        "revision": task["revision"],
                        "subgroup": sub.subgroup_name,
                        "raw_title": task["raw_title"],
                        "btih": btih,
                        "status": "pending",
                        "attempts": attempts,
                        "via": "pan-deliver",
                        "pending_since": now_ts,
                        "at": now_ts,
                    },
                )
                continue

            dedupe_key = f"{sub.id}:s{target_season:02d}e{ep:02d}:{btih}"
            subject = f"{sub.title} S{target_season:02d}E{ep:02d}"
            ref = await jobs.create(
                JOB_TYPE_DELIVER,
                input=task,
                subject=subject,
                dedupe_key=dedupe_key,
            )
            if ref.created:
                queued += 1
                prev = seen_btihs.get(btih) or {}
                await mikan_store.update_seen_btih(
                    sub.id,
                    btih,
                    {
                        "btih": btih,
                        "season": target_season,
                        "episode": ep,
                        "revision": task["revision"],
                        "status": "queued",
                        "attempts": int(prev.get("attempts") or 0),
                        "job_id": ref.id,
                        "updated_at": now_ts,
                    },
                )
                await mikan_store.record_history(
                    sub.id,
                    f"s{target_season:02d}e{ep:02d}:{btih[:8]}",
                    {
                        "title": sub.title,
                        "season": target_season,
                        "episode": ep,
                        "revision": task["revision"],
                        "subgroup": sub.subgroup_name,
                        "raw_title": task["raw_title"],
                        "btih": btih,
                        "status": "queued",
                        "job_id": ref.id,
                        "at": now_ts,
                    },
                )

    stat = {
        "started_at": started_at,
        "finished_at": int(time.time()),
        "checked": checked,
        "not_modified": not_modified,
        "queued": queued,
        "skipped": skipped_count,
        "errors": errors[:10],
    }
    await mikan_store.set_last_run(stat)
    return stat


async def reconcile_timed_out_pendings(
    mikan_store: MikanStore,
    settings: Settings,
    sub: Subscription,
    log: logging.Logger,
    *,
    now: int | None = None,
) -> int:
    """检查某条订阅下超时的 pending 记录，超过 ``pending_timeout_seconds`` 未收到回执时按失败回执回滚。"""
    current_now = int(time.time()) if now is None else int(now)
    timeout = int(settings.pending_timeout_seconds)
    timed_out = 0
    handled_btihs: set[str] = set()

    seen_btihs = await mikan_store.get_seen_btihs(sub.id)
    for btih, entry in list(seen_btihs.items()):
        if not isinstance(entry, dict) or entry.get("status") != "pending":
            continue
        pending_since = int(
            entry.get("pending_since") or entry.get("queued_at") or entry.get("updated_at") or 0
        )
        if pending_since <= 0:
            continue
        elapsed = current_now - pending_since
        if elapsed < timeout:
            continue
        handled_btihs.add(btih.lower())
        evt = DeliveryFinishedEvent(
            job_id=str(entry.get("job_id") or "pending-timeout"),
            btih=btih,
            status="failed",
            title=sub.title,
            season=int(entry["season"]) if entry.get("season") is not None else sub.season,
            episode=int(entry["episode"]) if entry.get("episode") is not None else None,
            error=f"pending_timeout ({elapsed}s >= {timeout}s)",
        )
        await handle_delivery_finished(mikan_store, settings, evt, log, sub_id=sub.id, now=current_now)
        timed_out += 1

    all_season_eps = await mikan_store.get_all_season_episodes(sub.id, hint_season=sub.season)
    for s_num, eps in all_season_eps.items():
        for ep_key, ep_row in list(eps.items()):
            if not isinstance(ep_row, dict) or ep_row.get("status") != "pending":
                continue
            row_btih = str(ep_row.get("btih") or "").strip().lower()
            if row_btih and row_btih in handled_btihs:
                continue
            pending_since = int(
                ep_row.get("pending_since") or ep_row.get("queued_at") or ep_row.get("updated_at") or 0
            )
            if pending_since <= 0:
                continue
            elapsed = current_now - pending_since
            if elapsed < timeout:
                continue
            ep_num = int(ep_row["episode"]) if ep_row.get("episode") is not None else int(ep_key)
            evt = DeliveryFinishedEvent(
                job_id=str(ep_row.get("job_id") or "pending-timeout"),
                btih=row_btih,
                status="failed",
                title=sub.title,
                season=int(ep_row["season"]) if ep_row.get("season") is not None else int(s_num),
                episode=ep_num,
                error=f"pending_timeout ({elapsed}s >= {timeout}s)",
            )
            await handle_delivery_finished(mikan_store, settings, evt, log, sub_id=sub.id, now=current_now)
            timed_out += 1

    return timed_out


async def handle_delivery_finished(
    mikan_store: MikanStore,
    settings: Settings,
    evt: DeliveryFinishedEvent,
    log: logging.Logger,
    *,
    sub_id: str | None = None,
    now: int | None = None,
) -> dict:
    """处理 ``pan-deliver.delivery-finished`` 终态回执：成功转 delivered，失败/取消回滚水位并在超限时标记 give_up。"""
    current_now = int(time.time()) if now is None else int(now)
    btih = (evt.btih or "").strip().lower()
    subs = await mikan_store.list_subscriptions()
    if sub_id is not None:
        subs = [s for s in subs if s.id == sub_id]
    matched_count = 0
    actions: list[str] = []

    for sub in subs:
        seen_btihs = await mikan_store.get_seen_btihs(sub.id)
        seen_entry = seen_btihs.get(btih) if btih else None
        if seen_entry is None:
            if btih or sub.title.strip().casefold() != (evt.title or "").strip().casefold():
                continue
            if evt.season is None or evt.episode is None:
                continue
            eps_for_s = await mikan_store.get_season_episodes(sub.id, evt.season)
            ep_row = eps_for_s.get(f"{evt.episode:02d}")
            if not ep_row or ep_row.get("status") != "pending":
                continue
            seen_entry = ep_row
            btih = str(ep_row.get("btih") or "").lower()

        if evt.status != "succeeded" and seen_entry.get("status") == "delivered":
            continue

        matched_count += 1
        target_season = (
            int(seen_entry["season"])
            if seen_entry.get("season") is not None
            else (evt.season if evt.season is not None else (sub.season if sub.season is not None else 1))
        )
        target_ep = (
            int(seen_entry["episode"])
            if seen_entry.get("episode") is not None
            else evt.episode
        )
        revision = int(seen_entry.get("revision") or 1)
        raw_title = str(seen_entry.get("raw_title") or evt.title)
        subgroup_tag = str(seen_entry.get("subgroup_tag") or _extract_subgroup_tag(raw_title))
        attempts = max(1, int(seen_entry.get("attempts") or 1))

        if evt.status == "succeeded":
            if target_ep is not None:
                await mikan_store.mark_episode(
                    sub,
                    target_ep,
                    {
                        "season": target_season,
                        "episode": target_ep,
                        "revision": revision,
                        "btih": btih,
                        "raw_title": raw_title,
                        "subgroup_tag": subgroup_tag,
                        "status": "delivered",
                        "job_id": evt.job_id,
                        "via": "pan-deliver",
                        "delivered_at": current_now,
                    },
                    season=target_season,
                )
            if btih:
                await mikan_store.update_seen_btih(
                    sub.id,
                    btih,
                    {
                        **seen_entry,
                        "btih": btih,
                        "season": target_season,
                        "episode": target_ep,
                        "status": "delivered",
                        "job_id": evt.job_id,
                        "via": "pan-deliver",
                        "updated_at": current_now,
                    },
                )
            if target_ep is not None:
                await mikan_store.record_history(
                    sub.id,
                    f"s{target_season:02d}e{target_ep:02d}:{(btih or evt.job_id)[:8]}",
                    {
                        "title": sub.title,
                        "season": target_season,
                        "episode": target_ep,
                        "revision": revision,
                        "subgroup": sub.subgroup_name,
                        "raw_title": raw_title,
                        "btih": btih,
                        "status": "delivered",
                        "job_id": evt.job_id,
                        "via": "pan-deliver",
                        "at": current_now,
                    },
                )
            actions.append("delivered")
            continue

        # failed / cancelled
        if attempts >= settings.max_event_retries:
            log.warning(
                "《%s》S%02dE%s（%s）连续 %d 次投递%s，达到最大重试次数（%d），标记 give_up：%s",
                sub.title,
                target_season,
                f"{target_ep:02d}" if target_ep is not None else "??",
                btih[:8],
                attempts,
                evt.status,
                settings.max_event_retries,
                evt.error,
            )
            if target_ep is not None:
                await mikan_store.mark_episode(
                    sub,
                    target_ep,
                    {
                        "season": target_season,
                        "episode": target_ep,
                        "revision": revision,
                        "btih": btih,
                        "raw_title": raw_title,
                        "subgroup_tag": subgroup_tag,
                        "status": "give_up",
                        "attempts": attempts,
                        "job_id": evt.job_id,
                        "error": evt.error,
                        "via": "pan-deliver",
                        "updated_at": current_now,
                    },
                    season=target_season,
                )
            if btih:
                await mikan_store.update_seen_btih(
                    sub.id,
                    btih,
                    {
                        **seen_entry,
                        "btih": btih,
                        "season": target_season,
                        "episode": target_ep,
                        "status": "give_up",
                        "attempts": attempts,
                        "job_id": evt.job_id,
                        "error": evt.error,
                        "via": "pan-deliver",
                        "updated_at": current_now,
                    },
                )
            if target_ep is not None:
                await mikan_store.record_history(
                    sub.id,
                    f"s{target_season:02d}e{target_ep:02d}:{(btih or evt.job_id)[:8]}",
                    {
                        "title": sub.title,
                        "season": target_season,
                        "episode": target_ep,
                        "revision": revision,
                        "subgroup": sub.subgroup_name,
                        "raw_title": raw_title,
                        "btih": btih,
                        "status": "give_up",
                        "attempts": attempts,
                        "job_id": evt.job_id,
                        "error": evt.error,
                        "via": "pan-deliver",
                        "at": current_now,
                    },
                )
            actions.append("give_up")
        else:
            log.warning(
                "《%s》S%02dE%s（%s）投递%s（第 %d/%d 次），回滚水位等待下轮重投：%s",
                sub.title,
                target_season,
                f"{target_ep:02d}" if target_ep is not None else "??",
                btih[:8],
                evt.status,
                attempts,
                settings.max_event_retries,
                evt.error,
            )
            if target_ep is not None:
                await mikan_store.clear_episode(
                    sub, target_ep, season=target_season, expected_btih=btih or None
                )
            if btih:
                await mikan_store.update_seen_btih(
                    sub.id,
                    btih,
                    {
                        **seen_entry,
                        "btih": btih,
                        "season": target_season,
                        "episode": target_ep,
                        "status": "retry_pending",
                        "attempts": attempts,
                        "next_retry_at": 0,
                        "job_id": evt.job_id,
                        "error": evt.error,
                        "via": "pan-deliver",
                        "updated_at": current_now,
                    },
                )
            if target_ep is not None:
                await mikan_store.record_history(
                    sub.id,
                    f"s{target_season:02d}e{target_ep:02d}:{(btih or evt.job_id)[:8]}",
                    {
                        "title": sub.title,
                        "season": target_season,
                        "episode": target_ep,
                        "revision": revision,
                        "subgroup": sub.subgroup_name,
                        "raw_title": raw_title,
                        "btih": btih,
                        "status": "retry_pending",
                        "attempts": attempts,
                        "job_id": evt.job_id,
                        "error": evt.error,
                        "via": "pan-deliver",
                        "at": current_now,
                    },
                )
            actions.append("rolled_back")

    return {"matched": matched_count, "actions": actions}
