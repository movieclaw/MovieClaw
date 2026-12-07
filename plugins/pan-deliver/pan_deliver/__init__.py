"""网盘投递的 inline 插件注册。"""

import asyncio
import hashlib
import json
import logging

from fastapi import APIRouter, HTTPException, status

from movieclaw_api.plugins.keys import PLUGIN_ROUTES
from movieclaw_kernel import DURABLE_EVENTS
from movieclaw_sdk import Context, plugin
from movieclaw_sdk.events import PLUGIN_EVENTS, plugin_event
from movieclaw_sdk.jobs import (
    JOB_HANDLERS,
    PLUGIN_JOBS,
    JobCancelled,
    JobContext,
    JobFailed,
    JobRetry,
    RegisteredJobHandler,
)
from movieclaw_sdk.ops import HOST_OPS

from .delivery import deliver
from .note import (
    DeliveryEventPayload,
    DeliveryFinishedEvent,
    DeliveryNote,
    Settings,
    offline_identity,
)
from .pan115 import Pan115Client, Pan115Error

PLUGIN_ID = "pan-deliver"
DELIVER = "pan-deliver:deliver"
SCAN = "library.scan.start"
logger = logging.getLogger(__name__)

DELIVERY_FINISHED = plugin_event(
    f"{PLUGIN_ID}.delivery-finished",
    DeliveryFinishedEvent,
    title="网盘投递终态回执",
)


def _extract_receipt_meta(data: dict) -> tuple[str, str, int | None, int | None]:
    note_raw = data.get("note") if isinstance(data, dict) else {}
    if not isinstance(note_raw, dict):
        note_raw = {}
    title = str(note_raw.get("title") or "")
    season = note_raw.get("season")
    episode = note_raw.get("episode")
    btih = ""
    link = str(note_raw.get("link") or "")
    if link:
        try:
            btih = offline_identity(link)[0].lower()
        except ValueError:
            btih = ""
    return (
        btih,
        title,
        int(season) if isinstance(season, int) else None,
        int(episode) if isinstance(episode, int) else None,
    )


@plugin(
    PLUGIN_ID,
    title="网盘投递",
    inject=(HOST_OPS, PLUGIN_JOBS, PLUGIN_ROUTES, DURABLE_EVENTS, PLUGIN_EVENTS),
    permissions=(SCAN, "library.list", "library.items.list", "library.items.get"),
    config=Settings,
)
async def apply(ctx: Context) -> None:
    settings = ctx.config if isinstance(ctx.config, Settings) else Settings.model_validate(ctx.config or {})
    jobs = ctx.use(PLUGIN_JOBS).scoped(ctx)
    router = APIRouter()

    try:
        publisher = await ctx.use(PLUGIN_EVENTS).register(ctx, DELIVERY_FINISHED)
    except ValueError as exc:
        if "已经登记过" not in str(exc):
            raise
        publisher = None
        logger.warning("事件 %s 登记冲突，本实例暂不发送终态回执：%s", DELIVERY_FINISHED.name, exc)

    async def emit_finished(job: JobContext, data: dict, status_text: str, error: str = "") -> None:
        if publisher is None:
            return
        btih, title, season, episode = _extract_receipt_meta(data)
        payload = DeliveryFinishedEvent(
            job_id=str(getattr(job, "job_id", "")),
            btih=btih,
            status=status_text,  # type: ignore[arg-type]
            title=title,
            season=season,
            episode=episode,
            error=error,
        )
        try:
            await publisher.publish(DELIVERY_FINISHED, payload)
        except Exception:  # noqa: BLE001 -- 回执发布失败不能掩盖或打断任务终态
            logger.warning("发送投递终态回执失败（job=%s, status=%s）", payload.job_id, status_text, exc_info=True)

    async def handle(job: JobContext, data: dict) -> dict:
        ops = await ctx.use(HOST_OPS).client(ctx)
        try:
            result = await deliver(job, data, settings, ops)
        except JobRetry:
            raise
        except (JobCancelled, asyncio.CancelledError) as exc:
            await emit_finished(job, data, "cancelled", str(exc) or "cancelled")
            raise
        except JobFailed as exc:
            err_msg = f"{exc.code}: {exc.message}" if getattr(exc, "code", None) else str(exc)
            await emit_finished(job, data, "failed", err_msg)
            raise
        except Exception as exc:
            await emit_finished(job, data, "failed", str(exc))
            raise
        await emit_finished(job, data, "succeeded")
        return result

    ctx.contribute(
        JOB_HANDLERS, DELIVER,
        RegisteredJobHandler(handle, frozenset({1}), title="网盘投递", max_parallel=1),
    )

    async def enqueue_delivery(note: DeliveryNote) -> dict:
        Pan115Client(settings.cookie_115.get_secret_value())
        target = note.target_directory_id or settings.default_directory_id
        effective_library_id = note.library_id if note.library_id is not None else settings.library_id
        data = {
            "note": note.model_dump(mode="json"),
            "target_directory_id": target,
            "library_id": effective_library_id,
            "scan_after_delivery": settings.scan_after_delivery,
            "scan_delay_seconds": settings.scan_delay_seconds,
        }
        identity = offline_identity(note.link)
        fingerprint_payload = {
            "identity": list(identity),
            "target_directory_id": target,
            "directory_name": note.directory_name,
            "season": note.season,
            "library_id": effective_library_id,
            "scan_after_delivery": settings.scan_after_delivery,
        }
        fingerprint = hashlib.sha256(json.dumps(fingerprint_payload, sort_keys=True).encode()).hexdigest()
        title = note.title
        ref = await jobs.create(DELIVER, input=data, subject=title, dedupe_key=fingerprint)
        return {"job_id": ref.id, "status": ref.status, "created": ref.created, "title": title}

    @router.post(
        "/deliveries", status_code=status.HTTP_202_ACCEPTED, operation_id=f"plugins.{PLUGIN_ID}.deliveries.create",
    )
    async def enqueue(note: DeliveryNote) -> dict:
        try:
            return await enqueue_delivery(note)
        except Pan115Error as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None

    async def handle_event(note: DeliveryNote) -> None:
        await enqueue_delivery(note)

    for event_name in settings.subscribe_events:
        event = plugin_event(event_name, DeliveryEventPayload, title=f"投递事件 {event_name}")
        ctx.on(event, handle_event, id=f"deliver:{event_name}", durable=True)

    ctx.use(PLUGIN_ROUTES).mount(ctx, router)
