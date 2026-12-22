"""媒体库 App（Apple 客户端）的「媒体库有新片」。

网页、IM 和 Android 用剧卡（cards.py）：一张卡从开始下载讲到全部到齐，和订阅进度绑在一起。
媒体库 App 只关心「库里多了什么」，所以不进剧卡的状态机，直接吃 ``library.items.arrived``：
事件发出前已经按库攒过一批（arrivals.py，安静 5 分钟），一部片一条，好几部合成一条汇总。
订阅、手动下载、扫描进来的都在这个事件里，一条不漏。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from movieclaw_api.services.push import arrivals, card_content
from movieclaw_api.services.push.card_content import Snapshot
from movieclaw_api.services.push.dispatcher import spawn
from movieclaw_api.services.push.notify import AlertContent, notify
from movieclaw_db.engine import get_database

logger = logging.getLogger("movieclaw_api.push.library_app")


def on_arrived(payload: Any) -> None:
    spawn(_announce(payload))


async def _announce(payload: Any) -> None:
    from movieclaw_api.services.push.cards import audience, unit_pairs

    try:
        async with get_database().session() as session:
            members = await arrivals.recipients(payload.library_id, library_app=True)(session)
            per_member: dict[int, dict[int, list[tuple[int, int]]]] = {}
            for arrived in payload.items:
                units = list(unit_pairs(arrived.media, arrived.units)) or [(0, 0)]
                for member_id in await audience(session, members, arrived.media.id, None):
                    per_member.setdefault(member_id, {})[arrived.media.id] = units
        for member_id, items in per_member.items():
            if len(items) == 1:
                _announce_one(member_id, *next(iter(items.items())))
            else:
                arrivals.announce_summary(payload.library_id, member_id, items, apps="library")
    except Exception:  # noqa: BLE001 -- 推送绝不能影响业务主链路
        logger.exception("媒体库 App 的新片通知失败（已忽略）")


def _announce_one(member_id: int, item_id: int, units: list[tuple[int, int]]) -> None:
    snap = Snapshot(phase="final", item_id=item_id, arrived=tuple(units), loud=False)

    async def build(session: AsyncSession, recipient: int) -> AlertContent | None:
        return await card_content.build(session, recipient, snap)

    notify(
        "library.items.arrived",
        {member_id},
        build,
        collapse=("arrived", f"{member_id}:{item_id}"),
        apps="library",
    )
