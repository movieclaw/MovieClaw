"""删片时「同时删除下载任务和源文件」（docs/design/library-boundary.md §4；issue #622）。

下载模块是媒体库「删除参与方」的第一个使用者：媒体库只知道有这么个选项、用户勾了没，
种子、下载器、H&R 这些都在这里判断。

- **预览**（只读）：这次要删的文件来自哪些下载任务；哪些能删、哪些为什么保留；硬链接入库时
  只删库文件不释放空间；源文件删除不可恢复；
- **后续任务**（用户勾选后，随删除同一次提交建出）：执行时重新校验一遍，再逐个删任务和数据。
  单个失败不中断其余，失败时发系统通知（会推送到手机）并让任务失败、可在任务中心重试；
  全部处理完后清掉这些文件的来源记录（谁的数据谁清理）。

能删的安全线：下载器配置还在、MovieClaw 自己投递的（或不知道归属的扫描来源）、没有 H&R 风险、
不再供着媒体库里别的文件。删种前的否决钩子（``dl.torrent.before-delete``）在执行时照常询问。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import delete, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from movieclaw_api.exceptions import AppException, UpstreamServiceException, exception_fields
from movieclaw_api.i18n import messages, t
from movieclaw_api.i18n.stored import (
    exception_reference,
    reference,
    reference_fields,
    render_value,
    source_render,
)
from movieclaw_api.services import jobs
from movieclaw_api.services.download_sources import FileTorrent, torrents_for_files
from movieclaw_api.services.library.delete_participants import (
    DeleteParticipant,
    DeleteRequest,
    Preview,
    PreviewLine,
)
from movieclaw_api.services.library.layout import (
    IN_PROGRESS_MARKERS,
    VIDEO_EXTS,
    explicit_unit,
)
from movieclaw_db.engine import get_database
from movieclaw_db.models import (
    DownloadFileSource,
    FileState,
    IngestEntry,
    IngestStatus,
    LibraryFile,
    MediaItem,
    NoticeSeverity,
    Subscription,
    SubscriptionDownloadAttempt,
    SubscriptionStatus,
)

logger = logging.getLogger("movieclaw_api.remove_source")

PARTICIPANT_ID = "remove-source"
JOB_TYPE = "downloads.remove-source"
NOTICE_PREFIX = "downloads.remove-source:"


def _listed(parts: list, separator: str = "common.list.separator") -> dict:
    return {"message_list": parts, "separator_key": separator}


async def _others(session: AsyncSession, file_ids: tuple[int, ...], media_item_id: int) -> dict:
    """种子还供着的别的文件，说成人话：「同一部片的另外 3 个文件」「《电影乙》」「没识别的文件」。

    不按插件 / 条目定制，只按文件归属分三类。"""
    rows = (
        await session.execute(
            select(LibraryFile.media_item_id, MediaItem.title)
            .join(MediaItem, MediaItem.id == LibraryFile.media_item_id, isouter=True)
            .where(LibraryFile.id.in_(file_ids))  # type: ignore[union-attr]
        )
    ).all()
    same = sum(1 for item_id, _ in rows if item_id == media_item_id)
    titles = sorted({title for item_id, title in rows if item_id not in (None, media_item_id)})
    unknown = sum(1 for item_id, _ in rows if item_id is None)
    parts: list = []
    if same:
        parts.append(reference("download.removal.sameItemFiles", count=same))
    if titles:
        shown = _listed([reference("download.removal.workTitle", title=t) for t in titles[:3]])
        if len(titles) > 3:
            shown = reference("download.removal.titlesMore", titles=shown, count=len(titles))
        parts.append(shown)
    if unknown:
        parts.append(reference("download.removal.unknownFiles", count=unknown))
    return _listed(parts) if parts else reference("download.removal.otherLibraryFiles")


async def _skip_reason(
    session: AsyncSession, torrent: FileTorrent, request: DeleteRequest
) -> dict | None:
    """这个任务为什么不能删（文案引用）；能删返回 None。"""
    if torrent.downloader_id is None:
        return reference("download.removal.skipNoDownloader")
    if torrent.owned_by_movieclaw is False:
        return reference("download.removal.skipNotOwned")
    if torrent.hit_and_run:
        return reference("download.removal.skipHitAndRun")
    if torrent.other_file_ids:
        others = await _others(session, torrent.other_file_ids, request.media_item_id)
        return reference("download.removal.skipSharedFiles", others=others)
    return None


def _name(torrent: FileTorrent) -> str:
    return torrent.title or torrent.info_hash[:12]


async def _assess(
    session: AsyncSession, request: DeleteRequest
) -> list[tuple[FileTorrent, dict | None]]:
    torrents = await torrents_for_files(session, [f.id for f in request.files])
    return [(t, await _skip_reason(session, t, request)) for t in torrents]


def _counted(items: list[tuple[Any, str]]) -> list[tuple[Any, str]]:
    """同一句合并成一行，重复的注明「（N 个任务）」；保持首次出现的顺序。"""
    counts: dict[str, list] = {}
    for text, tone in items:
        slot = counts.setdefault(json.dumps([text, tone], sort_keys=True), [text, tone, 0])
        slot[2] += 1
    return [
        (text if n == 1 else reference("download.removal.taskCount", text=text, count=n), tone)
        for text, tone, n in counts.values()
    ]


def _hardlinked(request: DeleteRequest) -> bool:
    """要删的库文件里有没有和别处是同一份数据的（硬链接）。只看文件系统。"""
    for file in request.files:
        try:
            if os.stat(file.path).st_nlink > 1:
                return True
        except OSError:
            continue
    return False


async def _subscription_tracking(session: AsyncSession, torrents: list[FileTorrent]) -> bool:
    ids = {t.subscription_id for t in torrents if t.subscription_id is not None}
    if not ids:
        return False
    statuses = (
        await session.execute(
            select(Subscription.status).where(Subscription.id.in_(ids))  # type: ignore[union-attr]
        )
    ).scalars()
    return any(status == SubscriptionStatus.ACTIVE for status in statuses)


async def preview(request: DeleteRequest) -> Preview:
    from movieclaw_api.services.download_tasks import plan_delete_download_task

    async with get_database().session() as session:
        assessed = await _assess(session, request)
        if not assessed:
            return Preview(
                available=False,
                reason=t("download.removal.noTask"),
            )
        lines: list[PreviewLine] = []
        found: list[tuple[dict, str]] = []
        deletable: list[FileTorrent] = []
        kept: list[dict] = []
        for torrent, reason in assessed:
            if reason is not None:
                kept.append(reference("download.removal.kept", name=_name(torrent), reason=reason))
                continue
            assert torrent.downloader_id is not None
            try:
                plan = await plan_delete_download_task(
                    session, downloader_id=torrent.downloader_id, info_hash=torrent.info_hash
                )
            except AppException as exc:
                kept.append(
                    reference(
                        "download.removal.kept",
                        name=_name(torrent),
                        reason=exception_reference(exc),
                    )
                )
                continue
            if plan.exists is False:
                kept.append(
                    reference(
                        "download.removal.missingInDownloader",
                        name=_name(torrent),
                        downloader=plan.downloader_name,
                    )
                )
                continue
            deletable.append(torrent)
            if plan.exists is None:
                found.append(
                    (
                        reference(
                            "download.removal.downloaderUnreachable",
                            downloader=plan.downloader_name,
                            name=_name(torrent),
                        ),
                        "warn",
                    )
                )
            else:
                found.append(
                    (
                        reference(
                            "download.removal.willDelete",
                            downloader=plan.downloader_name,
                            name=plan.title or _name(torrent),
                        ),
                        "info",
                    )
                )
        tracking = await _subscription_tracking(session, deletable)

    # 追更的剧常是同名季包重发多次（hash 不同、名字相同）：同一句只列一次，后面注明个数
    lines.extend(PreviewLine(text=render_value(text), tone=tone) for text, tone in _counted(found))
    kept_lines = [render_value(text) for text, _ in _counted([(k, "warn") for k in kept])]
    lines.extend(PreviewLine(text=text, tone="warn") for text in kept_lines)
    if not deletable:
        return Preview(available=False, reason=t("common.list.issueSeparator").join(kept_lines))
    if _hardlinked(request):
        # 媒体库的预览已经说了「只删库文件不释放空间」，这里只说勾上之后的事
        lines.append(PreviewLine(text=t("download.removal.hardlinkedFreed")))
    else:
        lines.append(PreviewLine(text=t("download.removal.sourceDeleted")))
    if tracking:
        lines.append(PreviewLine(text=t("download.removal.subscriptionTracking"), tone="warn"))
    lines.append(PreviewLine(text=t("download.removal.irreversible"), tone="danger"))
    return Preview(available=True, lines=tuple(lines))


PARTICIPANT = DeleteParticipant(
    label=messages("zh-Hans")["download.removal.optionLabel"],
    label_key="download.removal.optionLabel",
    help=messages("zh-Hans")["download.removal.optionHelp"],
    help_key="download.removal.optionHelp",
    preview=preview,
    job_type=JOB_TYPE,
)


@jobs.register_job_handler(JOB_TYPE)
async def run_remove_source(context: jobs.JobContext, input_data: dict[str, Any]) -> dict[str, Any]:
    """执行时重新校验，再逐个删；单个失败不中断其余。"""
    from movieclaw_api.services.download_tasks import delete_download_task
    from movieclaw_api.services.system_notice import upsert_notice

    request = DeleteRequest.model_validate(input_data["request"])
    db = get_database()
    async with db.session() as session:
        assessed = await _assess(session, request)
    removed: list[str] = []
    kept: list[dict] = []
    failures: list[dict] = []
    for torrent, reason in assessed:
        await context.raise_if_cancelled()
        if reason is not None:
            kept.append(reference("download.removal.kept", name=_name(torrent), reason=reason))
            continue
        assert torrent.downloader_id is not None
        try:
            async with db.session() as session:
                await delete_download_task(
                    session,
                    downloader_id=torrent.downloader_id,
                    info_hash=torrent.info_hash,
                    delete_files=True,
                )
            removed.append(_name(torrent))
        except AppException as exc:
            failures.append(
                reference(
                    "download.removal.deleteFailed",
                    name=_name(torrent),
                    error=exception_reference(exc),
                )
            )
            logger.warning("删片联动删种失败 hash=%s：%s", torrent.info_hash, exc.message)
        except Exception as exc:  # noqa: BLE001 -- 单项异常不中断其余
            failures.append(
                reference("download.removal.deleteFailed", name=_name(torrent), error=str(exc))
            )
            logger.warning("删片联动删种异常 hash=%s", torrent.info_hash, exc_info=True)

    parts: list = []
    if removed:
        names = _listed([text for text, _ in _counted([(name, "") for name in removed])])
        parts.append(reference("download.removal.removed", count=len(removed), names=names))
    parts.extend(text for text, _ in _counted([(k, "") for k in kept]))
    if failures:
        message = reference(
            "download.removal.summary",
            parts=_listed([*parts, *failures], "common.list.issueSeparator"),
        )
        async with db.session() as session:
            await upsert_notice(
                session,
                dedupe_key=f"{NOTICE_PREFIX}{context.job_id}",
                severity=NoticeSeverity.WARNING,
                source="downloads",
                title_key="notify.removeSourceFailed.title",
                message_key="notify.removeSourceFailed.body",
                message_params={"title": request.title, "detail": message},
                payload={"job_id": context.job_id, "action_href": "/activity"},
            )
        raise jobs.JobFailed(**reference_fields(message), code="REMOVE_SOURCE_FAILED")

    # 处理完了：这些文件的来源记录不再需要（谁的数据谁清理）
    async with db.session() as session:
        await session.execute(
            delete(DownloadFileSource).where(
                DownloadFileSource.library_file_id.in_(  # type: ignore[attr-defined]
                    [f.id for f in request.files]
                )
            )
        )
        await session.commit()
    message = (
        reference("download.removal.summary", parts=_listed(parts, "common.list.issueSeparator"))
        if parts
        else reference("download.removal.nothingToDelete")
    )
    return {
        **reference_fields(message),
        "removed": removed,
        "kept": [source_render(k) for k in kept],
    }


# ---------------------------------------------------------------------- 网盘库腾空本地之后

_SWEEP_HASH_CHUNK = 500
_MAX_LANDING_SCAN_DEPTH = 32
_MAX_LANDING_SCAN_ENTRIES = 10_000
_IGNORE_VIDEO_MARKERS = ("sample",)
_BLOCKING_INGEST_STATUSES = (IngestStatus.PENDING, IngestStatus.FAILED)


@dataclass(frozen=True)
class _LandingScan:
    fingerprint: str
    videos: tuple[tuple[Path, int], ...]
    has_in_progress: bool = False
    disc_count: int = 0
    unsafe: bool = False


def _safe_relative_parts(raw: str | None) -> tuple[str, ...] | None:
    """校验下载器/台账上报的相对路径，拒绝绝对路径、空字符与 ``..`` 逃逸。"""
    if not raw or "\x00" in raw:
        return None
    rel = PurePosixPath(raw.replace("\\", "/"))
    if rel.is_absolute() or not rel.parts or any(part in ("", ".", "..") for part in rel.parts):
        return None
    return rel.parts


def _paths_overlap(entry_path: str, landing_path: str) -> bool:
    ep = os.path.normpath(entry_path)
    lp = os.path.normpath(landing_path)
    return ep == lp or ep.startswith(lp + "/") or lp.startswith(ep + "/")


def _scan_landing_path(landing_path: Path, unselected_incomplete: set[str]) -> _LandingScan:
    """只读扫描任务落点路径（线程池内运行）：不跟随符号链接、忽略隐藏目录与未选分片。

    常规隐藏文件（如 ``.DS_Store``）与 ``ingest._snapshot`` 同口径计入指纹，
    但不收集为待入库视频或下载中标记，避免指纹恒失配造成误拦。
    """
    try:
        root_stat = os.lstat(landing_path)
    except FileNotFoundError:
        return _LandingScan(fingerprint="0:0:0", videos=())
    except OSError:
        return _LandingScan(fingerprint="", videos=(), unsafe=True)
    if stat.S_ISLNK(root_stat.st_mode):
        return _LandingScan(fingerprint="0:0:0", videos=())

    total = 0
    count = 0
    max_mtime = 0.0
    has_in_progress = False
    disc_roots: set[Path] = set()
    videos: list[tuple[Path, int]] = []
    visited = 0

    def visit_file(
        path: Path, st: os.stat_result, *, inside_disc: bool, hidden: bool = False
    ) -> None:
        nonlocal total, count, max_mtime, has_in_progress
        norm = os.path.normpath(str(path))
        total += st.st_size
        count += 1
        max_mtime = max(max_mtime, st.st_mtime)
        if hidden or norm in unselected_incomplete:
            return
        lower = path.name.lower()
        matched_marker = next((m for m in IN_PROGRESS_MARKERS if lower.endswith(m)), None)
        if matched_marker is not None:
            # 开启 .!qB/.part 后缀时，未选中分片在磁盘上会附带未完成后缀，剥离后再比对
            if norm[: -len(matched_marker)] in unselected_incomplete:
                return
            has_in_progress = True
            return
        if (
            not inside_disc
            and path.suffix.lower() in VIDEO_EXTS
            and not any(marker in lower for marker in _IGNORE_VIDEO_MARKERS)
        ):
            videos.append((path, st.st_size))

    if not stat.S_ISDIR(root_stat.st_mode):
        visit_file(
            landing_path,
            root_stat,
            inside_disc=False,
            hidden=landing_path.name.startswith("."),
        )
        return _LandingScan(
            fingerprint=f"{total}:{count}:{int(max_mtime)}",
            videos=tuple(videos),
            has_in_progress=has_in_progress,
        )

    stack: list[tuple[Path, int, bool]] = [(landing_path, 0, False)]
    while stack:
        current, depth, inside_disc = stack.pop()
        if depth > _MAX_LANDING_SCAN_DEPTH:
            return _LandingScan(fingerprint="", videos=(), unsafe=True)
        if current.name.upper() in ("BDMV", "VIDEO_TS"):
            disc_roots.add(current.parent)
            inside_disc = True
        try:
            with os.scandir(current) as it:
                children = sorted(it, key=lambda e: e.name)
        except OSError:
            return _LandingScan(fingerprint="", videos=(), unsafe=True)
        for child in children:
            visited += 1
            if visited > _MAX_LANDING_SCAN_ENTRIES:
                return _LandingScan(fingerprint="", videos=(), unsafe=True)
            try:
                if child.is_symlink():
                    continue
                if child.is_dir(follow_symlinks=False):
                    if not child.name.startswith("."):
                        stack.append((Path(child.path), depth + 1, inside_disc))
                elif child.is_file(follow_symlinks=False):
                    visit_file(
                        Path(child.path),
                        child.stat(follow_symlinks=False),
                        inside_disc=inside_disc,
                        hidden=child.name.startswith("."),
                    )
            except OSError:
                continue

    return _LandingScan(
        fingerprint=f"{total}:{count}:{int(max_mtime)}",
        videos=tuple(sorted(videos)),
        has_in_progress=has_in_progress,
        disc_count=len(disc_roots),
    )


async def _resolve_task_landing(
    session: AsyncSession, *, downloader_id: int, info_hash: str
) -> tuple[list[Path], set[str]]:
    """解析下载任务在本机视角的落点路径（顶层目录或单文件），以及未选中的未完成文件路径。"""
    from movieclaw_api.services.download_tasks import _adapter_for
    from movieclaw_api.services.torrent_submit import translate_to_local
    from movieclaw_db.repositories.downloader_repo import DownloaderRepository
    from movieclaw_downloader import DownloaderException

    normalized_hash = info_hash.lower()
    landing_paths: list[Path] = []
    seen: set[str] = set()
    unselected_incomplete: set[str] = set()

    def add_landing(base: str, root_segment: str) -> None:
        candidate = os.path.normpath(os.path.join(base, root_segment))
        if candidate not in seen:
            seen.add(candidate)
            landing_paths.append(Path(candidate))

    repository = DownloaderRepository(session)
    row = await repository.get(downloader_id)
    if row is not None:
        adapter = _adapter_for(repository, row)
        try:
            status = await adapter.get_torrent(normalized_hash, include_files=True)
        except DownloaderException as exc:
            raise UpstreamServiceException(**exception_fields(exc)) from exc
        finally:
            try:
                await adapter.close()
            except Exception:  # noqa: BLE001
                logger.warning("关闭下载器「%s」连接失败", row.name, exc_info=True)
        if status is not None and status.save_path:
            local_save = translate_to_local(status.save_path, row.path_mappings)
            if local_save:
                for torrent_file in status.files or ():
                    parts = _safe_relative_parts(torrent_file.path)
                    if parts is None:
                        continue
                    add_landing(local_save, parts[0])
                    if (
                        not torrent_file.selected
                        and (torrent_file.completed_bytes or 0) < torrent_file.size_bytes
                    ):
                        unselected_incomplete.add(
                            os.path.normpath(os.path.join(local_save, *parts))
                        )
                if not landing_paths:
                    name_parts = _safe_relative_parts(status.name)
                    if name_parts is not None and len(name_parts) == 1:
                        add_landing(local_save, name_parts[0])

    if not landing_paths:
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt)
                .where(func.lower(SubscriptionDownloadAttempt.info_hash) == normalized_hash)
                .order_by(SubscriptionDownloadAttempt.id.desc())  # type: ignore[union-attr]
                .limit(1)
            )
        ).scalar_one_or_none()
        if attempt is not None and attempt.save_path:
            name_parts = _safe_relative_parts(attempt.download_name)
            if name_parts is not None and len(name_parts) == 1:
                add_landing(attempt.save_path, name_parts[0])

    return landing_paths, unselected_incomplete


async def _release_cleanup_blocker(
    session: AsyncSession, *, downloader_id: int, info_hash: str
) -> dict | None:
    """删种前复核任务落点目录：存在待处理/失败入库条目或未入库视频文件时返回保留原因
    （issue #1433）。
    """
    landing_paths, unselected_incomplete = await _resolve_task_landing(
        session, downloader_id=downloader_id, info_hash=info_hash
    )
    if not landing_paths:
        return None

    normalized_landings = [os.path.normpath(str(p)) for p in landing_paths]
    exact_and_ancestors: set[str] = set()
    for lp in normalized_landings:
        exact_and_ancestors.add(lp)
        for parent in Path(lp).parents:
            parent_str = os.path.normpath(str(parent))
            if parent_str not in ("", "/"):
                exact_and_ancestors.add(parent_str)

    conditions: list[Any] = [IngestEntry.entry_path.in_(exact_and_ancestors)]  # type: ignore[union-attr]
    for lp in normalized_landings:
        if lp != "/":
            conditions.append(
                IngestEntry.entry_path.startswith(lp + "/", autoescape=True)  # type: ignore[attr-defined]
            )
    candidate_entries = list(
        (await session.execute(select(IngestEntry).where(or_(*conditions)))).scalars().all()
    )
    overlapping_entries = [
        entry
        for entry in candidate_entries
        if any(_paths_overlap(entry.entry_path, lp) for lp in normalized_landings)
    ]
    if any(entry.status in _BLOCKING_INGEST_STATUSES for entry in overlapping_entries):
        return reference("download.removal.skipPendingIngest")

    entries_by_path = {os.path.normpath(e.entry_path): e for e in overlapping_entries}
    source_files: list[LibraryFile] | None = None
    attempt_submission: dict | None = None
    attempt_loaded = False
    item_mappings: dict[int, list | dict | None] | None = None
    normalized_hash = info_hash.lower()

    for landing_path, lp in zip(landing_paths, normalized_landings, strict=True):
        scan = await asyncio.to_thread(_scan_landing_path, landing_path, unselected_incomplete)
        if scan.unsafe or scan.has_in_progress:
            return reference("download.removal.skipUningestedFiles")
        if not scan.videos and not scan.disc_count:
            continue
        exact_entry = entries_by_path.get(lp)
        if exact_entry is not None:
            if exact_entry.status == IngestStatus.IGNORED:
                continue
            if (
                exact_entry.status in (IngestStatus.IMPORTED, IngestStatus.SKIPPED)
                and exact_entry.fingerprint == scan.fingerprint
            ):
                continue

        if scan.disc_count and not scan.videos:
            if source_files is None:
                source_files = await _source_library_files(session, normalized_hash)
            if len(source_files) < scan.disc_count:
                return reference("download.removal.skipUningestedFiles")
            continue

        video_norm_paths = [os.path.normpath(str(path)) for path, _ in scan.videos]
        direct_paths = {
            os.path.normpath(p)
            for p in (
                await session.execute(
                    select(LibraryFile.file_path).where(
                        LibraryFile.state == FileState.IN_PLACE,
                        LibraryFile.file_path.in_(video_norm_paths),  # type: ignore[union-attr]
                    )
                )
            )
            .scalars()
            .all()
        }
        remaining = [
            (path, size)
            for path, size in scan.videos
            if os.path.normpath(str(path)) not in direct_paths
        ]
        if not remaining:
            continue

        if source_files is None:
            source_files = await _source_library_files(session, normalized_hash)
        if not attempt_loaded:
            attempt_row = (
                await session.execute(
                    select(SubscriptionDownloadAttempt.submission)
                    .where(func.lower(SubscriptionDownloadAttempt.info_hash) == normalized_hash)
                    .order_by(SubscriptionDownloadAttempt.id.desc())  # type: ignore[union-attr]
                    .limit(1)
                )
            ).scalar_one_or_none()
            attempt_submission = attempt_row if isinstance(attempt_row, dict) else None
            attempt_loaded = True
        if item_mappings is None:
            media_ids = {lf.media_item_id for lf in source_files if lf.media_item_id is not None}
            if media_ids:
                rows = (
                    await session.execute(
                        select(MediaItem.id, MediaItem.season_mapping).where(
                            MediaItem.id.in_(media_ids)  # type: ignore[union-attr]
                        )
                    )
                ).all()
                item_mappings = {item_id: mapping for item_id, mapping in rows}
            else:
                item_mappings = {}

        from movieclaw_matcher.seasons import mapping_for_task, translate_unit

        unused = set(range(len(source_files)))
        for video_path, video_size in remaining:
            video_unit = explicit_unit(video_path.stem)
            matched = next(
                (
                    idx
                    for idx in unused
                    if source_files[idx].size_bytes == video_size
                    and _library_file_unit_matches(
                        source_files[idx],
                        video_unit,
                        attempt_submission=attempt_submission,
                        item_mappings=item_mappings,
                        mapping_for_task=mapping_for_task,
                        translate_unit=translate_unit,
                    )
                ),
                None,
            )
            if matched is None:
                return reference("download.removal.skipUningestedFiles")
            unused.remove(matched)
    return None


def _library_file_unit_matches(
    lf: LibraryFile,
    raw_unit: tuple[int, int] | None,
    *,
    attempt_submission: dict | None,
    item_mappings: dict[int, list | dict | None],
    mapping_for_task: Any,
    translate_unit: Any,
) -> bool:
    if raw_unit is None or lf.season_number is None or lf.episode_number is None:
        return True
    target = (lf.season_number, lf.episode_number)
    if target == raw_unit:
        return True
    mapping = mapping_for_task(
        attempt_submission,
        item_mappings.get(lf.media_item_id) if lf.media_item_id is not None else None,
    )
    return translate_unit(mapping, raw_unit[0], raw_unit[1]) == target


async def _source_library_files(session: AsyncSession, normalized_hash: str) -> list[LibraryFile]:
    return list(
        (
            await session.execute(
                select(LibraryFile)
                .join(DownloadFileSource, DownloadFileSource.library_file_id == LibraryFile.id)
                .where(
                    func.lower(DownloadFileSource.info_hash) == normalized_hash,
                    LibraryFile.state == FileState.IN_PLACE,
                )
            )
        )
        .scalars()
        .all()
    )


async def _still_local_file_ids(session: AsyncSession, torrents: list[FileTorrent]) -> set[int]:
    others = sorted({i for t in torrents for i in t.other_file_ids})
    if not others:
        return set()
    local: set[int] = set()
    for idx in range(0, len(others), _SWEEP_HASH_CHUNK):
        chunk = others[idx : idx + _SWEEP_HASH_CHUNK]
        local.update(
            (
                await session.execute(
                    select(LibraryFile.id).where(
                        LibraryFile.id.in_(chunk),  # type: ignore[union-attr]
                        LibraryFile.local_bytes.is_(True),  # type: ignore[attr-defined]
                    )
                )
            )
            .scalars()
            .all()
        )
    return local


async def _notify_release_cleanup_failed(
    db: Any, *, dedupe_key: str, failures: list[Any]
) -> None:
    from movieclaw_api.services.system_notice import upsert_notice

    async with db.session() as session:
        await upsert_notice(
            session,
            dedupe_key=dedupe_key,
            severity=NoticeSeverity.WARNING,
            source="downloads",
            title_key="notify.cloudSourceKept.title",
            message_key="notify.cloudSourceKept.body",
            message_params={
                "detail": {
                    "message_list": failures,
                    "separator_key": "notify.details.separator",
                }
            },
            payload={"action_href": "/downloads"},
        )


def _eligible_for_release_cleanup(torrent: FileTorrent, still_local: set[int]) -> bool:
    return not (
        torrent.downloader_id is None
        or torrent.owned_by_movieclaw is False
        or torrent.hit_and_run
        or still_local.intersection(torrent.other_file_ids)
    )


async def after_local_released(released: Any) -> None:
    """库文件传到网盘、本地腾空了：来源种子不再供着任何本地库文件时删掉下载任务
    （docs/design/cloud-storage.md §6.3）。

    保留的：设置里关了、不是 MovieClaw 投递的、有 H&R 考核的、下载器配置没了的、还供着库里别的
    本地文件的、还没下完或名下还有没入库单元的（季包一集先腾空不代表整包干完，issue #943；
    等最后一个文件腾空时再判一次，并由 ``sweep_released_download_tasks`` 在腾空巡检中兜底重判）、
    落点目录里仍有待处理/失败入库条目或未入库视频文件的（issue #1433）。
    硬链接入库时这一步才让空间真正回来。删不掉或因目录保护保留时发系统通知。
    """
    from movieclaw_api.services.download_tasks import (
        delete_download_task,
        download_task_finished,
    )
    from movieclaw_api.services.system_notice import resolve_notices
    from movieclaw_api.settings import DriveReleaseSetting, get_setting_store

    policy = await get_setting_store().get(DriveReleaseSetting)
    if not policy.remove_download_tasks:
        return
    db = get_database()
    async with db.session() as session:
        torrents = await torrents_for_files(session, [released.file_id])
        still_local = await _still_local_file_ids(session, torrents)
    failures: list[Any] = []
    for torrent in torrents:
        if not _eligible_for_release_cleanup(torrent, still_local):
            continue
        assert torrent.downloader_id is not None
        notice_key = f"{NOTICE_PREFIX}released-sweep:{torrent.info_hash.lower()}"
        blocker: dict | None = None
        try:
            async with db.session() as session:
                if not await download_task_finished(
                    session, downloader_id=torrent.downloader_id, info_hash=torrent.info_hash
                ):
                    logger.info("网盘库腾空本地，但下载任务还没干完，先保留：%s", _name(torrent))
                    continue
                blocker = await _release_cleanup_blocker(
                    session, downloader_id=torrent.downloader_id, info_hash=torrent.info_hash
                )
                if blocker is None:
                    await delete_download_task(
                        session,
                        downloader_id=torrent.downloader_id,
                        info_hash=torrent.info_hash,
                        delete_files=True,
                        by_user=False,
                    )
        except AppException as exc:
            failures.append(f"「{_name(torrent)}」：{exc.message}")
            continue
        except Exception as exc:  # noqa: BLE001 -- 单项异常不中断其余
            failures.append(f"「{_name(torrent)}」：{exc}")
            logger.warning("腾空后删种异常 hash=%s", torrent.info_hash, exc_info=True)
            continue
        if blocker is not None:
            logger.warning(
                "网盘库腾空本地后保留下载任务 hash=%s：%s",
                torrent.info_hash,
                source_render(blocker),
            )
            await _notify_release_cleanup_failed(
                db,
                dedupe_key=notice_key,
                failures=[reference("download.removal.kept", name=_name(torrent), reason=blocker)],
            )
            continue
        logger.info("网盘库腾空本地后删除下载任务：%s", _name(torrent))
        try:
            async with db.session() as session:
                await resolve_notices(session, dedupe_key=notice_key)
        except Exception:  # noqa: BLE001 -- 告警消退失败不能把已成功的删种误报成失败
            logger.warning("消退腾空删种告警失败 key=%s", notice_key, exc_info=True)
    if failures:
        await _notify_release_cleanup_failed(
            db, dedupe_key=f"{NOTICE_PREFIX}released:{released.file_id}", failures=failures
        )


async def sweep_released_download_tasks() -> int:
    """兜底清种：本地已腾空但下载器里仍残留的已完成任务，重跑 ``after_local_released`` 口径。

    腾空那一刻可能因整包未下完、尚有未入库单元、下载器短暂不可达或落点目录仍有未入库文件而保留
    （issue #1422、#1433）；挂在 ``drive_release_sweep`` 末尾，避免一次返回 False 后永久跳过。
    """
    from movieclaw_api.services.download_tasks import (
        delete_download_task,
        download_task_finished,
        existing_completed_hashes,
    )
    from movieclaw_api.services.system_notice import resolve_notices
    from movieclaw_api.settings import DriveReleaseSetting, get_setting_store

    policy = await get_setting_store().get(DriveReleaseSetting)
    if not policy.remove_download_tasks:
        return 0
    db = get_database()
    async with db.session() as session:
        downloader_ids = [
            dl_id
            for dl_id in (
                await session.execute(
                    select(DownloadFileSource.downloader_id)
                    .distinct()
                    .join(LibraryFile, LibraryFile.id == DownloadFileSource.library_file_id)
                    .where(
                        LibraryFile.local_bytes.is_(False),  # type: ignore[attr-defined]
                        LibraryFile.local_released_at.is_not(None),  # type: ignore[union-attr]
                        LibraryFile.state == FileState.IN_PLACE,
                        DownloadFileSource.info_hash.is_not(None),  # type: ignore[union-attr]
                        DownloadFileSource.downloader_id.is_not(None),  # type: ignore[union-attr]
                    )
                )
            )
            .scalars()
            .all()
            if dl_id is not None
        ]
    if not downloader_ids:
        return 0
    # 释放 DB 会话后再发下载器 RPC，避免网络 I/O 期间长占连接
    completed_by_dl = await existing_completed_hashes(downloader_ids)
    live_hashes = sorted({h for hashes in completed_by_dl.values() for h in hashes})
    if not live_hashes:
        return 0
    async with db.session() as session:
        released_file_ids: list[int] = []
        for idx in range(0, len(live_hashes), _SWEEP_HASH_CHUNK):
            chunk = live_hashes[idx : idx + _SWEEP_HASH_CHUNK]
            rows = (
                await session.execute(
                    select(DownloadFileSource.library_file_id)
                    .join(LibraryFile, LibraryFile.id == DownloadFileSource.library_file_id)
                    .where(
                        LibraryFile.local_bytes.is_(False),  # type: ignore[attr-defined]
                        LibraryFile.local_released_at.is_not(None),  # type: ignore[union-attr]
                        LibraryFile.state == FileState.IN_PLACE,
                        DownloadFileSource.info_hash.in_(chunk),  # type: ignore[union-attr]
                        DownloadFileSource.downloader_id.is_not(None),  # type: ignore[union-attr]
                    )
                )
            ).scalars()
            released_file_ids.extend(rows)
        if not released_file_ids:
            return 0
        torrents: list[FileTorrent] = []
        seen_keys: set[tuple[int | None, str]] = set()
        for idx in range(0, len(released_file_ids), _SWEEP_HASH_CHUNK):
            batch = await torrents_for_files(
                session, released_file_ids[idx : idx + _SWEEP_HASH_CHUNK]
            )
            for item in batch:
                key = (item.downloader_id, item.info_hash.lower())
                if key not in seen_keys:
                    seen_keys.add(key)
                    torrents.append(item)
        still_local = await _still_local_file_ids(session, torrents)

    removed = 0
    for torrent in torrents:
        if not _eligible_for_release_cleanup(torrent, still_local):
            continue
        assert torrent.downloader_id is not None
        if torrent.info_hash.lower() not in completed_by_dl.get(torrent.downloader_id, ()):
            continue
        notice_key = f"{NOTICE_PREFIX}released-sweep:{torrent.info_hash.lower()}"
        blocker: dict | None = None
        try:
            async with db.session() as session:
                if not await download_task_finished(
                    session, downloader_id=torrent.downloader_id, info_hash=torrent.info_hash
                ):
                    logger.debug("腾空巡检重判：下载任务还没干完，继续保留：%s", _name(torrent))
                    continue
                blocker = await _release_cleanup_blocker(
                    session, downloader_id=torrent.downloader_id, info_hash=torrent.info_hash
                )
                if blocker is None:
                    await delete_download_task(
                        session,
                        downloader_id=torrent.downloader_id,
                        info_hash=torrent.info_hash,
                        delete_files=True,
                        by_user=False,
                    )
        except AppException as exc:
            logger.warning("腾空巡检补删下载任务失败 hash=%s：%s", torrent.info_hash, exc.message)
            await _notify_release_cleanup_failed(
                db,
                dedupe_key=notice_key,
                failures=[f"「{_name(torrent)}」：{exc.message}"],
            )
            continue
        except Exception as exc:  # noqa: BLE001 -- 单项异常不中断其余
            logger.warning("腾空巡检补删下载任务异常 hash=%s", torrent.info_hash, exc_info=True)
            await _notify_release_cleanup_failed(
                db,
                dedupe_key=notice_key,
                failures=[f"「{_name(torrent)}」：{exc}"],
            )
            continue
        if blocker is not None:
            logger.warning(
                "腾空巡检保留下载任务 hash=%s：%s",
                torrent.info_hash,
                source_render(blocker),
            )
            await _notify_release_cleanup_failed(
                db,
                dedupe_key=notice_key,
                failures=[reference("download.removal.kept", name=_name(torrent), reason=blocker)],
            )
            continue
        removed += 1
        logger.info("网盘库腾空本地巡检补删下载任务：%s", _name(torrent))
        try:
            async with db.session() as session:
                await resolve_notices(session, dedupe_key=notice_key)
        except Exception:  # noqa: BLE001 -- 告警消退失败不能把已成功的删种误报成失败
            logger.warning("消退腾空巡检告警失败 key=%s", notice_key, exc_info=True)
    return removed
