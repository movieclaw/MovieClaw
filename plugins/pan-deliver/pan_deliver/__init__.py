"""网盘投递的 inline 插件注册。"""

import hashlib
import json

from fastapi import APIRouter, HTTPException, status

from movieclaw_api.plugins.keys import PLUGIN_ROUTES
from movieclaw_kernel import DURABLE_EVENTS
from movieclaw_sdk import Context, plugin
from movieclaw_sdk.events import plugin_event
from movieclaw_sdk.jobs import JOB_HANDLERS, PLUGIN_JOBS, JobContext, RegisteredJobHandler
from movieclaw_sdk.ops import HOST_OPS

from .delivery import deliver
from .note import DeliveryEventPayload, DeliveryNote, Settings, offline_identity
from .pan115 import Pan115Client, Pan115Error

PLUGIN_ID = "pan-deliver"
DELIVER = "pan-deliver:deliver"
SCAN = "library.scan.start"


@plugin(
    PLUGIN_ID,
    title="网盘投递",
    inject=(HOST_OPS, PLUGIN_JOBS, PLUGIN_ROUTES, DURABLE_EVENTS),
    permissions=(SCAN, "library.list", "library.items.list", "library.items.get"),
    config=Settings,
)
async def apply(ctx: Context) -> None:
    settings = ctx.config if isinstance(ctx.config, Settings) else Settings.model_validate(ctx.config or {})
    jobs = ctx.use(PLUGIN_JOBS).scoped(ctx)
    router = APIRouter()

    async def handle(job: JobContext, data: dict) -> dict:
        ops = await ctx.use(HOST_OPS).client(ctx)
        return await deliver(job, data, settings, ops)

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
