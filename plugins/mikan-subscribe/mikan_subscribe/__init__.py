"""蜜柑追番插件入口（runtime = process）。"""

import asyncio
import hashlib
import time

import httpx
from fastapi import APIRouter, HTTPException, Query

from movieclaw_api.plugins.keys import PLUGIN_DATA, PLUGIN_ROUTES
from movieclaw_kernel import DURABLE_EVENTS
from movieclaw_scheduler import SCHEDULED_TASKS, TaskDefinition, TriggerType
from movieclaw_sdk import Context, net, plugin
from movieclaw_sdk.events import PLUGIN_EVENTS, plugin_event
from movieclaw_sdk.jobs import JOB_HANDLERS, PLUGIN_JOBS, JobContext, RegisteredJobHandler
from movieclaw_sdk.ops import HOST_OPS

from .config import Settings
from .credentials import MISSING_MESSAGE, CredentialResolver
from .delivery import deliver_episode
from .engine import (
    JOB_TYPE_DELIVER,
    handle_delivery_finished,
    poll_once,
    resolve_season_episode_detail,
)
from .mikan import (
    RSS_CONNECT_TIMEOUT_SECONDS,
    RSS_TIMEOUT_SECONDS,
    extract_titles_from_rss,
    fetch_bangumi_subject,
    fetch_mikan_bangumi,
    fetch_rss,
    fetch_tmdb_season_map,
    parse_rss_ids,
    resolve_tmdb_metadata,
    search_mikan,
)
from .models import (
    DeliverRequestedEvent,
    DeliveryFailedEvent,
    DeliveryFinishedEvent,
    EpisodeLandedEvent,
    PreviewRssRequest,
    Subscription,
    SubscriptionCreateRequest,
    SubscriptionUpdateRequest,
)
from .parser import check_keywords, parse_episode
from .storage import MikanStore

PLUGIN_ID = "mikan-subscribe"

DELIVER_REQUESTED = plugin_event(
    f"{PLUGIN_ID}.deliver-requested",
    DeliverRequestedEvent,
    title="请求网盘投递",
)
PAN_DELIVER_FINISHED = plugin_event(
    "pan-deliver.delivery-finished",
    DeliveryFinishedEvent,
    title="网盘投递终态回执",
)
EPISODE_LANDED = plugin_event(
    f"{PLUGIN_ID}.episode-landed",
    EpisodeLandedEvent,
    title="番剧新集已入库",
)
DELIVERY_FAILED = plugin_event(
    f"{PLUGIN_ID}.delivery-failed",
    DeliveryFailedEvent,
    title="番剧投递失败",
)


def _http_client(settings: Settings, *, timeout: float = RSS_TIMEOUT_SECONDS) -> httpx.AsyncClient:
    proxy = (settings.proxy or "").strip()
    httpx_timeout = httpx.Timeout(timeout, connect=min(timeout, RSS_CONNECT_TIMEOUT_SECONDS))
    if proxy:
        return httpx.AsyncClient(proxy=proxy, timeout=httpx_timeout, follow_redirects=True, trust_env=False)
    return httpx.AsyncClient(
        transport=net.http_transport(PLUGIN_ID), timeout=httpx_timeout, follow_redirects=True, trust_env=False
    )


def _make_sub_id(rss_url: str, bangumi_id: str, subgroup_id: str) -> str:
    bid = "".join(ch for ch in (bangumi_id or "") if ch.isdigit())
    sgid = "".join(ch for ch in (subgroup_id or "") if ch.isdigit())
    if bid and sgid:
        return f"sub_{bid}_{sgid}"
    if bid:
        return f"sub_{bid}_all"
    digest = hashlib.sha1(rss_url.strip().encode("utf-8")).hexdigest()[:10]
    return f"sub_{digest}"


@plugin(
    PLUGIN_ID,
    title="蜜柑追番",
    inject=(PLUGIN_DATA, HOST_OPS, PLUGIN_EVENTS, PLUGIN_ROUTES, PLUGIN_JOBS, DURABLE_EVENTS),
    permissions=(
        "library.list",
        "library.items.list",
        "library.items.get",
        "library.items.list-episodes",
        "library.scan.start",
        "search.titles",
        "discover.get-title-details",
    ),
    config=Settings,
)
async def apply(ctx: Context) -> None:
    settings = ctx.config if isinstance(ctx.config, Settings) else Settings.model_validate(ctx.config or {})
    raw_store = ctx.use(PLUGIN_DATA).scoped(ctx)
    mikan_store = MikanStore(raw_store)
    ops = await ctx.use(HOST_OPS).client(ctx)
    jobs = ctx.use(PLUGIN_JOBS).scoped(ctx)
    routes = ctx.use(PLUGIN_ROUTES)
    cred_resolver = CredentialResolver(settings, raw_store, log=ctx.logger)

    try:
        migrated = await mikan_store.migrate_legacy_categories()
        if migrated:
            ctx.logger.info("已将 %d 条存量订阅的分类迁移为默认值 jp（日番）", migrated)
    except Exception:  # noqa: BLE001
        ctx.logger.warning("存量订阅分类迁移失败，读取时将按默认值 jp 兜底", exc_info=True)

    try:
        events = await ctx.use(PLUGIN_EVENTS).register(
            ctx, DELIVER_REQUESTED, EPISODE_LANDED, DELIVERY_FAILED
        )
    except ValueError as exc:
        if "已经登记过" not in str(exc):
            raise
        events = None
        ctx.logger.warning("事件登记冲突，本进程暂不发送事件：%s", exc)

    if settings.delivery_mode == "direct":
        # 直投模式启动时做一次 115 凭据解析（仅记脱敏摘要，不打印明文）
        startup_cred = await cred_resolver.try_resolve(log_result=True)
        if startup_cred is None and cred_resolver.host_blocked():
            ctx.logger.info("115 会话未就绪：宿主未开放网盘凭据接口，投递会在任务里报 HOST_CREDENTIAL_UNAVAILABLE")
    else:
        ctx.logger.info("蜜柑追番运行在事件投递模式：新集将发 %s 交由 pan-deliver 处理", DELIVER_REQUESTED.name)
    if not settings.has_any_target_dir():
        ctx.logger.info("蜜柑追番尚未配置分类目标目录，请在「设置 → 插件 → 蜜柑追番」补充日番/国漫目录")

    async def _emit_deliver_requested(evt: DeliverRequestedEvent) -> None:
        if events is None:
            raise RuntimeError("插件事件总线未就绪，无法发送投递事件")
        await events.publish(DELIVER_REQUESTED, evt)

    async def _on_pan_deliver_finished(evt: DeliveryFinishedEvent) -> None:
        await handle_delivery_finished(mikan_store, settings, evt, ctx.logger)

    ctx.on(
        PAN_DELIVER_FINISHED,
        _on_pan_deliver_finished,
        id="pan-deliver-receipt",
        durable=True,
    )

    async def _emit_landed(evt: EpisodeLandedEvent) -> None:
        if events is None:
            return
        try:
            await events.publish(EPISODE_LANDED, evt)
        except Exception:  # noqa: BLE001
            ctx.logger.warning("发送入库通知失败", exc_info=True)

    async def _emit_failed(evt: DeliveryFailedEvent) -> None:
        if events is None:
            return
        try:
            await events.publish(DELIVERY_FAILED, evt)
        except Exception:  # noqa: BLE001
            ctx.logger.warning("发送失败告警通知失败", exc_info=True)

    async def handle_deliver(job: JobContext, data: dict) -> dict:
        return await deliver_episode(
            job,
            data,
            settings,
            ops,
            mikan_store,
            plugin_id=PLUGIN_ID,
            emit_landed=_emit_landed,
            emit_failed=_emit_failed,
            credential_resolver=cred_resolver,
        )

    ctx.contribute(
        JOB_HANDLERS,
        JOB_TYPE_DELIVER,
        RegisteredJobHandler(handle_deliver, frozenset({1}), title="蜜柑追番投递", max_parallel=1),
    )

    poll_lock = asyncio.Lock()

    async def run_poll(sub_ids: list[str] | None = None) -> dict:
        if settings.delivery_mode == "direct":
            await cred_resolver.try_resolve(log_result=True)
        async with _http_client(settings) as client:
            return await poll_once(
                mikan_store,
                settings,
                jobs,
                client,
                ctx.logger,
                sub_ids=sub_ids,
                emit_deliver_request=_emit_deliver_requested if settings.delivery_mode == "event" else None,
                ops=ops,
            )

    async def scheduled_poll() -> None:
        if poll_lock.locked():
            return
        async with poll_lock:
            stat = await run_poll()
            ctx.logger.info(
                "蜜柑轮询完成：检查 %d 部，未变更 %d，新投递 %d，跳过 %d，异常 %d",
                stat["checked"],
                stat["not_modified"],
                stat["queued"],
                stat["skipped"],
                len(stat.get("errors") or ()),
            )

    ctx.contribute(
        SCHEDULED_TASKS,
        "poll",
        TaskDefinition(
            key=f"{ctx.entry_id}.poll",
            title="蜜柑追番轮询",
            handler=scheduled_poll,
            default_trigger_type=TriggerType.INTERVAL,
            default_interval_seconds=1800,
            description="定时检查已订阅的蜜柑计划 RSS，增量投递新集至 115 并触发入库",
        ),
    )

    router = APIRouter()

    @router.get("/status", operation_id=f"plugins.{PLUGIN_ID}.status", summary="追番引擎状态")
    async def get_status() -> dict:
        summaries = await mikan_store.list_summaries()
        last_run = await mikan_store.get_last_run()
        if settings.delivery_mode == "event":
            configured = events is not None
            credential_source = "pan-deliver"
            credential_hint = ""
        else:
            cred = await cred_resolver.try_resolve(log_result=False)
            configured = bool(cred is not None and settings.has_any_target_dir())
            credential_source = cred.source if cred is not None else None
            credential_hint = "" if cred is not None else MISSING_MESSAGE
        return {
            "enabled": settings.enabled,
            "delivery_mode": settings.delivery_mode,
            "configured": configured,
            "credential_source": credential_source,
            "credential_hint": credential_hint,
            "running": poll_lock.locked(),
            "subscription_count": len(summaries),
            "active_count": sum(1 for s in summaries if s.enabled and not s.completed),
            "mikan_domain": settings.mikan_domain,
            "last_run": last_run,
        }

    @router.get("/subscriptions", operation_id=f"plugins.{PLUGIN_ID}.subscriptions.list", summary="订阅列表")
    async def list_subscriptions() -> dict:
        subs = await mikan_store.list_subscriptions()
        items = []
        for sub in subs:
            all_eps = await mikan_store.get_all_season_episodes(sub.id, hint_season=sub.season)
            eps_pool = [all_eps.get(sub.season) or {}] if sub.season is not None else list(all_eps.values())
            delivered_nums = sorted(
                int(k)
                for eps in eps_pool
                for k, v in eps.items()
                if str(k).isdigit() and v.get("status") == "delivered"
            )
            items.append(
                {
                    **sub.model_dump(mode="json"),
                    "delivered_count": len(delivered_nums),
                    "max_episode": delivered_nums[-1] if delivered_nums else 0,
                    "delivered_episodes": delivered_nums,
                }
            )
        return {"items": items, "total": len(items)}

    @router.post("/subscriptions", operation_id=f"plugins.{PLUGIN_ID}.subscriptions.create", summary="新增追番订阅")
    async def create_subscription(body: SubscriptionCreateRequest) -> dict:
        rss_url = body.rss_url.strip()
        if not rss_url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="RSS 地址必须以 http:// 或 https:// 开头")
        bid, sgid = parse_rss_ids(rss_url)
        mikan_bid = (body.mikan_bangumi_id or bid).strip()
        subgroup_id = (body.subgroup_id or sgid).strip()
        sub_id = _make_sub_id(rss_url, mikan_bid, subgroup_id)

        existing = await mikan_store.get_subscription(sub_id)
        if existing is not None:
            raise HTTPException(status_code=409, detail=f"已存在相同订阅：{existing.title}（{sub_id}）")

        sub = Subscription(
            id=sub_id,
            category=body.category,
            enabled=body.enabled,
            mikan_bangumi_id=mikan_bid,
            subgroup_id=subgroup_id,
            subgroup_name=body.subgroup_name.strip(),
            rss_url=rss_url,
            title=body.title.strip(),
            year=body.year,
            tmdb_id=body.tmdb_id,
            bgm_id=body.bgm_id,
            poster_url=body.poster_url.strip(),
            season=body.season,
            start_episode=body.start_episode,
            episode_offset=body.episode_offset,
            include_keywords=[k.strip() for k in body.include_keywords if k.strip()],
            exclude_keywords=[k.strip() for k in body.exclude_keywords if k.strip()],
            exclude_batch=body.exclude_batch,
            target_dir_id=body.target_dir_id.strip(),
            library_id=body.library_id,
        )
        saved = await mikan_store.save_subscription(sub)
        season_label = f"S{saved.season:02d}" if saved.season is not None else "自动季号"
        ctx.logger.info("新增蜜柑订阅：%s（%s，%s）", saved.title, saved.id, season_label)
        return {"item": saved.model_dump(mode="json")}

    @router.patch(
        "/subscriptions/{sub_id}",
        operation_id=f"plugins.{PLUGIN_ID}.subscriptions.update",
        summary="修改追番订阅",
    )
    async def update_subscription(sub_id: str, body: SubscriptionUpdateRequest) -> dict:
        existing = await mikan_store.get_subscription(sub_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"订阅不存在：{sub_id}")
        patch = body.model_dump(exclude_unset=True)
        if "rss_url" in patch and patch["rss_url"] is not None:
            url = str(patch["rss_url"]).strip()
            if not url.startswith(("http://", "https://")):
                raise HTTPException(status_code=400, detail="RSS 地址必须以 http:// 或 https:// 开头")
            patch["rss_url"] = url
        for list_field in ("include_keywords", "exclude_keywords"):
            if list_field in patch and patch[list_field] is not None:
                patch[list_field] = [k.strip() for k in patch[list_field] if k.strip()]
        updated = existing.model_copy(update=patch)
        saved = await mikan_store.save_subscription(updated)
        return {"item": saved.model_dump(mode="json")}

    @router.delete(
        "/subscriptions/{sub_id}",
        operation_id=f"plugins.{PLUGIN_ID}.subscriptions.delete",
        summary="删除追番订阅",
    )
    async def delete_subscription(sub_id: str) -> dict:
        removed = await mikan_store.delete_subscription(sub_id)
        if not removed:
            raise HTTPException(status_code=404, detail=f"订阅不存在：{sub_id}")
        ctx.logger.info("已删除蜜柑订阅：%s", sub_id)
        return {"deleted": True, "id": sub_id}

    @router.post("/poll", operation_id=f"plugins.{PLUGIN_ID}.poll", summary="立即检查更新")
    async def trigger_poll(sub_id: str | None = Query(default=None)) -> dict:
        if poll_lock.locked():
            raise HTTPException(status_code=409, detail="上一轮检查仍在运行，请稍后再试")
        sub_ids = [sub_id.strip()] if sub_id and sub_id.strip() else None
        if sub_ids:
            if await mikan_store.get_subscription(sub_ids[0]) is None:
                raise HTTPException(status_code=404, detail=f"订阅不存在：{sub_ids[0]}")
        async with poll_lock:
            stat = await run_poll(sub_ids=sub_ids)
        return stat

    @router.get("/mikan/search", operation_id=f"plugins.{PLUGIN_ID}.mikan.search", summary="在蜜柑计划搜索番剧")
    async def mikan_search(q: str = Query(..., min_length=1, max_length=100)) -> dict:
        try:
            async with _http_client(settings) as client:
                items = await search_mikan(client, q, settings.mikan_domain)
        except httpx.HTTPError as exc:
            ctx.logger.warning("蜜柑搜番失败：%s", exc)
            raise HTTPException(status_code=502, detail="连接蜜柑计划失败，请检查网络或切换备用域名") from None
        return {"query": q, "items": items}

    @router.get(
        "/mikan/bangumi/{bangumi_id}",
        operation_id=f"plugins.{PLUGIN_ID}.mikan.bangumi",
        summary="读取蜜柑番剧详情并自动关联 Bangumi/TMDB 元数据",
    )
    async def mikan_bangumi_detail(
        bangumi_id: str,
        category: str = Query(default="jp"),
    ) -> dict:
        if not bangumi_id.isdigit():
            raise HTTPException(status_code=400, detail="bangumi_id 须为纯数字")
        try:
            async with _http_client(settings) as client:
                info = await fetch_mikan_bangumi(client, bangumi_id, settings.mikan_domain)
                bgm_info = (
                    await fetch_bangumi_subject(
                        client,
                        int(info["bgm_id"]),
                        api_base=settings.bgm_api_base,
                    )
                    if info.get("bgm_id")
                    else None
                )
                rss_titles: list[str] = []
                if bgm_info is None and info.get("all_rss_url"):
                    try:
                        rss_items, _, _, _ = await fetch_rss(client, info["all_rss_url"])
                        rss_titles = extract_titles_from_rss(rss_items or [])
                    except Exception:  # noqa: BLE001
                        pass
        except httpx.HTTPError as exc:
            ctx.logger.warning("读取蜜柑番剧 %s 失败：%s", bangumi_id, exc)
            raise HTTPException(status_code=502, detail="读取蜜柑番剧详情失败") from None

        tmdb = await resolve_tmdb_metadata(
            ops,
            mikan_title=info.get("title") or "",
            bgm_info=bgm_info,
            rss_titles=rss_titles,
            category=category,
        )
        if not tmdb.get("poster_url") and info.get("poster_url"):
            tmdb["poster_url"] = info["poster_url"]
        return {
            "mikan": info,
            "bangumi": bgm_info,
            "suggested": tmdb,
        }

    @router.post("/preview", operation_id=f"plugins.{PLUGIN_ID}.preview", summary="预览 RSS 解析与改名效果")
    async def preview_rss(body: PreviewRssRequest) -> dict:
        rss_url = body.rss_url.strip()
        if not rss_url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="RSS 地址必须以 http:// 或 https:// 开头")

        suggested = None
        mikan_info = None
        bid, sgid = parse_rss_ids(rss_url)
        try:
            async with _http_client(settings) as client:
                items, _, _, _ = await fetch_rss(client, rss_url)
                if not body.title.strip():
                    bgm_info = None
                    if bid:
                        try:
                            mikan_info = await fetch_mikan_bangumi(client, bid, settings.mikan_domain)
                            if mikan_info.get("bgm_id"):
                                bgm_info = await fetch_bangumi_subject(
                                    client,
                                    int(mikan_info["bgm_id"]),
                                    api_base=settings.bgm_api_base,
                                )
                        except Exception:  # noqa: BLE001
                            pass
                    rss_titles = extract_titles_from_rss(items or [])
                    if (mikan_info and mikan_info.get("title")) or bgm_info or rss_titles:
                        suggested = await resolve_tmdb_metadata(
                            ops,
                            mikan_title=(mikan_info or {}).get("title") or "",
                            bgm_info=bgm_info,
                            rss_titles=rss_titles,
                            category=body.category,
                        )
                        if not suggested.get("poster_url") and (mikan_info or {}).get("poster_url"):
                            suggested["poster_url"] = mikan_info["poster_url"]
        except httpx.HTTPError as exc:
            ctx.logger.warning("预览拉取 RSS 失败：%s", exc)
            raise HTTPException(status_code=502, detail="拉取 RSS 失败，请检查地址与网络") from None

        preview_title = body.title.strip() or (suggested or {}).get("title") or (mikan_info or {}).get("title") or "未命名番剧"
        preview_year = body.year if body.year is not None else (suggested or {}).get("year")
        preview_tmdb_id = (suggested or {}).get("tmdb_id")
        preview_season = body.season if body.season is not None else (suggested or {}).get("season")
        dummy_sub = Subscription(
            id="preview",
            rss_url=rss_url,
            title=preview_title,
            year=preview_year,
            tmdb_id=preview_tmdb_id,
            season=preview_season,
            start_episode=body.start_episode,
            episode_offset=body.episode_offset,
            include_keywords=body.include_keywords,
            exclude_keywords=body.exclude_keywords,
            exclude_batch=body.exclude_batch,
        )
        preview_tmdb_seasons = (
            await fetch_tmdb_season_map(ops, int(preview_tmdb_id))
            if preview_tmdb_id and (body.episode_offset == 0 or settings.strict_season_check)
            else None
        )
        merged_exclude = list(dict.fromkeys([*settings.exclude_keywords(), *body.exclude_keywords]))

        rows = []
        for item in (items or [])[:30]:
            reason = check_keywords(
                item.title,
                include_keywords=body.include_keywords,
                exclude_keywords=merged_exclude,
                exclude_batch=body.exclude_batch,
            )
            parsed = parse_episode(item.title) if not reason else None
            target_season = None
            target_ep = None
            target_path = ""
            status = "ok"
            if reason:
                status = "skipped"
            elif parsed is None:
                status = "skipped"
                reason = "无法识别集号"
            elif parsed.is_batch:
                status = "skipped"
                reason = "命中合集过滤"
            elif parsed.is_special:
                status = "skipped"
                reason = "非正片/特别篇"
            else:
                resolved, detail_reason = resolve_season_episode_detail(
                    dummy_sub,
                    parsed.raw_episode,
                    tmdb_seasons=preview_tmdb_seasons,
                    strict_season_check=settings.strict_season_check,
                )
                if resolved is None:
                    status = "skipped"
                    reason = detail_reason or "season_unresolved"
                else:
                    target_season, target_ep = resolved
                    if target_ep < body.start_episode or target_ep <= 0:
                        status = "skipped"
                        reason = f"低于起始集（计算为 S{target_season:02d}E{target_ep:02d}）"
                    else:
                        target_path = (
                            f"{dummy_sub.show_dir_name()}/{dummy_sub.season_dir_name(target_season)}/"
                            f"{dummy_sub.episode_stem(target_ep, target_season)}.mkv"
                        )
            rows.append(
                {
                    "raw_title": item.title,
                    "btih": item.btih,
                    "pub_date": item.pub_date,
                    "size_bytes": item.size_bytes,
                    "raw_episode": parsed.raw_episode if parsed else None,
                    "revision": parsed.revision if parsed else 1,
                    "target_season": target_season,
                    "target_episode": target_ep,
                    "target_path": target_path,
                    "status": status,
                    "reason": reason or "",
                }
            )

        subgroup_name = ""
        if mikan_info and sgid:
            sg = next((g for g in mikan_info.get("subgroups") or [] if g["subgroup_id"] == sgid), None)
            if sg:
                subgroup_name = sg["name"]

        return {
            "total": len(items or []),
            "items": rows,
            "mikan_bangumi_id": bid,
            "subgroup_id": sgid,
            "subgroup_name": subgroup_name,
            "bgm_id": (mikan_info or {}).get("bgm_id"),
            "suggested": suggested,
        }

    @router.get("/history", operation_id=f"plugins.{PLUGIN_ID}.history", summary="入库与处理流水")
    async def get_history(
        sub_id: str | None = Query(default=None),
        status: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict:
        rows, total = await mikan_store.query_history(
            sub_id=sub_id.strip() if sub_id and sub_id.strip() else None,
            status=status.strip() if status and status.strip() else None,
            limit=limit,
            offset=offset,
        )
        return {"items": rows, "total": total, "limit": limit, "offset": offset}

    routes.mount(ctx, router)
    ctx.logger.info("蜜柑追番插件已就绪（定时轮询 30 分钟 / 独立进程沙箱）")
