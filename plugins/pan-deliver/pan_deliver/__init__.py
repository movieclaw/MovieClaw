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

from .delivery import StagingCleaner, deliver
from .note import (
    DeliveryEventPayload,
    DeliveryFinishedEvent,
    DeliveryNote,
    ScanFailedEvent,
    Settings,
    offline_identity,
)
from .pan115 import Pan115Client, Pan115Error

PLUGIN_ID = "pan-deliver"
DELIVER = "pan-deliver:deliver"
SCAN = "library.scan.start"
RECEIPT_POLL_SECONDS = 15.0
_ACTIVE_JOB_STATUSES = frozenset({"queued", "running", "retry_wait", "cancelling", "waiting", "blocked"})
_MAX_EMITTED_CACHE = 4096
logger = logging.getLogger(__name__)

DELIVERY_FINISHED = plugin_event(
    f"{PLUGIN_ID}.delivery-finished",
    DeliveryFinishedEvent,
    title="网盘投递终态回执",
)
SCAN_FAILED = plugin_event(
    f"{PLUGIN_ID}.scan-failed",
    ScanFailedEvent,
    title="投递后扫库失败",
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


def _format_job_error(err: object) -> str:
    if isinstance(err, dict):
        code = str(err.get("code") or "").strip()
        msg = str(err.get("message") or "").strip()
        if code and msg:
            return f"{code}: {msg}"
        return msg or code
    return str(err or "").strip()


class _ReceiptDispatcher:
    """统一终态回执分发器：覆盖 handler 终态与 queued 取消/过期/回收，同一 job_id 幂等只发一次。"""

    def __init__(self, publisher) -> None:
        self._publisher = publisher
        self._tracked: dict[str, dict] = {}
        self._emitted: dict[str, None] = {}

    def track(self, job_id: str, data: dict) -> None:
        if job_id and job_id not in self._emitted:
            self._tracked[job_id] = data

    async def emit_once(self, job_id: str, data: dict, status_text: str, error: str = "") -> bool:
        if not job_id or job_id in self._emitted:
            self._tracked.pop(job_id, None)
            return False
        self._tracked.pop(job_id, None)
        if self._publisher is None:
            return False
        self._emitted[job_id] = None
        if len(self._emitted) > _MAX_EMITTED_CACHE:
            oldest = next(iter(self._emitted))
            self._emitted.pop(oldest, None)
        btih, title, season, episode = _extract_receipt_meta(data)
        normalized = status_text if status_text in ("succeeded", "failed", "cancelled") else "failed"
        payload = DeliveryFinishedEvent(
            job_id=job_id,
            btih=btih,
            status=normalized,  # type: ignore[arg-type]
            title=title,
            season=season,
            episode=episode,
            error=error,
        )
        try:
            await self._publisher.publish(DELIVERY_FINISHED, payload)
            return True
        except Exception:  # noqa: BLE001 -- 回执发布失败不能掩盖任务终态，允许下次巡检重试
            self._emitted.pop(job_id, None)
            self._tracked[job_id] = data
            logger.warning("发送投递终态回执失败（job=%s, status=%s）", job_id, normalized, exc_info=True)
            return False

    async def seed_active_jobs(self, ops) -> None:
        """启动时拉取仍在排队的 pan-deliver 任务，避免重启后丢失 queued 取消监控。"""
        try:
            res = await ops.call("jobs.list", {"job_type": DELIVER, "active_only": True, "limit": 100})
        except Exception:  # noqa: BLE001
            return
        items = res.get("items") if isinstance(res, dict) else (res if isinstance(res, list) else [])
        for row in items or []:
            if not isinstance(row, dict):
                continue
            jid = str(row.get("id") or "")
            if jid and jid not in self._emitted:
                self._tracked[jid] = row.get("input_data") or {}

    async def reconcile_once(self, ops) -> int:
        """巡检已跟踪任务：凡已进入终态（含 queued 取消、过期、回收）即补发一次回执。"""
        emitted = 0
        for job_id in list(self._tracked):
            if job_id in self._emitted:
                self._tracked.pop(job_id, None)
                continue
            try:
                row = await ops.call("jobs.show", {"job_id": job_id})
            except Exception as exc:  # noqa: BLE001
                status_code = getattr(exc, "status", None)
                if status_code == 404:
                    # 任务记录已被清理/回收：按 failed 补发一次回执解除上游 pending
                    data = self._tracked.get(job_id) or {}
                    if await self.emit_once(job_id, data, "failed", "job_reaped"):
                        emitted += 1
                continue
            if not isinstance(row, dict):
                continue
            st = str(row.get("status") or "").lower()
            if not st or st in _ACTIVE_JOB_STATUSES:
                continue
            data = row.get("input_data") or self._tracked.get(job_id) or {}
            err_text = _format_job_error(row.get("error"))
            if st == "succeeded":
                target_status = "succeeded"
            elif st == "cancelled":
                target_status = "cancelled"
                err_text = err_text or "cancelled"
            else:
                target_status = "failed"
                err_text = err_text or st
            if await self.emit_once(job_id, data, target_status, err_text):
                emitted += 1
        return emitted


@plugin(
    PLUGIN_ID,
    title="网盘投递",
    inject=(HOST_OPS, PLUGIN_JOBS, PLUGIN_ROUTES, DURABLE_EVENTS, PLUGIN_EVENTS),
    permissions=(SCAN, "library.list", "library.items.list", "library.items.get", "jobs.show", "jobs.list"),
    config=Settings,
)
async def apply(ctx: Context) -> None:
    settings = ctx.config if isinstance(ctx.config, Settings) else Settings.model_validate(ctx.config or {})
    jobs = ctx.use(PLUGIN_JOBS).scoped(ctx)
    router = APIRouter()

    try:
        publisher = await ctx.use(PLUGIN_EVENTS).register(ctx, DELIVERY_FINISHED, SCAN_FAILED)
    except ValueError as exc:
        if "已经登记过" not in str(exc):
            raise
        publisher = None
        logger.warning("事件登记冲突，本实例暂不发送事件：%s", exc)

    receipts = _ReceiptDispatcher(publisher)
    staging_cleaner = StagingCleaner(settings, job_type=DELIVER)

    async def emit_scan_failed(
        *, job_id: str, title: str, library_id: int, attempts: int, error: str
    ) -> None:
        if publisher is None:
            return
        try:
            await publisher.publish(
                SCAN_FAILED,
                ScanFailedEvent(
                    job_id=job_id,
                    title=title,
                    library_id=library_id,
                    attempts=attempts,
                    error=error,
                ),
            )
        except Exception:  # noqa: BLE001 -- 可选通知，发送失败不影响任务结果
            logger.warning("发送扫库失败通知异常（job=%s）", job_id, exc_info=True)

    async def handle(job: JobContext, data: dict) -> dict:
        ops = await ctx.use(HOST_OPS).client(ctx)
        jid = str(getattr(job, "job_id", ""))
        receipts.track(jid, data)
        try:
            result = await deliver(job, data, settings, ops, emit_scan_failed=emit_scan_failed)
        except JobRetry:
            raise
        except (JobCancelled, asyncio.CancelledError) as exc:
            await receipts.emit_once(jid, data, "cancelled", str(exc) or "cancelled")
            raise
        except JobFailed as exc:
            err_msg = f"{exc.code}: {exc.message}" if getattr(exc, "code", None) else str(exc)
            await receipts.emit_once(jid, data, "failed", err_msg)
            raise
        except Exception as exc:
            await receipts.emit_once(jid, data, "failed", str(exc))
            raise
        await receipts.emit_once(jid, data, "succeeded")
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
        receipts.track(str(ref.id), data)
        return {"job_id": ref.id, "status": ref.status, "created": ref.created, "title": title}

    async def _reconcile_loop() -> None:
        try:
            ops = await ctx.use(HOST_OPS).client(ctx)
            await receipts.seed_active_jobs(ops)
            while True:
                await asyncio.sleep(RECEIPT_POLL_SECONDS)
                if receipts._tracked:
                    await receipts.reconcile_once(ops)
                if settings.cleanup_stale_staging and staging_cleaner.is_due():
                    try:
                        await staging_cleaner.sweep_once(ops)
                    except Exception:  # noqa: BLE001
                        logger.warning("残留暂存目录清扫异常", exc_info=True)
        except asyncio.CancelledError:
            return
        except Exception:  # noqa: BLE001
            logger.warning("投递终态回执巡检协程异常退出", exc_info=True)

    task_fn = getattr(ctx, "task", None)
    if callable(task_fn):
        task_fn(_reconcile_loop(), name="receipt-reconciler")

    # 供单测直接驱动单次巡检与暂存清扫，无需等待真实后台定时器
    handle._receipts = receipts  # type: ignore[attr-defined]
    handle._staging_cleaner = staging_cleaner  # type: ignore[attr-defined]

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
