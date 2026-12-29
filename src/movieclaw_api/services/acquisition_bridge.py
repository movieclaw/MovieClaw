"""获取领域对媒体库接口的实现（docs/design/library-boundary.md §10）。

媒体库经 ``services/library/acquisition.py`` 的接口向这里要信息、发通知；
这里读订阅、下载器、手动下载的表与服务。``downloads`` 系统模块启动时绑定。
按设计稿 §10.3 分批迁入：入库桥（完成判定、身份线索、来源、画质、入库后）在后续批次搬过来，
搬过来之前这里经入库模块现有的函数取下载器信息。
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Awaitable, Callable, Collection
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from movieclaw_api.services.library.acquisition import (
    AfterIngest,
    EntryDelivery,
    IdentityHint,
    IngestedFacts,
    SeasonTracking,
    TaskFiles,
)
from movieclaw_db.models import (
    DownloadAttemptStatus,
    DownloadFileSource,
    DownloadHint,
    FileSource,
    LibraryFile,
    ManualDownloadIntent,
    RuleSet,
    Subscription,
    SubscriptionDownloadAttempt,
    WantedItem,
    WantedStatus,
    utcnow,
)
from movieclaw_matcher import QualitySnapshot, RuleSetSpec
from movieclaw_matcher.seasons import SeasonMapping, mapping_for_task

logger = logging.getLogger("movieclaw_api.acquisition_bridge")

# 原地下载同名内容根的 task_files 短缓存：watchdog 连续单文件扫描共享同一份文件清单
_TASK_FILES_TTL_SECONDS = 15.0
_TASK_FILES_CACHE_LIMIT = 512
_task_files_cache: dict[tuple[str, str], tuple[float, TaskFiles]] = {}


def _disc_root_for(source: Path, *, root_path: Path | None = None) -> Path | None:
    """原盘文件（.../BDMV/... 或 .../VIDEO_TS/...）所属的原盘条目目录。"""
    for idx, part in enumerate(source.parts):
        if part.upper() in {"BDMV", "VIDEO_TS"} and idx > 0:
            candidate = Path(*source.parts[:idx])
            # 拒绝文件系统根（如 /BDMV/index.bdmv → "/"）或越出内容根之上的退化路径
            if candidate == candidate.parent:
                return None
            if (
                root_path is not None
                and candidate != root_path
                and root_path not in candidate.parents
            ):
                return None
            return candidate
    return None


class Acquisition:
    async def describe_origins(
        self, session: AsyncSession, rows: list[LibraryFile]
    ) -> dict[int, dict[str, Any]]:
        from movieclaw_api.services.acquisition_origin import derive_origins

        return await derive_origins(session, rows)

    async def paths_in_use(self) -> set[str] | None:
        """下载器当前的落盘根名；下载器不可达时 None（如实报「无法确认」）。

        用途是识别「下载器直接做种库内路径」这种非常规部署：那种部署下库里的条目目录名就是下载器的落盘根名，
        搬走（哪怕是同盘 rename）都会让做种任务找不到文件。
        按正常方式入库的库（复制或硬链接）目录名是规范化过的 ``标题 (年份)``，
        与种子原名不同，不会命中。
        """
        from movieclaw_api.services import acquisition_ingest

        briefs = await acquisition_ingest.downloader_briefs()
        if briefs is None:
            return None
        return {b.content_name for b in briefs if getattr(b, "content_name", "")}

    async def item_moved(
        self, session: AsyncSession, media_item_id: int, target_library_id: int
    ) -> bool:
        """订阅一并改挂目标库：不然下一集下载完又按旧库投递，用户刚搬完就被打回原形。"""
        subscription = (
            await session.execute(
                select(Subscription).where(Subscription.media_item_id == media_item_id)
            )
        ).scalar_one_or_none()
        if subscription is None or subscription.library_id == target_library_id:
            return False
        subscription.library_id = target_library_id
        subscription.updated_at = utcnow()
        await session.commit()
        return True

    async def identity_changed(
        self,
        session: AsyncSession,
        *,
        gained: Collection[int],
        displaced: Collection[int] = (),
        moved_file_ids: Collection[int] = (),
    ) -> None:
        """库存对账的两个方向：新条目的单元在库成立、关工单；被腾空的旧条目工单退回继续找。

        退回时把改挂走的文件原先的来源种子一并记进负面记忆（见 ``reopen_unfulfilled_wanted``），
        来源按文件 id 从下载领域的来源记录里查。
        """
        from movieclaw_api.services.download_sources import stamps_for_files
        from movieclaw_api.services.subscription import (
            close_fulfilled_wanted,
            reopen_unfulfilled_wanted,
        )

        for item_id in gained:
            await close_fulfilled_wanted(session, item_id)
        if not displaced:
            return
        stamps = await stamps_for_files(session, list(moved_file_ids))
        lost_sources = {(site, torrent) for site, torrent in stamps.values() if torrent}
        for item_id in displaced:
            await reopen_unfulfilled_wanted(session, item_id, lost_sources=lost_sources)

    async def title_hints(self, session: AsyncSession) -> list[tuple[str, str]]:
        """手动下载提交时锚定的「条目目录 → 副标题」（拼音名种子靠它认出中文片名）。"""
        rows = await session.execute(
            select(DownloadHint.save_path, DownloadHint.subtitle).order_by(DownloadHint.id)
        )
        return [(save_path, subtitle) for save_path, subtitle in rows.all()]

    async def download_roots(
        self, session: AsyncSession, *, paths: Collection[Path] | None = None
    ) -> dict[str, object]:
        """下载器任务的内容根或具体文件路径 → 来源 token（订阅 token 同时带投递快照）。

        原地下载（直接下进库根）的文件由扫描入账，作用域里没有种子信息；按订阅下载记录与手动下载意图
        记下的落点反查，删片时才能找到对应的下载器任务。

        逐集单集种子常共用同一个「保存目录/下载名」（issue #1422）：同一内容根下有多颗不同 hash 时，
        复用下载器文件清单（``task_files()``）按具体文件路径归属到真正写入它的种子；下载器不可达、
        读取失败或这些种子均不在概览中时，宁可不归属也不回落到目录级塌缩（与 ``_DeliveryProvenance``
        同口径），避免首次落库永久错记 ``info_hash``。传入 ``paths`` 时仅对命中待入账路径的
        同名内容根按需查询下载器，并对成功结果做短 TTL 缓存。
        """
        candidates_by_root: dict[str, list[tuple[str, object]]] = {}
        seen_by_root: dict[str, set[str]] = {}

        def _add_candidate(key: str, info_hash: str, token: object) -> None:
            normalized = info_hash.lower()
            seen = seen_by_root.setdefault(key, set())
            if normalized in seen:
                return
            seen.add(normalized)
            candidates_by_root.setdefault(key, []).append((normalized, token))

        attempts = (
            await session.execute(
                select(
                    SubscriptionDownloadAttempt.save_path,
                    SubscriptionDownloadAttempt.download_name,
                    SubscriptionDownloadAttempt.info_hash,
                    SubscriptionDownloadAttempt.downloader_id,
                    SubscriptionDownloadAttempt.submission,
                )
                .where(
                    SubscriptionDownloadAttempt.save_path.is_not(None),
                    SubscriptionDownloadAttempt.download_name.is_not(None),
                )
                .order_by(SubscriptionDownloadAttempt.id.desc())
            )
        ).all()
        for save_path, download_name, info_hash, downloader_id, submission in attempts:
            if save_path and download_name and info_hash:
                key = str(Path(save_path.rstrip("/")) / download_name)
                _add_candidate(key, info_hash, (info_hash.lower(), downloader_id, submission))
        manual = (
            await session.execute(
                select(
                    ManualDownloadIntent.save_path,
                    ManualDownloadIntent.download_name,
                    ManualDownloadIntent.info_hash,
                    ManualDownloadIntent.downloader_id,
                )
                .where(
                    ManualDownloadIntent.save_path.is_not(None),
                    ManualDownloadIntent.download_name.is_not(None),
                )
                .order_by(ManualDownloadIntent.id.desc())
            )
        ).all()
        for save_path, download_name, info_hash, downloader_id in manual:
            if save_path and download_name and info_hash:
                key = str(Path(save_path.rstrip("/")) / download_name)
                _add_candidate(key, info_hash, (info_hash.lower(), downloader_id))

        needed: set[str] | None = None
        if paths is not None:
            needed = set()
            for path in paths:
                needed.add(str(path))
                needed.update(str(parent) for parent in path.parents)

        roots: dict[str, object] = {}
        ambiguous: list[tuple[str, list[tuple[str, object]]]] = []
        for key, candidates in candidates_by_root.items():
            if len(candidates) == 1:
                roots[key] = candidates[0][1]
            elif needed is None or key in needed:
                ambiguous.append((key, candidates))

        if not ambiguous:
            return roots

        try:
            briefs = await self.download_tasks()
        except Exception:  # noqa: BLE001 -- 来源反查故障不能阻断媒体库扫描
            logger.warning("读取下载器任务概览失败，跳过同名多候选内容根归属", exc_info=True)
            briefs = None

        if briefs is None:
            # 状态未知时宁可不记，避免首次落库永久错记 info_hash
            return roots

        brief_by_hash = {
            str(b.info_hash).lower(): b for b in briefs if getattr(b, "info_hash", None)
        }
        now = time.monotonic()
        if len(_task_files_cache) > _TASK_FILES_CACHE_LIMIT:
            expired = [
                cache_key
                for cache_key, (cached_at, _) in _task_files_cache.items()
                if now - cached_at >= _TASK_FILES_TTL_SECONDS
            ]
            for cache_key in expired:
                _task_files_cache.pop(cache_key, None)
            if len(_task_files_cache) > _TASK_FILES_CACHE_LIMIT:
                _task_files_cache.clear()

        for key, candidates in ambiguous:
            present = [
                (info_hash, token, brief_by_hash[info_hash])
                for info_hash, token in candidates
                if info_hash in brief_by_hash
            ]
            if not present:
                # 均不在下载器概览中：没有逐文件证据，宁可不记
                continue
            root_path = Path(os.path.normpath(key))
            # 同名内容根在下载器中仍有在场种子：只按文件清单写入逐文件归属，不写目录级兜底，
            # 防止未命中清单的文件被错记到同目录另一颗种子名下（与 _DeliveryProvenance 同口径）。
            for info_hash, token, brief in present:
                cache_key = (key, info_hash)
                cached = _task_files_cache.get(cache_key)
                if cached is not None and now - cached[0] < _TASK_FILES_TTL_SECONDS:
                    task: TaskFiles | None = cached[1]
                else:
                    try:
                        found = await self.task_files([brief])
                    except Exception:  # noqa: BLE001 -- 单颗种子清单读取失败不影响其余
                        logger.warning(
                            "读取下载任务文件清单失败，跳过该任务的文件归属：hash=%s",
                            info_hash,
                            exc_info=True,
                        )
                        found = None
                    task = found[0] if found else None
                    if task is not None and task.files:
                        _task_files_cache[cache_key] = (now, task)
                if task is None:
                    continue
                for task_file in task.files:
                    if not task_file.selected or task_file.source is None:
                        continue
                    source_path = Path(os.path.normpath(str(task_file.source)))
                    roots.setdefault(str(source_path), token)
                    disc_root = _disc_root_for(source_path, root_path=root_path)
                    if disc_root is not None:
                        roots.setdefault(str(disc_root), token)

        return roots

    def season_mapping(self, token: object | None, current: list | dict | None) -> SeasonMapping:
        submission = token[2] if isinstance(token, tuple) and len(token) == 3 else None
        return mapping_for_task(submission, current)

    async def file_recorded(self, session: AsyncSession, file_id: int, token: object) -> None:
        from movieclaw_api.services.download_sources import record_source

        info_hash, downloader_id = token[:2]  # type: ignore[index]
        await record_source(
            session,
            file_id,
            info_hash=info_hash,
            downloader_id=downloader_id,
            site_id=None,
            torrent_id=None,
        )

    async def in_flight_subscription_file_ids(
        self, session: AsyncSession, file_ids: Collection[int]
    ) -> set[int]:
        """批量找出被在途订阅（GRABBED/DOWNLOADED 且 in_scope=True）阻塞、暂不宜腾空的文件。

        - 无订阅归属的普通/临时文件不阻塞；
        - 非原地监听导入（``FileSource.IMPORTED``）、身份已确认（``unidentified_code is None``）
          且自身单元已不在途的库副本，腾空它不会破坏下载器落点，不被同种子其余未入库集阻塞；
        - 原地下载（``FileSource.SCANNED``）文件直接位于下载器目录内，只要来源 hash 仍有在途
          订阅单元就阻塞腾空，避免提前清空落点（issue #1447）。
        """
        ids = sorted({int(fid) for fid in file_ids})
        if not ids:
            return set()
        file_rows = (
            await session.execute(
                select(
                    LibraryFile.id,
                    LibraryFile.source,
                    LibraryFile.media_item_id,
                    LibraryFile.season_number,
                    LibraryFile.episode_number,
                    LibraryFile.unidentified_code,
                    LibraryFile.info_hash,
                ).where(LibraryFile.id.in_(ids))  # type: ignore[union-attr]
            )
        ).all()
        if not file_rows:
            return set()

        hashes_by_file: dict[int, set[str]] = {}
        source_rows = (
            await session.execute(
                select(
                    DownloadFileSource.library_file_id,
                    DownloadFileSource.info_hash,
                ).where(
                    DownloadFileSource.library_file_id.in_(ids),  # type: ignore[attr-defined]
                    DownloadFileSource.info_hash.is_not(None),  # type: ignore[union-attr]
                )
            )
        ).all()
        for file_id, raw_hash in source_rows:
            if raw_hash:
                hashes_by_file.setdefault(int(file_id), set()).add(str(raw_hash).lower())
        for file_id, _src, _item, _s, _e, _unid, legacy_hash in file_rows:
            fid = int(file_id)
            if not hashes_by_file.get(fid) and legacy_hash:
                hashes_by_file.setdefault(fid, set()).add(str(legacy_hash).lower())

        all_hashes = sorted({h for hs in hashes_by_file.values() for h in hs})
        if not all_hashes:
            return set()

        wanted_rows = (
            await session.execute(
                select(
                    func.lower(WantedItem.info_hash),
                    WantedItem.media_item_id,
                    WantedItem.season_number,
                    WantedItem.episode_number,
                ).where(
                    func.lower(WantedItem.info_hash).in_(all_hashes),  # type: ignore[union-attr]
                    WantedItem.in_scope.is_(True),  # type: ignore[attr-defined]
                    WantedItem.status.in_(  # type: ignore[attr-defined]
                        (WantedStatus.GRABBED, WantedStatus.DOWNLOADED)
                    ),
                )
            )
        ).all()
        if not wanted_rows:
            return set()

        in_flight_by_hash: dict[str, set[tuple[int | None, int, int]]] = {}
        for norm_hash, item_id, season_number, episode_number in wanted_rows:
            if norm_hash:
                in_flight_by_hash.setdefault(str(norm_hash), set()).add(
                    (item_id, int(season_number), int(episode_number))
                )

        blocked: set[int] = set()
        for file_id, source, item_id, season_number, episode_number, unidentified_code, _lh in (
            file_rows
        ):
            fid = int(file_id)
            file_hashes = hashes_by_file.get(fid)
            if not file_hashes:
                continue
            in_flight_units: set[tuple[int | None, int, int]] = set()
            for h in file_hashes:
                in_flight_units.update(in_flight_by_hash.get(h, ()))
            if not in_flight_units:
                continue
            if (
                source == FileSource.IMPORTED
                and unidentified_code is None
                and (item_id, int(season_number), int(episode_number)) not in in_flight_units
            ):
                continue
            blocked.add(fid)
        return blocked

    async def has_in_flight_subscription(self, session: AsyncSession, file_id: int) -> bool:
        """文件来源种子是否仍挂着未确认入库的在途订阅单元（GRABBED/DOWNLOADED）。"""
        return bool(await self.in_flight_subscription_file_ids(session, [file_id]))

    # ---- 入库桥块 A、B：经模块属性调用（而非 from-import 绑定名），测试可打桩
    async def download_tasks(self) -> list | None:
        from movieclaw_api.services import acquisition_ingest

        return await acquisition_ingest.downloader_briefs()

    async def task_files(self, matches: list) -> list[TaskFiles] | None:
        from movieclaw_api.services import acquisition_ingest

        return await acquisition_ingest.task_files(matches)

    async def managed_claim(self, session: AsyncSession, entry: Path) -> bool:
        from movieclaw_api.services import acquisition_ingest

        return await acquisition_ingest.has_managed_download_claim(session, entry)

    async def redelivered_since(
        self, session: AsyncSession, entry: Path, since: datetime, info_hashes: list[str]
    ) -> bool:
        from movieclaw_api.services import acquisition_ingest

        return await acquisition_ingest.redelivered_since(session, entry.name, since, info_hashes)

    # ---- 入库桥块 C～G
    async def identity_hint(
        self, session: AsyncSession, info_hashes: list[str]
    ) -> IdentityHint | None:
        from movieclaw_api.services import acquisition_ingest

        return await acquisition_ingest.identity_hint(session, info_hashes)

    async def entry_delivery(
        self,
        session: AsyncSession,
        info_hashes: list[str],
        hint: IdentityHint | None,
        *,
        item_title: str,
        strategy: str,
        file_writers: Callable[[], Awaitable[dict[str, frozenset[str]]]],
        media_item_id: int | None = None,
    ) -> EntryDelivery:
        from movieclaw_api.services import acquisition_ingest

        return await acquisition_ingest.entry_delivery(
            session,
            info_hashes,
            hint,
            item_title=item_title,
            strategy=strategy,
            file_writers=file_writers,
            media_item_id=media_item_id,
        )

    async def delivered_quality(
        self, session: AsyncSession, rows: list[LibraryFile]
    ) -> dict[int, QualitySnapshot]:
        from movieclaw_api.services import acquisition_ingest

        return await acquisition_ingest.delivered_quality(session, rows)

    async def ingested(self, session: AsyncSession, facts: IngestedFacts) -> AfterIngest:
        from movieclaw_api.services import acquisition_ingest

        return await acquisition_ingest.ingested(session, facts)

    # ---- 去重排序与人工标注
    async def item_rules(
        self, session: AsyncSession, item_ids: set[int]
    ) -> dict[int, tuple[RuleSetSpec, bool]]:
        """订阅的规则组：版本偏好阶梯与「保留共存」（upgrade_keep_old）。"""
        rows = (
            await session.execute(
                select(Subscription.media_item_id, RuleSet.spec)
                .join(RuleSet, RuleSet.id == Subscription.rule_set_id)  # type: ignore[arg-type]
                .where(Subscription.media_item_id.in_(item_ids))  # type: ignore[union-attr]
            )
        ).all()
        out: dict[int, tuple[RuleSetSpec, bool]] = {}
        for item_id, spec_json in rows:
            try:
                spec = RuleSetSpec.model_validate(spec_json or {})
            except ValueError:
                spec = RuleSetSpec()
            out[int(item_id)] = (spec, bool(spec.upgrade_keep_old))
        return out

    async def units_in_upgrade(
        self, session: AsyncSession, item_ids: set[int]
    ) -> set[tuple[int, int, int]]:
        """洗版投递在途（与 upgrade.run_upgrade 的 in_flight 口径一致）的单元。"""
        in_flight = (
            DownloadAttemptStatus.ACTIVE,
            DownloadAttemptStatus.REPLACEMENT_PENDING,
            DownloadAttemptStatus.TRIAL,
            DownloadAttemptStatus.CLEANUP_PENDING,
            DownloadAttemptStatus.COMPLETED,
        )
        rows = (
            await session.execute(
                select(Subscription.media_item_id, SubscriptionDownloadAttempt.units)
                .join(
                    Subscription,
                    Subscription.id == SubscriptionDownloadAttempt.subscription_id,  # type: ignore[arg-type]
                )
                .where(
                    Subscription.media_item_id.in_(item_ids),  # type: ignore[union-attr]
                    SubscriptionDownloadAttempt.purpose == "upgrade",
                    SubscriptionDownloadAttempt.status.in_(in_flight),  # type: ignore[attr-defined]
                )
            )
        ).all()
        out: set[tuple[int, int, int]] = set()
        for item_id, units in rows:
            for u in units or []:
                if isinstance(u, list) and len(u) == 2:
                    out.add((int(item_id), int(u[0]), int(u[1])))
        return out

    async def source_annotated(
        self, session: AsyncSession, media_item_id: int, sources: dict[tuple[int, int], str]
    ) -> int:
        """已入库工单的画质快照跟上人工标注的片源（media-source-annotation.md）。

        NULL 交给既有回填（会用已标注的台账行构建）；
        ``{}`` 哨兵意味着当时无在位文件，同样不在此修补。
        人工标注片源即否定 Remux：显式写 False 而不是删键——快照落库一律全键（§16.2）。
        """
        if not sources:
            return 0
        wanted_rows = (
            (
                await session.execute(
                    select(WantedItem)
                    .join(Subscription, Subscription.id == WantedItem.subscription_id)
                    .where(
                        Subscription.media_item_id == media_item_id,
                        WantedItem.status == WantedStatus.IMPORTED,
                    )
                )
            )
            .scalars()
            .all()
        )
        now = utcnow()
        changed = 0
        for wanted in wanted_rows:
            media_source = sources.get((wanted.season_number, wanted.episode_number))
            if media_source is None or not wanted.quality:
                continue
            quality = dict(wanted.quality)
            quality["media_source"] = media_source
            quality["remux"] = False
            wanted.quality = quality
            wanted.updated_at = now
            changed += 1
        return changed

    async def season_tracking(
        self,
        session: AsyncSession,
        media_item_id: int,
        season_number: int,
        air_dates: dict[int, date | None],
        owned: set[int],
        today: date,
    ) -> SeasonTracking | None:
        from movieclaw_api.services.subscription import season_tracking

        return await season_tracking(session, media_item_id, season_number, air_dates, owned, today)
