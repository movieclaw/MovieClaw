"""持久化 Job 的投递流程。"""

import asyncio
from datetime import datetime, timezone
import logging
import re
import time
import unicodedata
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
from movieclaw_sdk.jobs import JobCancelled, JobContext, JobFailed, JobRetry
from movieclaw_sdk.ops import OpsError

from .cover import select_poster
from .media_library import (
    FileConflictError,
    archive_ads,
    build_nfo,
    flatten_offline_folder,
    folder_paths,
    is_aux_path,
    is_episode_path,
    list_tree,
    merge_directories,
    place_into_season_dir,
    promo_word_in,
    rename_episode_files,
    replace_sidecar,
    season_dir_name,
    videos,
)
from .note import DeliveryNote, Settings, offline_identity
from .pan115 import Pan115Client, Pan115Error

POLL_SECONDS = 15
LANDING_TIMEOUT_SECONDS = 30 * 60
STAGING_DIRECTORY = "_pan-deliver-staging"
STAGING_JOB_PREFIX = "job_"
STAGING_SWEEP_INTERVAL_SECONDS = 600.0
STAGING_INITIAL_DELAY_SECONDS = 60.0
STAGING_MAX_DELETES_PER_SWEEP = 5
STAGING_DELETE_GAP_SECONDS = 1.0
STAGING_BACKOFF_STEPS: tuple[float, ...] = (600.0, 1800.0, 3600.0)
_TERMINAL_STAGING_JOB_STATUSES = frozenset({"succeeded", "cancelled", "failed", "give_up"})
_ACTIVE_STAGING_JOB_STATUSES = frozenset({"queued", "running", "retry_wait", "cancelling", "waiting", "blocked"})
SCAN_RETRY_DELAYS: tuple[int, ...] = (60, 300, 600)
_SXXEYY_RE = re.compile(r"(?<![a-z0-9])s(\d{1,2})[\s._-]*e(\d{1,4})(?![a-z0-9])", re.I)
_TRAILING_YEAR_RE = re.compile(r"\s*[\(\[（【]?\b(?:19|20)\d{2}\b[\)\]）】]?\s*$")
_TITLE_NORM_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)

logger = logging.getLogger(__name__)


async def _wait(job: JobContext, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        await job.raise_if_cancelled()
        await asyncio.sleep(min(remaining, 5))
    await job.raise_if_cancelled()


async def _wait_for_landing(job, pan, cid, info_hash, name, size, deadline):
    while time.time() < deadline:
        await job.raise_if_cancelled()
        task = await pan.find_task(info_hash, name=name, size=size)
        if task and str(task.get("status")) == "-1":
            raise JobFailed("115 离线任务失败", code="OFFLINE_FAILED")
        if task and str(task.get("status")) == "2":
            tree = await list_tree(pan, cid)
            found = videos(entry for entries in tree.values() for entry in entries)
            if found and all(entry.size > 0 for entry in found):
                return tree
        await _wait(job, min(POLL_SECONDS, max(0, deadline - time.time())))
    raise JobFailed("等待 115 任务完成且视频落地超时", code="LANDING_TIMEOUT")


async def _list_libraries(ops) -> list[dict]:
    try:
        return await ops.call("library.list", {"scope": "all"})
    except OpsError:
        raise JobFailed("无法读取宿主媒体库范围，请检查 library.list 授权", code="LIBRARY_SCOPE") from None


async def _staging_root(pan: Pan115Client, ops, parent: str) -> str:
    libraries = await _list_libraries(ops)
    cloud_folders = [
        folder for library in libraries for folder in library.get("cloud_folders") or []
        if "115" in folder["backend"]
    ]
    if any(str(folder["remote_dir_id"]) in ("", "0") for folder in cloud_folders):
        raise JobFailed("宿主已纳管 115 根目录，没有库外暂存区", code="STAGING_IN_LIBRARY")
    existing = await pan.find_entry("0", STAGING_DIRECTORY)
    if existing is not None and not existing.is_dir:
        raise JobFailed("115 暂存路径已被文件占用", code="DIRECTORY_CONFLICT")
    stage = existing.id if existing is not None else await pan.mkdir("0", STAGING_DIRECTORY, exclusive=True)
    if stage in ("0", parent) or any(str(folder["remote_dir_id"]) == stage for folder in cloud_folders):
        raise JobFailed("115 暂存目录与库目录重叠", code="STAGING_IN_LIBRARY")
    return stage


async def _target_libraries(pan: Pan115Client, ops, parent: str, override: int | None) -> list[dict]:
    libraries = await _list_libraries(ops)
    if any(library["id"] == override and library["kind"] == "video" for library in libraries):
        raise JobFailed("指定的媒体库是 video 类型，网盘投递只支持电影和电视剧",
                        code="LIBRARY_KIND_UNSUPPORTED")
    mounts = [
        (str(folder["remote_dir_id"]), folder, library) for library in libraries
        for folder in library.get("cloud_folders") or [] if "115" in folder["backend"]
    ]
    roots = {root for root, _, _ in mounts}
    path_entries = await pan.directory_path_entries(parent) if roots - {parent} else ()
    ancestors = [cid for cid, _ in path_entries]
    depths = {cid: index for index, cid in enumerate([*ancestors, parent])}
    matched = [(depths[root], folder, library) for root, folder, library in mounts if root in depths]
    # 即使同一路径还挂在电影库里，也不允许用覆盖 ID 绕过 video 库边界。
    if any(library["kind"] == "video" for _, _, library in matched):
        raise JobFailed(f"目标 CID {parent} 属于 video 类型库，网盘投递只支持电影和电视剧",
                        code="LIBRARY_KIND_UNSUPPORTED")
    supported = [
        {**library, "mount_depth": depth, "mount_folder": folder, "path_entries": path_entries}
        for depth, folder, library in matched if library["kind"] in ("movie", "tv")
    ]
    if not supported:
        raise JobFailed(f"没有电影或电视剧库包含目标 CID {parent}", code="LIBRARY_TARGET_MISMATCH")
    return supported


def _build_cloud_path(library: dict, parent: str, directory_name: str) -> str | None:
    """根据挂载根的 display_path 与 115 目录链拼出目标剧集目录的网盘展示路径。"""
    folder = library.get("mount_folder") or {}
    display_path = str(folder.get("display_path") or "").strip()
    mount_cid = str(folder.get("remote_dir_id") or "")
    if not display_path or not mount_cid:
        return None
    base = display_path.rstrip("/")
    if mount_cid == parent:
        return f"{base}/{directory_name}"
    path_entries: tuple[tuple[str, str], ...] = library.get("path_entries") or ()
    ids = [cid for cid, _ in path_entries]
    if mount_cid not in ids or not ids or ids[-1] != parent:
        return None
    tail = path_entries[ids.index(mount_cid) + 1:]
    if not tail or any(not name for _, name in tail):
        return None
    sub = "/".join(name for _, name in tail)
    return f"{base}/{sub}/{directory_name}"


def _pick_library(libraries: list[dict], parent: str, media_type: str | None, override: int | None) -> dict:
    candidates = [
        library for library in libraries if (
            library["id"] == override if override is not None
            else media_type is None or library["kind"] == media_type
        )
    ]
    if not candidates:
        reason = f"覆盖库 ID {override} 不属于目标目录" if override is not None else f"目标目录没有 {media_type} 类型库"
        raise JobFailed(f"{reason}（CID {parent}）", code="LIBRARY_TARGET_MISMATCH")
    depth = max(library["mount_depth"] for library in candidates)
    candidates = list({library["id"]: library for library in candidates if library["mount_depth"] == depth}.values())
    if len(candidates) != 1:
        names = "、".join(library["name"] for library in candidates)
        raise JobFailed(f"多个媒体库同样匹配该目录：{names}，请指定覆盖 ID", code="LIBRARY_AMBIGUOUS")
    return candidates[0]


def _detect_media_types(groups, paths) -> set[str]:
    return {
        "tv" if is_episode_path(entry.name, paths[folder]) else "movie"
        for folder, entries in groups.items() for entry in entries
    }


def _check_manual_type(
    requested: str, library: dict, *, season: int | None = None, episode: int | None = None
) -> None:
    kind = library["kind"]
    if kind in ("movie", "tv") and requested not in ("auto", kind):
        raise JobFailed(
            f"投递单指定 {requested}，但媒体库「{library['name']}」的刮削类型为 {kind}",
            code="MEDIA_TYPE_MISMATCH",
        )
    if season is not None and kind == "movie":
        raise JobFailed(
            f"投递单指定季号 season={season}，但媒体库「{library['name']}」的刮削类型为 movie",
            code="MEDIA_TYPE_MISMATCH",
        )
    if episode is not None and kind == "movie":
        raise JobFailed(
            f"投递单指定集号 episode={episode}，但媒体库「{library['name']}」的刮削类型为 movie",
            code="MEDIA_TYPE_MISMATCH",
        )


def _norm_title_key(text: str) -> str:
    raw = unicodedata.normalize("NFKC", str(text or "")).strip()
    raw = _TRAILING_YEAR_RE.sub("", raw)
    return _TITLE_NORM_RE.sub("", raw).casefold()


def _resolve_target_season_episode(note: DeliveryNote) -> tuple[int | None, int | None]:
    """解析目标 (season, episode)：仅使用投递单显式字段或标题/磁力 dn 中的显式 SxxEyy，不猜 season=1。"""
    if note.season is not None and note.episode is not None:
        return note.season, note.episode
    candidates = [note.title]
    if note.link.lower().startswith("magnet:?"):
        for dn in parse_qs(urlsplit(note.link).query).get("dn", []):
            candidates.append(unquote(dn))
    for text in candidates:
        match = _SXXEYY_RE.search(text or "")
        if match:
            season_num = note.season if note.season is not None else int(match.group(1))
            ep_num = note.episode if note.episode is not None else int(match.group(2))
            return season_num, ep_num
    return note.season, note.episode


async def _library_has_episode(
    ops, *, library_id: int, note: DeliveryNote, season: int, episode: int
) -> bool:
    """检查目标媒体库是否已存在目标剧集的同季同集（按 tmdb_id 优先，其次标题匹配）。"""
    try:
        items = await ops.call("library.items.list", {"library_id": library_id})
    except OpsError as exc:
        logger.warning("读取目标媒体库 %s 条目失败，跳过入库前查重：%s", library_id, exc)
        return False
    if not isinstance(items, list):
        return False

    matched: dict | None = None
    if note.tmdb_id is not None:
        matched = next(
            (it for it in items if isinstance(it, dict) and it.get("tmdb_id") == note.tmdb_id),
            None,
        )
    if matched is None:
        wanted_keys = {
            key for key in (_norm_title_key(note.title), _norm_title_key(note.directory_name)) if key
        }
        for it in items:
            if not isinstance(it, dict) or it.get("kind") != "tv":
                continue
            item_key = _norm_title_key(str(it.get("title") or ""))
            if not item_key or item_key not in wanted_keys:
                continue
            if note.year and it.get("year") and int(it["year"]) != int(note.year):
                continue
            matched = it
            break

    if matched is None or not matched.get("media_item_id"):
        return False

    media_item_id = int(matched["media_item_id"])
    try:
        detail = await ops.call(
            "library.items.get",
            {"library_id": library_id, "media_item_id": media_item_id},
        )
    except OpsError as exc:
        logger.warning("读取媒体条目 %s 详情失败，跳过入库前查重：%s", media_item_id, exc)
        return False
    if not isinstance(detail, dict):
        return False

    for row in detail.get("files") or []:
        if not isinstance(row, dict):
            continue
        state = str(row.get("state") or "in_place")
        if state != "in_place" or bool(row.get("missing")):
            continue
        s_num = row.get("season_number")
        e_num = row.get("episode_number")
        if s_num is not None and e_num is not None and int(s_num) == season and int(e_num) == episode:
            return True
    return False


async def _publish(pan: Pan115Client, parent: str, name: str, wrapper: str, cid: str) -> str:
    # 新目录一次 move 原子进库；若目标已有同名目录则执行合并追加。
    existing = await pan.find_entry(parent, name, entry_id=cid)
    if existing is not None:
        if existing.is_dir and existing.id == cid and existing.name == name:
            return cid  # 移动成功但 Job 未来得及记录，或 115 响应丢失。
        if not existing.is_dir:
            raise JobFailed("最终目录已有同名文件", code="DIRECTORY_CONFLICT")
        staged = await pan.find_entry(wrapper, name, entry_id=cid)
        if staged is None:
            return existing.id  # 合并与暂存清理已在上一轮完成。
        try:
            await merge_directories(pan, cid, existing.id)
        except FileConflictError as exc:
            raise JobFailed(str(exc), code="FILE_CONFLICT") from None
        if not await pan.list_dir(cid, require_complete=True):
            await pan.recycle_files([cid])
        return existing.id
    staged = await pan.find_entry(wrapper, name, entry_id=cid)
    if staged is not None and staged.is_dir and staged.id == cid and staged.name == name:
        await pan.move_files([cid], parent)
    existing = await pan.find_entry(parent, name, entry_id=cid)
    if existing is None:
        raise JobRetry("等待 115 确认成品目录进库", delay_seconds=15, code="PUBLISH_PENDING")
    if not existing.is_dir or existing.id != cid or existing.name != name:
        raise JobFailed("115 返回的最终目录与投递单不一致", code="DIRECTORY_CONFLICT")
    return cid


async def _cleanup_staging(pan: Pan115Client, wrapper: str) -> None:
    try:
        if not await pan.list_dir(wrapper, require_complete=True):
            await pan.recycle_files([wrapper])
    except Pan115Error as exc:
        logger.warning("成品目录已进库，暂存容器 %s 清理失败（%s）", wrapper, exc.kind)


async def _cleanup_failed_staging(pan: Pan115Client | None, wrapper: str | None, job_id: str) -> None:
    if pan is None or not wrapper:
        return
    try:
        stage = await pan.find_entry("0", STAGING_DIRECTORY)
        if stage is not None and stage.is_dir and stage.name == STAGING_DIRECTORY and stage.id != "0":
            entry = await pan.find_entry(stage.id, job_id, entry_id=wrapper)
            if entry is not None and entry.is_dir and entry.name == job_id and entry.id == wrapper:
                await pan.recycle_files([wrapper])
                return
        logger.warning("失败投递的暂存容器 %s 无法确认归属，已保留", wrapper)
    except Exception:
        logger.warning("失败投递的暂存容器 %s 清理失败", wrapper)


def _parse_iso_timestamp(value: object) -> float | None:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


class StagingCleaner:
    """定时清扫 115 根目录 _pan-deliver-staging/ 下已终态且为空的 job_* 暂存目录。"""

    def __init__(
        self,
        settings: Settings,
        *,
        job_type: str = "pan-deliver:deliver",
        max_deletes: int = STAGING_MAX_DELETES_PER_SWEEP,
        sweep_interval: float = STAGING_SWEEP_INTERVAL_SECONDS,
        delete_gap: float = STAGING_DELETE_GAP_SECONDS,
        initial_delay: float = STAGING_INITIAL_DELAY_SECONDS,
        sleep_fn=asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._job_type = job_type
        self._max_deletes = max(1, int(max_deletes))
        self._sweep_interval = float(sweep_interval)
        self._delete_gap = float(delete_gap)
        self._sleep = sleep_fn
        self._consecutive_failures = 0
        self._next_run_at = time.time() + float(initial_delay)

    @property
    def next_run_at(self) -> float:
        return self._next_run_at

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    def is_due(self, now: float | None = None) -> bool:
        if not self._settings.cleanup_stale_staging:
            return False
        current = time.time() if now is None else float(now)
        return current >= self._next_run_at

    def _schedule_backoff(self, now: float, reason: str) -> float:
        self._consecutive_failures += 1
        idx = min(self._consecutive_failures - 1, len(STAGING_BACKOFF_STEPS) - 1)
        delay = STAGING_BACKOFF_STEPS[idx]
        self._next_run_at = now + delay
        logger.warning(
            "清扫残留暂存目录遇到 115 限频或异常（连续第 %d 次），中止本轮并于 %.0f 秒后重试：%s",
            self._consecutive_failures,
            delay,
            reason,
        )
        return delay

    async def sweep_once(self, ops, *, now: float | None = None) -> dict:
        current = time.time() if now is None else float(now)
        if not self._settings.cleanup_stale_staging:
            self._next_run_at = current + self._sweep_interval
            return {"deleted": 0, "skipped": 0, "aborted": False, "backoff_seconds": 0.0}
        cookie = self._settings.cookie_115.get_secret_value().strip()
        if not cookie:
            self._next_run_at = current + self._sweep_interval
            return {"deleted": 0, "skipped": 0, "aborted": False, "backoff_seconds": 0.0}

        try:
            active_resp = await ops.call(
                "jobs.list", {"job_type": self._job_type, "active_only": True, "limit": 100}
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("拉取活跃投递任务列表失败，跳过本轮暂存目录清扫：%s", exc)
            self._next_run_at = current + self._sweep_interval
            return {"deleted": 0, "skipped": 0, "aborted": True, "backoff_seconds": 0.0}

        active_items = (
            active_resp.get("items")
            if isinstance(active_resp, dict)
            else (active_resp if isinstance(active_resp, list) else [])
        )
        active_ids = {
            str(row.get("id") or "")
            for row in (active_items or [])
            if isinstance(row, dict) and row.get("id")
        }

        deleted = 0
        skipped = 0
        retention_seconds = max(0, int(self._settings.staging_retention_minutes)) * 60.0
        pan = None
        try:
            pan = Pan115Client(cookie)
            stage = await pan.find_entry("0", STAGING_DIRECTORY)
            if (
                stage is None
                or not stage.is_dir
                or stage.name != STAGING_DIRECTORY
                or stage.id in ("", "0")
            ):
                self._consecutive_failures = 0
                self._next_run_at = current + self._sweep_interval
                return {"deleted": 0, "skipped": 0, "aborted": False, "backoff_seconds": 0.0}

            entries = await pan.list_dir(stage.id)
            for entry in entries:
                if (
                    not entry.is_dir
                    or entry.id in ("", "0", stage.id)
                    or not entry.name.startswith(STAGING_JOB_PREFIX)
                ):
                    skipped += 1
                    logger.debug("跳过非 job_* 暂存条目：%s（id=%s）", entry.name, entry.id)
                    continue

                job_id = entry.name
                if job_id in active_ids:
                    skipped += 1
                    continue

                try:
                    row = await ops.call("jobs.show", {"job_id": job_id})
                except Exception as exc:  # noqa: BLE001
                    skipped += 1
                    logger.info("无法确认暂存目录 %s 对应任务状态，已跳过：%s", job_id, exc)
                    continue

                if not isinstance(row, dict):
                    skipped += 1
                    logger.info("暂存目录 %s 对应任务状态未知，已跳过", job_id)
                    continue
                row_job_type = str(row.get("job_type") or "")
                if row_job_type and row_job_type != self._job_type:
                    skipped += 1
                    logger.info("暂存目录 %s 对应任务类型 %s 不匹配，已跳过", job_id, row_job_type)
                    continue

                st = str(row.get("status") or "").lower()
                if st in _ACTIVE_STAGING_JOB_STATUSES or st not in _TERMINAL_STAGING_JOB_STATUSES:
                    skipped += 1
                    logger.debug("暂存目录 %s 对应任务状态为 %r（非终态），跳过清理", job_id, st)
                    continue

                if retention_seconds > 0:
                    finished_ts = _parse_iso_timestamp(row.get("finished_at") or row.get("updated_at"))
                    if finished_ts is None or (current - finished_ts) < retention_seconds:
                        skipped += 1
                        continue

                try:
                    children = await pan.list_dir(entry.id, require_complete=True)
                except Pan115Error as exc:
                    if exc.kind == "api" and any(
                        token in str(exc) for token in ("列表完整", "无法识别的条目")
                    ):
                        skipped += 1
                        logger.warning("残留暂存目录 %s（%s）无法确认已空，跳过清理：%s", job_id, entry.id, exc)
                        continue
                    raise

                if children:
                    skipped += 1
                    logger.warning("残留暂存目录 %s（%s）非空（%d 项），跳过清理", job_id, entry.id, len(children))
                    continue

                await pan.recycle_files([entry.id])
                deleted += 1
                self._consecutive_failures = 0
                if deleted >= self._max_deletes:
                    break
                if self._delete_gap > 0:
                    await self._sleep(self._delete_gap)
        except Pan115Error as exc:
            delay = self._schedule_backoff(current, str(exc))
            return {"deleted": deleted, "skipped": skipped, "aborted": True, "backoff_seconds": delay}
        finally:
            if pan is not None:
                await pan.aclose()

        self._consecutive_failures = 0
        self._next_run_at = current + self._sweep_interval
        if deleted > 0:
            logger.info("残留暂存目录定时清扫完成：已回收 %d 个空目录（跳过 %d 个）", deleted, skipped)
        return {"deleted": deleted, "skipped": skipped, "aborted": False, "backoff_seconds": 0.0}


async def _scan_full_library(ops, library_id: int) -> None:
    await ops.call("library.scan.start", {"library_id": library_id})


async def deliver(
    job: JobContext,
    data: dict,
    settings: Settings,
    ops,
    *,
    emit_scan_failed=None,
) -> dict:
    note = DeliveryNote.model_validate({key: value for key, value in data["note"].items() if key != "poster_layout"})
    parent = data["target_directory_id"]
    override = note.library_id if note.library_id is not None else data.get("library_id")
    scan = data.get("scan_after_delivery", override is not None)
    checkpoint = (await job.current_progress()).get("details") or {}
    cid = checkpoint.get("cid")
    library_id = checkpoint.get("scan_library_id") if scan else None
    scan_cloud_path = checkpoint.get("scan_cloud_path") if scan else None
    resuming_scan = bool(cid and (not checkpoint.get("staging_wrapper") or checkpoint.get("published")))
    await job.raise_if_cancelled()

    async def progress(phase: str, **details) -> None:
        checkpoint.update(details)
        await job.update_progress(mode="indeterminate", phase=phase, details=dict(checkpoint))

    if cid and not checkpoint.get("staging_wrapper"):
        # 旧版已经开始的原地投递不迁移，避免触碰库中的旧目录。
        if not checkpoint.get("sidecars_ready"):
            raise JobFailed("这是旧版已开始的投递，请检查其原目标目录", code="LEGACY_DELIVERY")
    elif not checkpoint.get("published"):
        pan = None
        wrapper = checkpoint.get("staging_wrapper")
        try:
            pan = Pan115Client(settings.cookie_115.get_secret_value())
            libraries = await _target_libraries(pan, ops, parent, override)
            library = None
            if override is not None:
                library = _pick_library(libraries, parent, None, override)
                _check_manual_type(note.media_type, library, season=note.season, episode=note.episode)
            if not cid:
                if settings.skip_if_in_library:
                    check_season, check_episode = _resolve_target_season_episode(note)
                    if check_season is not None and check_episode is not None:
                        precheck_lib = library
                        if precheck_lib is None:
                            tv_libs = [lib for lib in libraries if lib["kind"] == "tv"]
                            if tv_libs:
                                max_depth = max(lib["mount_depth"] for lib in tv_libs)
                                deepest = list(
                                    {lib["id"]: lib for lib in tv_libs if lib["mount_depth"] == max_depth}.values()
                                )
                                if len(deepest) == 1:
                                    precheck_lib = deepest[0]
                        if precheck_lib is not None and precheck_lib["kind"] == "tv":
                            if await _library_has_episode(
                                ops,
                                library_id=precheck_lib["id"],
                                note=note,
                                season=check_season,
                                episode=check_episode,
                            ):
                                logger.info(
                                    "目标库「%s」(#%s) 已有《%s》S%02dE%02d，跳过离线投递",
                                    precheck_lib["name"],
                                    precheck_lib["id"],
                                    note.title,
                                    check_season,
                                    check_episode,
                                )
                                await progress(
                                    "skipped",
                                    already_in_library=True,
                                    skipped_reason="already_in_library",
                                    target_library_id=precheck_lib["id"],
                                )
                                return {
                                    "directory_id": None,
                                    "scan_triggered": False,
                                    "title": note.title,
                                    "already_in_library": True,
                                    "skipped": True,
                                }
                existing_dest = await pan.find_entry(parent, note.directory_name)
                if existing_dest is not None and not existing_dest.is_dir:
                    raise JobFailed("最终目录已有同名文件", code="DIRECTORY_CONFLICT")
                stage = await _staging_root(pan, ops, parent)
                candidate = await pan.ensure_dir(stage, job.job_id)
                if candidate in ("0", parent, stage):
                    raise JobFailed("115 返回的暂存容器 ID 无效", code="STAGING_IN_LIBRARY")
                wrapper = candidate
                cid = await pan.ensure_dir(wrapper, note.directory_name)
                if cid in ("0", parent, stage, wrapper) or await pan.list_dir(cid, require_complete=True):
                    raise JobFailed("暂存投递目录必须为空", code="DIRECTORY_CONFLICT")
                await progress("submitting", cid=cid, staging_wrapper=wrapper)

            if not checkpoint.get("sidecars_ready"):
                info_hash, name, size = offline_identity(note.link)
                if "deadline" not in checkpoint:
                    submitted = await pan.offline_add(note.link, dir_id=cid)
                    # 115 有时会返回自己的任务哈希，尤其是 ED2K。
                    info_hash = submitted.get("info_hash") or info_hash
                    await progress(
                        "waiting_for_landing", info_hash=info_hash,
                        deadline=time.time() + LANDING_TIMEOUT_SECONDS,
                    )
                if not checkpoint.get("landed"):
                    tree = await _wait_for_landing(
                        job, pan, cid, checkpoint["info_hash"], name, size, checkpoint["deadline"],
                    )
                    await progress("organizing", landed=True)
                else:
                    tree = await list_tree(pan, cid)

                await job.raise_if_cancelled()
                await flatten_offline_folder(
                    pan, cid, tree, workspace_id=wrapper,
                )
                tree = await list_tree(pan, cid)
                await archive_ads(pan, cid, tree)
                # 整形和广告归档后重新列目录，按视频此时实际所在的 CID 写侧车。
                tree = await list_tree(pan, cid)
                if note.season is not None:
                    try:
                        tree = await place_into_season_dir(pan, cid, tree, note.season)
                    except FileConflictError as exc:
                        raise JobFailed(str(exc), code="FILE_CONFLICT") from None
                paths = folder_paths(tree, cid)
                groups = {
                    folder: [entry for entry in videos(entries) if not promo_word_in(entry.name)]
                    for folder, entries in tree.items() if not is_aux_path(paths[folder])
                }
                if not any(groups.values()) or any(
                    entry.size <= 0 for group in groups.values() for entry in group
                ):
                    raise JobFailed("落地目录没有可发布的完整视频", code="NO_MEDIA")

                detected = _detect_media_types(groups, paths)
                if library is None:
                    if len(detected) > 1 and note.media_type == "auto":
                        raise JobFailed("同时发现电影和剧集，请拆成两条投递单", code="MEDIA_TYPE_MIXED")
                    inferred = next(iter(detected)) if len(detected) == 1 else note.media_type
                    library = _pick_library(libraries, parent, inferred, None)
                    _check_manual_type(note.media_type, library, season=note.season, episode=note.episode)
                media_type = library["kind"]
                if media_type in ("movie", "tv") and detected != {media_type}:
                    logger.info(
                        "投递 Job %s 文件结构提示 %s，按媒体库 %s 的刮削类型 %s 写侧车",
                        job.job_id, "、".join(sorted(detected)), library["name"], media_type,
                    )
                library_id = library["id"] if scan else None
                scan_cloud_path = _build_cloud_path(library, parent, note.directory_name) if scan else None

                existing_dest = await pan.find_entry(parent, note.directory_name)
                if existing_dest is not None and not existing_dest.is_dir:
                    raise JobFailed("最终目录已有同名文件", code="DIRECTORY_CONFLICT")
                existing_root_entries = (
                    await pan.list_dir(existing_dest.id, require_complete=True)
                    if existing_dest is not None and existing_dest.is_dir and existing_dest.id != cid
                    else []
                )
                existing_root_names = {entry.name.casefold() for entry in existing_root_entries}

                if (
                    settings.rename_to_episode_format
                    and media_type == "tv"
                    and note.season is not None
                    and note.episode is not None
                ):
                    existing_season_entries = existing_root_entries
                    season_folder_name = season_dir_name(note.season).casefold()
                    existing_season_dir = next(
                        (
                            entry for entry in existing_root_entries
                            if entry.is_dir and entry.name.casefold() == season_folder_name
                        ),
                        None,
                    )
                    if existing_season_dir is not None:
                        existing_season_entries = await pan.list_dir(
                            existing_season_dir.id, require_complete=True
                        )
                    elif existing_dest is not None:
                        existing_season_entries = []
                    tree = await rename_episode_files(
                        pan, cid, tree, note, existing_dir_entries=existing_season_entries
                    )

                need_poster = bool(note.poster_url) and not (
                    media_type == "tv" and "poster.jpg" in existing_root_names
                )
                poster = None
                if need_poster:
                    async with httpx.AsyncClient(trust_env=False) as client:
                        poster = await select_poster(
                            client, [str(note.poster_url)],
                        )
                    if poster is None:
                        raise JobFailed("无法取得符合要求的海报", code="POSTER_UNAVAILABLE")

                await progress(
                    "writing_sidecars", scan_library_id=library_id,
                    scan_cloud_path=scan_cloud_path,
                    target_library_id=library["id"], library_kind=media_type,
                    detected_media_types=sorted(detected),
                )
                if media_type == "tv":
                    # 剧集：只在剧名层（投递目录根）写一份 tvshow.nfo 和主海报；合并追加时不覆盖已有侧车。
                    if "tvshow.nfo" not in existing_root_names:
                        await job.raise_if_cancelled()
                        await replace_sidecar(pan, cid, "tvshow.nfo", build_nfo(note, series=True))
                    if poster is not None and "poster.jpg" not in existing_root_names:
                        await job.raise_if_cancelled()
                        await replace_sidecar(pan, cid, "poster.jpg", poster)
                else:
                    nfo = build_nfo(note)
                    for folder, group in groups.items():
                        if not group:
                            continue
                        names = dict.fromkeys(entry.name.rsplit(".", 1)[0] + ".nfo" for entry in group)
                        for filename in names:
                            await job.raise_if_cancelled()
                            await replace_sidecar(pan, folder, filename, nfo)
                        if poster is not None and "poster.jpg" not in existing_root_names:
                            await job.raise_if_cancelled()
                            await replace_sidecar(pan, folder, "poster.jpg", poster)
                await progress("sidecars_ready", sidecars_ready=True)
            if scan and library_id is None:
                # 旧版已写完侧车的 Job 只可能带显式覆盖 ID。
                picked = _pick_library(libraries, parent, checkpoint.get("library_kind"), override)
                library_id = picked["id"]
                scan_cloud_path = _build_cloud_path(picked, parent, note.directory_name)
                await progress("sidecars_ready", scan_library_id=library_id, scan_cloud_path=scan_cloud_path)
            await job.raise_if_cancelled()
            published_cid = await _publish(pan, parent, note.directory_name, wrapper, cid)
            await progress("published", published=True, published_cid=published_cid)
            await _cleanup_staging(pan, wrapper)
        except Pan115Error as exc:
            if exc.kind in {"network", "rate"}:
                raise JobRetry("115 暂时不可用", delay_seconds=30, code="PAN_TEMPORARY") from None
            await _cleanup_failed_staging(pan, wrapper, job.job_id)
            raise JobFailed("115 投递或写入失败，请检查配置与投递目录", code="PAN_ERROR") from None
        except (JobRetry, JobCancelled):
            raise
        except Exception as exc:
            if isinstance(exc, JobFailed) and exc.code == "LANDING_TIMEOUT":
                # 115 可能仍在写入，空目录也有可能随后落地。
                logger.warning("115 落地超时，保留可能仍在下载的暂存容器 %s", wrapper)
            else:
                await _cleanup_failed_staging(pan, wrapper, job.job_id)
            raise
        finally:
            if pan is not None:
                await pan.aclose()

    if scan and (library_id is None or resuming_scan):
        # 兼容升级前已发布并等待扫描重试的任务，先核对原覆盖库。
        pan = Pan115Client(settings.cookie_115.get_secret_value())
        try:
            picked = _pick_library(
                await _target_libraries(pan, ops, parent, override),
                parent,
                checkpoint.get("library_kind"),
                library_id or override,
            )
            library_id = picked["id"]
            if scan_cloud_path is None:
                scan_cloud_path = _build_cloud_path(picked, parent, note.directory_name)
        finally:
            await pan.aclose()

    if library_id is not None:
        await progress("waiting_to_scan")
        await _wait(job, data["scan_delay_seconds"])
        scan_error: OpsError | None = None
        if scan_cloud_path:
            try:
                await ops.call(
                    "library.scan.start",
                    {"library_id": library_id, "body": {"cloud_paths": [scan_cloud_path]}},
                )
            except OpsError as exc:
                if exc.status == 409:
                    raise JobRetry("媒体库忙，稍后重试扫描", delay_seconds=30, code="LIBRARY_BUSY") from None
                if exc.status == 400 and exc.code == "INVALID_ARGUMENTS":
                    raise JobFailed("触发媒体库扫描失败", code="SCAN_FAILED") from None
                if exc.status == 400:
                    logger.warning(
                        "定向扫库路径 %s 不可用，降级为全库扫描（库 %s）：%s",
                        scan_cloud_path, library_id, exc,
                    )
                    try:
                        await _scan_full_library(ops, library_id)
                    except OpsError as full_exc:
                        scan_error = full_exc
                else:
                    scan_error = exc
        else:
            try:
                await _scan_full_library(ops, library_id)
            except OpsError as exc:
                scan_error = exc

        if scan_error is not None:
            if scan_error.status == 409:
                raise JobRetry("媒体库忙，稍后重试扫描", delay_seconds=30, code="LIBRARY_BUSY") from None
            if scan_error.status == 400 and scan_error.code == "INVALID_ARGUMENTS":
                raise JobFailed("触发媒体库扫描失败", code="SCAN_FAILED") from None
            err_text = scan_error.message or str(scan_error)
            failures = int(checkpoint.get("scan_failures") or 0) + 1
            if failures <= settings.scan_retry_attempts:
                delay = SCAN_RETRY_DELAYS[min(failures - 1, len(SCAN_RETRY_DELAYS) - 1)]
                logger.warning(
                    "媒体库 #%s 扫描失败（第 %d/%d 次，%d 秒后退避重试）：%s",
                    library_id, failures, settings.scan_retry_attempts, delay, err_text,
                )
                await progress(
                    "waiting_to_retry_scan",
                    scan_failures=failures,
                    last_scan_error=err_text,
                )
                raise JobRetry(
                    f"媒体库扫描失败，{delay} 秒后重试：{err_text}",
                    delay_seconds=delay,
                    code="SCAN_RETRY",
                ) from None
            logger.error(
                "投递已落盘但媒体库 #%s 扫描失败（已重试 %d 次，标记 succeeded_with_scan_error），请稍后手动扫库：%s",
                library_id, settings.scan_retry_attempts, err_text,
            )
            await progress(
                "succeeded_with_scan_error",
                status="succeeded_with_scan_error",
                scan_failures=failures,
                scan_error=err_text,
            )
            if emit_scan_failed is not None:
                await emit_scan_failed(
                    job_id=str(getattr(job, "job_id", "")),
                    title=note.title,
                    library_id=library_id,
                    attempts=failures,
                    error=err_text,
                )
            final_cid = checkpoint.get("published_cid") or cid
            return {
                "directory_id": final_cid,
                "scan_triggered": False,
                "status": "succeeded_with_scan_error",
                "scan_error": err_text,
                "title": note.title,
            }
    final_cid = checkpoint.get("published_cid") or cid
    return {"directory_id": final_cid, "scan_triggered": library_id is not None, "title": note.title}
