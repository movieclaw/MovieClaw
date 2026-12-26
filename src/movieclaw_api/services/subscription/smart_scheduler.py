from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta

from pydantic import TypeAdapter
from sqlalchemy import update
from sqlmodel import select

from movieclaw_db.engine import get_database
from movieclaw_db.models import (
    DownloadAttemptStatus,
    MediaItem,
    SiteTorrent,
    Subscription,
    SubscriptionDownloadAttempt,
    WantedItem,
    WantedStatus,
    utcnow,
)
from movieclaw_db.models.scheduled_task import TriggerType
from movieclaw_matcher import RuleVerdict, TorrentCandidate
from movieclaw_scheduler import register_task

logger = logging.getLogger(__name__)
_lock = asyncio.Lock()


async def recover_submissions(session, *, now=None):
    from movieclaw_api.services.subscription.dispatch import dispatch
    from movieclaw_api.services.subscription.smart_submission import cancel_satisfied_intent

    now = now or utcnow()
    intents = (
        (
            await session.execute(
                select(SubscriptionDownloadAttempt)
                .where(
                    SubscriptionDownloadAttempt.status == DownloadAttemptStatus.SUBMITTING,
                    SubscriptionDownloadAttempt.updated_at <= now - timedelta(seconds=60),
                )
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    for intent in intents:
        intent_id = intent.id
        payload = intent.submission
        if not payload:
            continue
        subscription = await session.get(Subscription, intent.subscription_id)
        wanted_ids = payload.get("wanted_ids") or []
        upgrade_ids = payload.get("upgrade_ids") or []
        rows = (
            (
                await session.execute(
                    select(WantedItem).where(WantedItem.id.in_(wanted_ids + upgrade_ids))
                )
            )
            .scalars()
            .all()
        )
        wanted_rows = [r for r in rows if r.id in wanted_ids]
        upgrade_rows = [r for r in rows if r.id in upgrade_ids]
        # 恢复前先核对目标单元状态：订阅已删除、目标工单不存在，或全部缺口工单已入库
        # （且无待洗版目标）时直接取消意图，绝不继续重放或重新下载已入库剧集
        already_satisfied = (
            subscription is None
            or not rows
            or (not upgrade_rows and all(r.status == WantedStatus.IMPORTED for r in wanted_rows))
        )
        if already_satisfied:
            leased = await session.execute(
                update(SubscriptionDownloadAttempt)
                .where(
                    SubscriptionDownloadAttempt.id == intent.id,
                    SubscriptionDownloadAttempt.status == DownloadAttemptStatus.SUBMITTING,
                    SubscriptionDownloadAttempt.updated_at == intent.updated_at,
                )
                .values(updated_at=now)
            )
            if leased.rowcount != 1:
                await session.rollback()
                return
            await cancel_satisfied_intent(session, intent, now=now)
            logger.info("智能提交意图 #%s 目标单元已入库或已不存在，取消恢复", intent_id)
            continue
        retry_at = payload.get("retry_at")
        if retry_at and datetime.fromisoformat(retry_at) > now:
            continue  # 上次恢复失败，退避中
        leased = await session.execute(
            update(SubscriptionDownloadAttempt)
            .where(
                SubscriptionDownloadAttempt.id == intent.id,
                SubscriptionDownloadAttempt.status == DownloadAttemptStatus.SUBMITTING,
                SubscriptionDownloadAttempt.updated_at == intent.updated_at,
            )
            .values(updated_at=now)
        )
        if leased.rowcount != 1:
            await session.rollback()
            return
        await session.commit()
        item = await session.get(MediaItem, subscription.media_item_id)
        candidate = TypeAdapter(TorrentCandidate).validate_python(payload["candidate"])
        # 快照里的下载链接可能已被同步/搜索刷新，恢复前优先同步最新链接避免重放旧签名
        torrent_row = (
            await session.execute(
                select(SiteTorrent).where(
                    SiteTorrent.site_id == candidate.site_id,
                    SiteTorrent.torrent_id == candidate.torrent_id,
                )
            )
        ).scalar_one_or_none()
        if (
            torrent_row is not None
            and torrent_row.download_url
            and torrent_row.download_url != candidate.download_url
        ):
            candidate = replace(candidate, download_url=torrent_row.download_url)
            intent.submission = {
                **(intent.submission or {}),
                "candidate": TypeAdapter(TorrentCandidate).dump_python(candidate, mode="json"),
            }
            await session.commit()
        try:
            await dispatch(
                session,
                subscription=subscription,
                item=item,
                wanted_rows=wanted_rows,
                upgrade_rows=upgrade_rows,
                candidate=candidate,
                verdict=RuleVerdict(accepted=True),
                # i18n-ignore: audit source label for logs and activity payload
                source="智能提交恢复",
                submission_intent=intent,
            )
        except Exception:
            await session.rollback()
            logger.exception("智能提交恢复失败 #%s", intent_id)


async def run_due(session, *, now=None):
    from movieclaw_api.services.subscription.matching import evaluate_and_dispatch

    now = now or utcnow()
    due = (
        await session.execute(
            select(WantedItem.subscription_id)
            .join(Subscription, Subscription.id == WantedItem.subscription_id)
            .where(
                WantedItem.next_selection_at <= now,
                WantedItem.in_scope.is_(True),
                WantedItem.status == "wanted",
                Subscription.selection_mode == "smart",
                Subscription.status == "active",
            )
            .order_by(WantedItem.next_selection_at)
            .limit(100)
        )
    ).all()
    if due:
        # 无站点请求；共享管线从持久化候选恢复并重新核验。
        return await evaluate_and_dispatch(
            # i18n-ignore: audit source label for logs and activity payload
            session, [], source="智能等待到期", subscription_ids={r[0] for r in due}
        )
    return None


@register_task(
    "smart_selection_due",
    title="智能订阅等待到期",
    title_key="settings.scheduledTasks.catalog.smartSelectionDueTitle",
    trigger_type=TriggerType.INTERVAL,
    interval_seconds=30,
    description="恢复智能提交意图，并执行固定截止或观察窗口到期决策",
    description_key="settings.scheduledTasks.catalog.smartSelectionDueDescription",
)
async def smart_selection_due():
    async with _lock, get_database().session() as session:
        await recover_submissions(session)
        await run_due(session)


async def evaluate_requested(subscription_id: int):
    from movieclaw_api.services.subscription.matching import evaluate_and_dispatch

    async with _lock, get_database().session() as session:
        await evaluate_and_dispatch(
            # i18n-ignore: audit source label for logs and activity payload
            session, [], source="用户请求立即下载", subscription_ids={subscription_id}
        )
