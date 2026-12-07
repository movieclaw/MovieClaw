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
from .mikan import fetch_rss
from .models import DeliverRequestedEvent, RssItem, Subscription
from .parser import check_keywords, parse_episode, pick_best_revisions
from .storage import MikanStore

JOB_TYPE_DELIVER = "mikan-subscribe:deliver"
JITTER_MIN_SECONDS = 1.0
JITTER_MAX_SECONDS = 2.0
_SUBGROUP_TAG_RE = re.compile(r"^\s*[\[\【]([^\]\】]{1,60})[\]\】]")


def _extract_subgroup_tag(title: str) -> str:
    match = _SUBGROUP_TAG_RE.match(str(title or ""))
    return match.group(1).strip().casefold() if match else ""


def evaluate_rss_items(
    sub: Subscription,
    items: list[RssItem],
    *,
    global_exclude: list[str],
    season_episodes: dict[str, dict],
    seen_btihs: dict[str, dict],
    now: int | None = None,
    same_episode_policy: str = "first_only",
) -> tuple[list[dict], list[dict]]:
    """纯函数评估 RSS 条目：返回 ``(to_deliver_list, skipped_list)``。

    处理规则：
    1. BTIH 已成功 / 已永久失败 / 仍在重试冷却期 → 跳过；
    2. 合集过滤、全局+单番排除词、包含词过滤；
    3. 集号解析 + ``episode_offset`` + ``start_episode`` 判定；
    4. 同批次多版本（v1/v2）只保留最高版本；
    5. 与已落库集数水位比对：未落库则投递，已落库且 ``revision > existing_rev`` 则标记 ``replace_existing=True`` 洗版升级，否则跳过。
    """
    current_ts = int(time.time()) if now is None else now
    merged_exclude = list(dict.fromkeys([*global_exclude, *sub.exclude_keywords]))

    skipped: list[dict] = []
    parsed_candidates: list[tuple[int, int, RssItem]] = []

    for item in items:
        seen = seen_btihs.get(item.btih)
        if seen is not None:
            st = seen.get("status")
            if st in ("delivered", "queued", "failed"):
                continue
            if st == "retry_pending":
                attempts = int(seen.get("attempts") or 0)
                next_retry_at = int(seen.get("next_retry_at") or 0)
                if attempts > MAX_CROSS_ROUND_RETRIES:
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

        target_ep = parsed.raw_episode + sub.episode_offset
        if target_ep < sub.start_episode or target_ep <= 0:
            skipped.append(
                {
                    "item": item,
                    "reason": f"目标集号 E{target_ep:02d} 低于起始集 E{sub.start_episode:02d}",
                    "episode": target_ep,
                }
            )
            continue

        parsed_candidates.append((target_ep, parsed.revision, item))

    # 同批次收敛：first_only 每集只取最高版本；allow_alternatives 允许不同字幕组同集各自保留最高版本
    if same_episode_policy == "allow_alternatives":
        best_by_ep_group: dict[tuple[int, str], tuple[int, int, RssItem]] = {}
        for target_ep, rev, item in parsed_candidates:
            key = (target_ep, _extract_subgroup_tag(item.title) or item.btih)
            cur = best_by_ep_group.get(key)
            if cur is None or rev > cur[1]:
                best_by_ep_group[key] = (target_ep, rev, item)
        best_per_ep = sorted(best_by_ep_group.values(), key=lambda x: (x[0], x[2].btih))
    else:
        best_per_ep = pick_best_revisions(parsed_candidates)

    to_deliver: list[dict] = []
    for target_ep, revision, payload in best_per_ep:
        item = payload  # type: ignore[assignment]
        assert isinstance(item, RssItem)
        ep_key = f"{target_ep:02d}"
        existing = season_episodes.get(ep_key)
        replace_existing = False
        if existing and existing.get("status") == "delivered":
            if same_episode_policy == "allow_alternatives":
                # 不同字幕组/不同 BTIH 的替代版本放行（同 BTIH 已在上面 seen_btihs 拦截）
                pass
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
                            "reason": f"E{target_ep:02d} 已投递（first_only 策略跳过其他版本）",
                            "episode": target_ep,
                        }
                    )
                    continue

        to_deliver.append(
            {
                "sub_id": sub.id,
                "category": sub.category,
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
        season=sub.season,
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
) -> dict:
    """串行轮询启用的订阅，按增量结果创建持久化投递任务。"""
    started_at = int(time.time())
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

    for idx, sub in enumerate(targets):
        if idx > 0:
            delay = jitter_fn() if jitter_fn is not None else random.uniform(JITTER_MIN_SECONDS, JITTER_MAX_SECONDS)
            if delay > 0:
                await asyncio.sleep(delay)

        checked += 1
        cache = await mikan_store.get_feed_cache(sub.id)
        try:
            items, new_etag, new_lm, is_304 = await fetch_rss(
                client,
                sub.rss_url,
                etag=str(cache.get("etag") or ""),
                last_modified=str(cache.get("last_modified") or ""),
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

        season_eps = await mikan_store.get_season_episodes(sub.id, sub.season)
        seen_btihs = await mikan_store.get_seen_btihs(sub.id)
        to_deliver, skipped = evaluate_rss_items(
            sub,
            items,
            global_exclude=global_exclude,
            season_episodes=season_eps,
            seen_btihs=seen_btihs,
            same_episode_policy=settings.same_episode_policy,
        )
        skipped_count += len(skipped)

        now = int(time.time())
        use_event_handoff = settings.delivery_mode == "event" and emit_deliver_request is not None
        for task in to_deliver:
            ep = task["episode"]
            btih = task["btih"]
            if use_event_handoff:
                assert emit_deliver_request is not None
                event_payload = build_deliver_request(sub, task, settings, log=log)
                try:
                    await emit_deliver_request(event_payload)
                except Exception as exc:  # noqa: BLE001
                    msg = f"《{sub.title}》S{sub.season:02d}E{ep:02d} 发送投递事件失败：{exc}"
                    log.warning(msg)
                    errors.append(msg)
                    continue
                queued += 1
                prev = seen_btihs.get(btih) or {}
                subgroup_tag = _extract_subgroup_tag(task["raw_title"])
                await mikan_store.mark_episode(
                    sub,
                    ep,
                    {
                        "episode": ep,
                        "revision": task["revision"],
                        "btih": btih,
                        "raw_title": task["raw_title"],
                        "subgroup_tag": subgroup_tag,
                        "status": "delivered",
                        "via": "pan-deliver",
                        "delivered_at": now,
                    },
                )
                await mikan_store.update_seen_btih(
                    sub.id,
                    btih,
                    {
                        "btih": btih,
                        "episode": ep,
                        "revision": task["revision"],
                        "status": "queued",
                        "attempts": int(prev.get("attempts") or 0),
                        "via": "pan-deliver",
                        "updated_at": now,
                    },
                )
                await mikan_store.record_history(
                    sub.id,
                    f"s{sub.season:02d}e{ep:02d}:{btih[:8]}",
                    {
                        "title": sub.title,
                        "season": sub.season,
                        "episode": ep,
                        "revision": task["revision"],
                        "subgroup": sub.subgroup_name,
                        "raw_title": task["raw_title"],
                        "btih": btih,
                        "status": "queued",
                        "via": "pan-deliver",
                        "at": now,
                    },
                )
                continue

            dedupe_key = f"{sub.id}:s{sub.season:02d}e{ep:02d}:{btih}"
            subject = f"{sub.title} S{sub.season:02d}E{ep:02d}"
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
                        "episode": ep,
                        "revision": task["revision"],
                        "status": "queued",
                        "attempts": int(prev.get("attempts") or 0),
                        "job_id": ref.id,
                        "updated_at": now,
                    },
                )
                await mikan_store.record_history(
                    sub.id,
                    f"s{sub.season:02d}e{ep:02d}:{btih[:8]}",
                    {
                        "title": sub.title,
                        "season": sub.season,
                        "episode": ep,
                        "revision": task["revision"],
                        "subgroup": sub.subgroup_name,
                        "raw_title": task["raw_title"],
                        "btih": btih,
                        "status": "queued",
                        "job_id": ref.id,
                        "at": now,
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
