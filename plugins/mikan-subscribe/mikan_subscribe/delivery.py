"""115 增量投递流水线：防冲突查重、串行写保护、库外暂存整形重命名、按需写侧车与定向扫描。"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element, SubElement, tostring

import httpx
from movieclaw_sdk import net
from movieclaw_sdk.jobs import JobCancelled, JobContext, JobFailed, JobRetry
from movieclaw_sdk.ops import OpsError

from .config import Settings
from .cover import select_poster
from .credentials import CredentialMissingError, CredentialResolver
from .models import DeliveryFailedEvent, EpisodeLandedEvent, Subscription
from .pan115 import Pan115Client, Pan115Entry, Pan115Error, _clean_name, file_basename
from .storage import MikanStore

POLL_SECONDS = 15
LANDING_TIMEOUT_SECONDS = 30 * 60
SCAN_DELAY_SECONDS = 10
SCAN_WAIT_CHECKS = 2
SCAN_WAIT_INTERVAL = 15
RETRY_COOLDOWN_SECONDS = 2 * 60 * 60
MAX_CROSS_ROUND_RETRIES = 2

STAGING_DIRECTORY = "_mikan-subscribe-staging"
AD_ARCHIVE_DIR = "_mikan-subscribe-ads"

VIDEO_EXTS = frozenset(
    {
        ".mp4", ".mkv", ".avi", ".wmv", ".mov", ".m4v", ".ts", ".m2ts", ".mts",
        ".rmvb", ".rm", ".flv", ".mpg", ".mpeg", ".webm", ".vob", ".3gp",
    }
)
SUBTITLE_EXTS = frozenset({".ass", ".ssa", ".srt", ".vtt", ".sub", ".idx", ".sup"})
_AUX_DIR_NAMES = frozenset(
    {
        "extras", "extra", "featurettes", "behind the scenes", "deleted scenes",
        "trailers", "sample", "samples", "bdmv", "certificate", "backup",
        "scans", "artwork", "screens", "screenshots", "花絮", "特典", "样片", "预览",
        "cd", "cds", "font", "fonts", "字体", "sp", "sps", "ncop", "nced", "pv", "cm",
    }
)
_SUB_DIR_NAMES = frozenset({"subs", "subtitles", "subtitle", "字幕", "sub"})
_SEASON_DIR_RE = re.compile(
    r"^(?:(?:season|series|s)[\s._-]*(\d{1,2})|specials|特别篇|特別篇|第\s*(\d{1,2})\s*季)$",
    re.I,
)
_POSTER_STEMS = frozenset({"poster", "folder", "cover"})
PROMO_WORDS = (
    "社区最新情报", "社區最新情報", "最新网址", "最新網址",
    "永久网址", "永久網址", "备用网址", "備用網址", "视频中广告", "視頻中廣告",
)
_PROMO_SEPARATORS = re.compile(r"[^\w]|_", re.UNICODE)
_PROMO_NORMALIZED = tuple(
    _PROMO_SEPARATORS.sub("", unicodedata.normalize("NFKC", w).lower()) for w in PROMO_WORDS
)
_XML_CONTROL = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")

_LANG_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<![a-z])(?:scjp|chsjp|chs&jpn|chs_jpn|zh-hans|sc|chs|gb|简日|简体|简中)(?![a-z])", re.I), ".zh-Hans"),
    (re.compile(r"(?<![a-z])(?:tcjp|chtjp|cht&jpn|cht_jpn|zh-hant|tc|cht|big5|繁日|繁体|繁體|繁中)(?![a-z])", re.I), ".zh-Hant"),
    (re.compile(r"(?<![a-z])(?:jpn|jp|ja|日文|日语)(?![a-z])", re.I), ".ja"),
    (re.compile(r"(?<![a-z])(?:eng|en|英文|英语)(?![a-z])", re.I), ".en"),
)

logger = logging.getLogger(__name__)


@dataclass
class HostShowMatch:
    """宿主媒体库中已存在的同番信息（用于复用目录、跳过已有集与避免抢写 NFO）。"""

    media_item_id: int
    owned_episodes: set[tuple[int, int]] = field(default_factory=set)
    show_rel_parts: tuple[str, ...] = ()
    season_dir_names: dict[int, str] = field(default_factory=dict)


class _LoopSemaphore:
    """保证同一事件循环下 115 写操作严格串行（不依赖宿主是否透传 max_parallel）。"""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sem: asyncio.Semaphore | None = None

    def _current(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._sem is None or self._loop is not loop:
            self._loop = loop
            self._sem = asyncio.Semaphore(1)
        return self._sem

    async def __aenter__(self) -> None:
        await self._current().acquire()

    async def __aexit__(self, *exc_info: object) -> None:
        assert self._sem is not None
        self._sem.release()


_PAN_WRITE_SEM = _LoopSemaphore()


def is_video(name: str) -> bool:
    base = file_basename(name).lower()
    dot = base.rfind(".")
    return dot > 0 and base[dot:] in VIDEO_EXTS


def is_subtitle(name: str) -> bool:
    base = file_basename(name).lower()
    dot = base.rfind(".")
    return dot > 0 and base[dot:] in SUBTITLE_EXTS


def file_ext(name: str) -> str:
    base = file_basename(name)
    dot = base.rfind(".")
    return base[dot:].lower() if dot > 0 else ""


def promo_word_in(name: str) -> str:
    text = _PROMO_SEPARATORS.sub("", unicodedata.normalize("NFKC", str(name or "")).lower())
    if not text:
        return ""
    for word in _PROMO_NORMALIZED:
        if word and word in text:
            return word
    return ""


def is_aux_dir(name: str) -> bool:
    text = unicodedata.normalize("NFKC", str(name or "")).strip().casefold()
    return text.startswith(".") or text in _AUX_DIR_NAMES


def is_sub_dir(name: str) -> bool:
    text = unicodedata.normalize("NFKC", str(name or "")).strip().casefold()
    return text in _SUB_DIR_NAMES


def detect_subtitle_lang(name: str) -> str:
    """从外挂字幕文件名提取标准语言后缀（如 ``.zh-Hans`` / ``.zh-Hant``）。"""
    stem = file_basename(name).rsplit(".", 1)[0]
    for pattern, suffix in _LANG_RULES:
        if pattern.search(stem):
            return suffix
    return ""


def _norm_title_key(title: str) -> str:
    text = unicodedata.normalize("NFKC", str(title or "")).casefold()
    return re.sub(r"[\s\-_.:：/\\()（）\[\]【】'\"!?！？]+", "", text)


def _season_number_of_dir(name: str) -> int | None:
    m = _SEASON_DIR_RE.fullmatch(unicodedata.normalize("NFKC", name or "").strip())
    if not m:
        return None
    if m.group(1):
        return int(m.group(1))
    if m.group(2):
        return int(m.group(2))
    return 0


def _matches_season_ep_filename(name: str, season: int, episode: int) -> bool:
    pat = re.compile(rf"(?<![A-Za-z0-9])S0*{season}E0*{episode}(?![A-Za-z0-9])", re.I)
    return bool(pat.search(file_basename(name)))


def build_tvshow_nfo(sub: Subscription) -> bytes:
    """生成最小身份 ``tvshow.nfo``（仅用于宿主库尚未建档的新番）。"""
    root = Element("tvshow")

    def add(tag: str, value: str | int | None) -> None:
        if value is not None and str(value).strip():
            SubElement(root, tag).text = _XML_CONTROL.sub("", str(value).strip())

    add("title", sub.title)
    add("year", sub.year)
    if sub.tmdb_id is not None:
        add("tmdbid", sub.tmdb_id)
        SubElement(root, "uniqueid", type="tmdb", default="true").text = str(sub.tmdb_id)
    if sub.bgm_id is not None:
        SubElement(root, "uniqueid", type="bangumi").text = str(sub.bgm_id)
    return tostring(root, encoding="utf-8", xml_declaration=True)


async def _wait(job: JobContext, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        await job.raise_if_cancelled()
        await asyncio.sleep(min(remaining, 5))
    await job.raise_if_cancelled()


async def _list_tree(pan: Pan115Client, cid: str) -> dict[str, list[Pan115Entry]]:
    pending = [cid]
    tree: dict[str, list[Pan115Entry]] = {}
    while pending:
        current = pending.pop()
        if current in tree or len(tree) >= 100:
            raise Pan115Error("115 暂存目录结构异常或子目录过多")
        entries = await pan.list_dir(current, require_complete=True)
        tree[current] = entries
        pending.extend(entry.id for entry in entries if entry.is_dir)
    return tree


def _folder_paths(tree: dict[str, list[Pan115Entry]], root: str) -> dict[str, tuple[str, ...]]:
    paths: dict[str, tuple[str, ...]] = {root: ()}
    pending = [root]
    while pending:
        current = pending.pop()
        for entry in tree.get(current, ()):
            if entry.is_dir and entry.id not in paths:
                paths[entry.id] = paths[current] + (entry.name,)
                pending.append(entry.id)
    return paths


def _videos(entries: Iterable[Pan115Entry]) -> list[Pan115Entry]:
    return [entry for entry in entries if not entry.is_dir and is_video(entry.name)]


def _subtitles(entries: Iterable[Pan115Entry]) -> list[Pan115Entry]:
    return [entry for entry in entries if not entry.is_dir and is_subtitle(entry.name)]


async def _wait_for_landing(
    job: JobContext,
    pan: Pan115Client,
    cid: str,
    info_hash: str,
    deadline: float,
) -> dict[str, list[Pan115Entry]]:
    while time.time() < deadline:
        await job.raise_if_cancelled()
        task = await pan.find_task(info_hash)
        if task and str(task.get("status")) == "-1":
            raise JobFailed("115 离线任务失败", code="OFFLINE_FAILED")
        if task and str(task.get("status")) == "2":
            tree = await _list_tree(pan, cid)
            found = _videos(entry for entries in tree.values() for entry in entries)
            if found and all(entry.size > 0 for entry in found):
                return tree
        await _wait(job, min(POLL_SECONDS, max(0.0, deadline - time.time())))
    raise JobFailed("等待 115 离线落地超时（30 分钟）", code="LANDING_TIMEOUT")


async def _list_libraries(ops) -> list[dict]:
    try:
        result = await ops.call("library.list", {"scope": "all"})
    except OpsError:
        raise JobFailed("无法读取宿主媒体库，请检查 library.list 授权", code="LIBRARY_SCOPE") from None
    return list(result or []) if isinstance(result, list) else []


async def _resolve_target_library(
    pan: Pan115Client,
    ops,
    parent: str,
    override: int | None,
) -> tuple[dict, str, str, str]:
    """校验目标目录归属某个剧集库，并计算该目录对应的网盘挂载基路径。

    返回 ``(library_dict, parent_cloud_path, mount_root_cid, mount_display_path)``。
    """
    libraries = await _list_libraries(ops)
    if override is not None:
        explicit = next((lib for lib in libraries if lib.get("id") == override), None)
        if explicit is not None and explicit.get("kind") != "tv":
            raise JobFailed("指定的媒体库不是剧集（tv）类型，无法用于追番落库", code="LIBRARY_KIND_UNSUPPORTED")

    mounts: list[tuple[str, str, dict]] = []
    for lib in libraries:
        for folder in lib.get("cloud_folders") or []:
            if "115" in str(folder.get("backend") or "").lower():
                mounts.append((str(folder.get("remote_dir_id") or ""), str(folder.get("display_path") or ""), lib))

    parts = await pan.directory_path_parts(parent)
    if not parts:
        parts = ((parent, ""),)
    index_by_cid = {part_cid: idx for idx, (part_cid, _) in enumerate(parts)}

    matched: list[tuple[int, str, str, dict]] = []
    for root_cid, display_path, lib in mounts:
        if root_cid in index_by_cid:
            matched.append((index_by_cid[root_cid], root_cid, display_path, lib))

    tv_matches = [
        item for item in matched
        if item[3].get("kind") == "tv" and (override is None or item[3].get("id") == override)
    ]
    if not tv_matches:
        raise JobFailed(
            f"未找到包含 115 目录 {parent} 的剧集（tv）媒体库，请检查媒体库网盘挂载与目标 CID",
            code="LIBRARY_TARGET_MISMATCH",
        )

    max_depth = max(item[0] for item in tv_matches)
    deepest = [item for item in tv_matches if item[0] == max_depth]
    unique_libs = {item[3]["id"]: item for item in deepest}
    if len(unique_libs) != 1:
        names = "、".join(item[3]["name"] for item in unique_libs.values())
        raise JobFailed(f"多个剧集库同时包含该目录（{names}），请在设置中指定目标剧集库 ID", code="LIBRARY_AMBIGUOUS")

    depth, mount_cid, display_path, library = next(iter(unique_libs.values()))
    rel_names = [name for _, name in parts[depth + 1 :] if name]
    base_display = display_path.strip("/")
    parent_cloud_path = "/".join(seg for seg in (base_display, *rel_names) if seg)
    return library, parent_cloud_path, mount_cid, base_display


async def _lookup_host_show(
    ops,
    *,
    library_id: int,
    sub: Subscription,
    mount_display_path: str,
) -> HostShowMatch | None:
    """查询宿主媒体库中是否已存在同一部番剧（按 tmdb_id 优先，其次番名+年份）。

    若宿主已建档：返回已有条目 ID、在位集数集合以及在 115 上的既有目录路径，
    供投递阶段复用已有目录、跳过已有集、且不再抢写 tvshow.nfo / poster.jpg。
    """
    try:
        items = await ops.call("library.items.list", {"library_id": library_id, "limit": 500})
    except OpsError as exc:
        logger.warning("读取宿主媒体库条目失败（将退回 115 目录防重）：%s", exc.message)
        return None
    if not isinstance(items, list):
        return None

    matched_item: dict | None = None
    if sub.tmdb_id is not None:
        matched_item = next(
            (it for it in items if isinstance(it, dict) and it.get("tmdb_id") == sub.tmdb_id),
            None,
        )
    if matched_item is None:
        wanted_key = _norm_title_key(sub.title)
        for it in items:
            if not isinstance(it, dict) or it.get("kind") != "tv":
                continue
            if _norm_title_key(str(it.get("title") or "")) != wanted_key:
                continue
            if sub.year and it.get("year") and int(it["year"]) != int(sub.year):
                continue
            matched_item = it
            break

    if matched_item is None or not matched_item.get("media_item_id"):
        return None

    media_item_id = int(matched_item["media_item_id"])
    result = HostShowMatch(media_item_id=media_item_id)

    try:
        detail = await ops.call(
            "library.items.get",
            {"library_id": library_id, "media_item_id": media_item_id},
        )
    except OpsError as exc:
        logger.warning("读取宿主条目 %d 详情失败：%s", media_item_id, exc.message)
        return result

    if not isinstance(detail, dict):
        return result

    mount_prefix = mount_display_path.strip("/")
    for file_row in detail.get("files") or []:
        if not isinstance(file_row, dict):
            continue
        state = str(file_row.get("state") or "in_place")
        missing = bool(file_row.get("missing"))
        s_num = file_row.get("season_number")
        e_num = file_row.get("episode_number")
        if state == "in_place" and not missing and s_num is not None and e_num is not None:
            result.owned_episodes.add((int(s_num), int(e_num)))

        cloud = file_row.get("cloud")
        remote_path = str(cloud.get("remote_path") or "").strip("/") if isinstance(cloud, dict) else ""
        if remote_path and mount_prefix:
            if remote_path.startswith(mount_prefix + "/"):
                rel = remote_path[len(mount_prefix) + 1 :]
                segs = [p for p in rel.split("/") if p]
                # 去掉文件名，提取目录层
                dir_segs = segs[:-1]
                if dir_segs:
                    sn = _season_number_of_dir(dir_segs[-1])
                    if sn is not None and len(dir_segs) >= 2:
                        show_segs = tuple(dir_segs[:-1])
                        result.season_dir_names.setdefault(sn, dir_segs[-1])
                    else:
                        show_segs = tuple(dir_segs)
                    if show_segs and not result.show_rel_parts:
                        result.show_rel_parts = show_segs

    return result


async def ensure_dir_path(pan: Pan115Client, target: str, *, base_cid: str = "0") -> str:
    """解析目标 115 目录：纯数字直接作为 CID；多级路径（如 ``影视/番剧/日番``）逐级 ``ensure_dir`` 自动创建。"""
    raw = str(target or "").strip()
    if not raw:
        raise JobFailed("未配置番剧 115 目标目录 CID 或路径", code="CONFIG_MISSING")
    if raw.isdecimal():
        return raw
    segments = [seg.strip() for seg in raw.replace("\\", "/").split("/") if seg.strip()]
    if not segments:
        raise JobFailed("115 目标目录路径无效", code="CONFIG_MISSING")
    cur = base_cid
    for seg in segments:
        cur = await pan.ensure_dir(cur, seg)
    return cur


async def _locate_existing_dir(pan: Pan115Client, root_cid: str, rel_parts: tuple[str, ...]) -> str | None:
    """沿相对路径在 115 上定位已有目录 CID；任一段不存在返回 None。"""
    cur = root_cid
    for part in rel_parts:
        entry = await pan.find_entry(cur, part)
        if entry is None or not entry.is_dir:
            return None
        cur = entry.id
    return cur


async def _ensure_staging_root(pan: Pan115Client, ops, parent: str) -> str:
    libraries = await _list_libraries(ops)
    cloud_folders = [
        folder for lib in libraries for folder in lib.get("cloud_folders") or []
        if "115" in str(folder.get("backend") or "").lower()
    ]
    if any(str(folder.get("remote_dir_id") or "") in ("", "0") for folder in cloud_folders):
        raise JobFailed("宿主已纳管 115 根目录，缺少库外暂存空间", code="STAGING_IN_LIBRARY")
    existing = await pan.find_entry("0", STAGING_DIRECTORY)
    if existing is not None and not existing.is_dir:
        raise JobFailed("115 暂存路径已被同名文件占用", code="DIRECTORY_CONFLICT")
    stage = existing.id if existing is not None else await pan.mkdir("0", STAGING_DIRECTORY, exclusive=True)
    if stage in ("0", parent) or any(str(folder.get("remote_dir_id") or "") == stage for folder in cloud_folders):
        raise JobFailed("115 暂存目录与媒体库目录重叠", code="STAGING_IN_LIBRARY")
    return stage


async def _archive_ads(pan: Pan115Client, job_id: str, tree: dict[str, list[Pan115Entry]]) -> None:
    ads = [
        entry.id
        for entries in tree.values()
        for entry in _videos(entries)
        if promo_word_in(entry.name)
    ]
    if not ads:
        return
    archive_root = await pan.ensure_dir("0", AD_ARCHIVE_DIR)
    target = await pan.ensure_dir(archive_root, job_id)
    await pan.move_files(ads, target)


async def _cleanup_staging(pan: Pan115Client | None, wrapper: str | None) -> None:
    if pan is None or not wrapper:
        return
    try:
        await pan.recycle_files([wrapper])
    except Exception:  # noqa: BLE001
        logger.warning("清理暂存容器 %s 失败（不影响已落库文件）", wrapper)


def _select_media_and_subtitles(
    tree: dict[str, list[Pan115Entry]],
    root_cid: str,
) -> tuple[Pan115Entry, list[Pan115Entry]]:
    """从暂存树中选出唯一的单集正片视频与配套外挂字幕。"""
    paths = _folder_paths(tree, root_cid)
    main_videos: list[tuple[str, Pan115Entry]] = []
    for folder_cid, entries in tree.items():
        rel_path = paths.get(folder_cid, ())
        if any(is_aux_dir(part) for part in rel_path):
            continue
        for entry in _videos(entries):
            if not promo_word_in(entry.name) and entry.size > 0:
                main_videos.append((folder_cid, entry))

    if not main_videos:
        raise JobFailed("115 落地目录没有有效视频文件", code="NO_MEDIA")
    if len(main_videos) > 1:
        raise JobFailed(
            f"落地目录包含 {len(main_videos)} 个正片视频，疑似合集种子，已中止以防误命名",
            code="MULTI_VIDEO_BATCH",
        )

    video_folder, video_entry = main_videos[0]
    video_path = paths.get(video_folder, ())

    subs: list[Pan115Entry] = []
    for folder_cid, entries in tree.items():
        rel_path = paths.get(folder_cid, ())
        if any(is_aux_dir(part) for part in rel_path):
            continue
        in_same = folder_cid == video_folder
        in_sub_child = (
            len(rel_path) == len(video_path) + 1
            and rel_path[: len(video_path)] == video_path
            and is_sub_dir(rel_path[-1])
        )
        if in_same or in_sub_child:
            subs.extend(_subtitles(entries))
    return video_entry, subs


def build_rename_plan(
    stem: str,
    video: Pan115Entry,
    subtitles: list[Pan115Entry],
) -> tuple[dict[str, str], str, list[str]]:
    """构造单集视频与外挂字幕的标准改名映射（保持唯一不冲突）。"""
    v_ext = file_ext(video.name)
    video_target = _clean_name(f"{stem}{v_ext}")
    mapping: dict[str, str] = {video.id: video_target}
    used = {video_target.casefold()}
    sub_targets: list[str] = []

    for sub in subtitles:
        s_ext = file_ext(sub.name)
        lang = detect_subtitle_lang(sub.name)
        candidate = _clean_name(f"{stem}{lang}{s_ext}")
        idx = 2
        while candidate.casefold() in used:
            candidate = _clean_name(f"{stem}{lang}.{idx}{s_ext}")
            idx += 1
        used.add(candidate.casefold())
        mapping[sub.id] = candidate
        sub_targets.append(candidate)

    return mapping, video_target, sub_targets


def _make_external_client(settings: Settings, plugin_id: str) -> httpx.AsyncClient:
    proxy = (settings.proxy or "").strip()
    if proxy:
        return httpx.AsyncClient(proxy=proxy, timeout=20.0, follow_redirects=True, trust_env=False)
    return httpx.AsyncClient(
        transport=net.http_transport(plugin_id), timeout=20.0, follow_redirects=True, trust_env=False
    )


async def _ensure_show_sidecars(
    pan: Pan115Client,
    show_cid: str,
    sub: Subscription,
    settings: Settings,
    *,
    host_owns_entry: bool,
    plugin_id: str,
    poster_client_factory: Callable[[], httpx.AsyncClient] | None = None,
) -> None:
    """仅当宿主尚未建档且目录内无现成侧车时补写最小 ``tvshow.nfo`` 与 ``poster.jpg``。

    若宿主库内已存在该番条目，元数据与侧车全权交回宿主，绝不写入或覆写用户已编辑内容。
    """
    if host_owns_entry:
        return

    entries = await pan.list_dir(show_cid)
    existing_names = {entry.name.casefold() for entry in entries if not entry.is_dir}
    existing_stems = {name.rsplit(".", 1)[0] for name in existing_names if "." in name}

    # 已有 tvshow.nfo 或 movie.nfo 时绝不覆盖
    if "tvshow.nfo" not in existing_names and "movie.nfo" not in existing_names:
        await pan.put_file("tvshow.nfo", build_tvshow_nfo(sub), dir_id=show_cid)

    # 已有 poster.* / folder.* / cover.* 时绝不覆盖
    if not (existing_stems & _POSTER_STEMS) and sub.poster_url:
        factory = poster_client_factory or (lambda: _make_external_client(settings, plugin_id))
        try:
            async with factory() as client:
                poster_bytes = await select_poster(client, [sub.poster_url])
            if poster_bytes:
                await pan.put_file("poster.jpg", poster_bytes, dir_id=show_cid)
        except Exception:  # noqa: BLE001 -- 海报失败不阻断单集入库
            logger.warning("下载或上传番剧《%s》海报失败，已跳过海报写入", sub.title, exc_info=True)


async def _is_library_busy(ops, library_id: int) -> bool:
    try:
        libs = await ops.call("library.list", {"scope": "all"})
    except OpsError:
        return False
    if not isinstance(libs, list):
        return False
    lib = next((item for item in libs if isinstance(item, dict) and item.get("id") == library_id), None)
    if lib is None:
        return False
    return bool(lib.get("scanning") or lib.get("organizing"))


async def _trigger_targeted_scan(
    job: JobContext,
    ops,
    *,
    library_id: int,
    show_cloud_path: str,
) -> tuple[bool, str]:
    """仅用 ``cloud_paths`` 触发单番定向扫描；绝不触发全库扫描，宿主在途扫描时不叠加。

    返回 ``(triggered, skipped_reason)``。
    """
    if not show_cloud_path:
        logger.warning("无法推导单番 cloud_paths，跳过扫描（绝不触发全库扫描）")
        return False, "missing_cloud_path"

    await job.update_progress(mode="indeterminate", phase="waiting_to_scan")
    if SCAN_DELAY_SECONDS > 0:
        await _wait(job, SCAN_DELAY_SECONDS)

    # 若宿主正在扫描或整理该库，礼貌等待有限次；仍忙则跳过本轮，不与宿主叠扫
    for check in range(SCAN_WAIT_CHECKS + 1):
        if not await _is_library_busy(ops, library_id):
            break
        if check >= SCAN_WAIT_CHECKS:
            logger.info("宿主媒体库 %d 正在扫描或整理中，本轮跳过重复触发定向扫描", library_id)
            return False, "library_busy"
        await _wait(job, SCAN_WAIT_INTERVAL)

    try:
        await ops.call(
            "library.scan.start",
            {"library_id": library_id, "body": {"cloud_paths": [show_cloud_path]}},
        )
        return True, ""
    except OpsError as exc:
        if exc.status == 409:
            logger.info("宿主媒体库 %d 返回 409 忙，本轮跳过叠扫", library_id)
            return False, "library_busy"
        if exc.status == 400:
            logger.warning("定向 cloud_paths(%s) 未被宿主接受（%s），跳过扫描而不回退全库", show_cloud_path, exc.message)
            return False, "cloud_path_rejected"
        raise JobFailed(f"触发定向扫描失败：{exc.message}", code="SCAN_FAILED") from None


async def deliver_episode(
    job: JobContext,
    data: dict,
    settings: Settings,
    ops,
    mikan_store: MikanStore,
    *,
    plugin_id: str = "mikan-subscribe",
    emit_landed: Callable[[EpisodeLandedEvent], object] | None = None,
    emit_failed: Callable[[DeliveryFailedEvent], object] | None = None,
    pan_factory: Callable[[str], Pan115Client] | None = None,
    poster_client_factory: Callable[[], httpx.AsyncClient] | None = None,
    credential_resolver: CredentialResolver | None = None,
) -> dict:
    """持久化后台任务：防冲突查重 → 115 库外暂存离线 → 整形重命名 → 入库 → 定向扫描。"""
    sub_id = str(data["sub_id"])
    target_ep = int(data["episode"])
    revision = int(data.get("revision") or 1)
    btih = str(data["btih"]).lower()
    magnet = str(data["magnet"])
    raw_title = str(data.get("raw_title") or "")
    replace_existing = bool(data.get("replace_existing"))

    sub = await mikan_store.get_subscription(sub_id)
    if sub is None:
        raise JobFailed(f"订阅 {sub_id} 已被删除，取消投递", code="SUBSCRIPTION_DELETED")

    raw_cat = str(data.get("category") or sub.category or "jp").strip().lower()
    category = "cn" if raw_cat == "cn" else "jp"

    raw_parent = (sub.target_dir_id or settings.resolve_target_dir(category) or "").strip()
    if not raw_parent:
        cat_label = "国漫" if category == "cn" else "日番"
        raise JobFailed(f"未配置{cat_label} 115 目标目录 CID 或路径", code="CONFIG_MISSING")

    resolver = credential_resolver or CredentialResolver(settings, getattr(mikan_store, "_store", None))
    try:
        cred = await resolver.resolve(log_result=True)
    except CredentialMissingError as exc:
        # 宿主没开放网盘凭据接口：原样带上机器可读原因，不要退化成「请手填 Cookie」
        raise JobFailed(str(exc), code=exc.code) from None
    cookie = cred.cookie

    checkpoint = (await job.current_progress()).get("details") or {}

    async def progress(phase: str, **details) -> None:
        checkpoint.update(details)
        await job.update_progress(mode="indeterminate", phase=phase, details=dict(checkpoint))

    async def _record_skipped_existing(reason: str, *, source: str) -> dict:
        now = int(time.time())
        await mikan_store.mark_episode(
            sub,
            target_ep,
            {
                "btih": btih,
                "revision": revision,
                "status": "delivered",
                "source": source,
                "delivered_at": now,
            },
        )
        await mikan_store.update_seen_btih(
            sub_id,
            btih,
            {
                "btih": btih,
                "episode": target_ep,
                "revision": revision,
                "status": "delivered",
                "source": source,
                "updated_at": now,
            },
        )
        await mikan_store.record_history(
            sub_id,
            f"s{sub.season:02d}e{target_ep:02d}:{btih[:8]}",
            {
                "title": sub.title,
                "season": sub.season,
                "episode": target_ep,
                "revision": revision,
                "subgroup": sub.subgroup_name,
                "raw_title": raw_title,
                "btih": btih,
                "status": "skipped",
                "reason": reason,
                "at": now,
            },
        )
        return {
            "sub_id": sub_id,
            "title": sub.title,
            "season": sub.season,
            "episode": target_ep,
            "skipped": True,
            "reason": source,
            "scan_triggered": False,
        }

    async def _record_failure(reason: str, *, code: str, retryable_across_rounds: bool) -> None:
        now = int(time.time())
        seen = await mikan_store.get_seen_btihs(sub_id)
        prev = seen.get(btih) or {}
        attempts = int(prev.get("attempts") or 0) + 1
        exhausted = (not retryable_across_rounds) or (attempts > MAX_CROSS_ROUND_RETRIES)
        status = "failed" if exhausted else "retry_pending"
        entry = {
            "btih": btih,
            "episode": target_ep,
            "revision": revision,
            "status": status,
            "attempts": attempts,
            "next_retry_at": 0 if exhausted else now + RETRY_COOLDOWN_SECONDS,
            "last_error": reason,
            "updated_at": now,
        }
        await mikan_store.update_seen_btih(sub_id, btih, entry)
        await mikan_store.record_history(
            sub_id,
            f"s{sub.season:02d}e{target_ep:02d}:{btih[:8]}",
            {
                "title": sub.title,
                "season": sub.season,
                "episode": target_ep,
                "revision": revision,
                "subgroup": sub.subgroup_name,
                "raw_title": raw_title,
                "btih": btih,
                "status": status,
                "reason": reason,
                "code": code,
                "attempts": attempts,
                "at": now,
            },
        )
        if exhausted and emit_failed is not None:
            evt = DeliveryFailedEvent(
                title=sub.title,
                episode=target_ep,
                subgroup=sub.subgroup_name,
                reason=f"S{sub.season:02d}E{target_ep:02d} {reason}",
            )
            res = emit_failed(evt)
            if asyncio.iscoroutine(res):
                await res

    make_pan = pan_factory or (lambda c: Pan115Client(c))
    library_id = checkpoint.get("library_id")
    show_cloud_path = checkpoint.get("show_cloud_path") or ""
    video_target = checkpoint.get("video_target") or ""

    if not checkpoint.get("published"):
        async with _PAN_WRITE_SEM:
            pan: Pan115Client | None = None
            wrapper = checkpoint.get("staging_wrapper")
            work_cid = checkpoint.get("work_cid")
            try:
                pan = make_pan(cookie)
                parent = await ensure_dir_path(pan, raw_parent)
                override_lib = (
                    sub.library_id if sub.library_id is not None else settings.resolve_library_id(category)
                )
                library, parent_cloud_path, mount_cid, mount_display = await _resolve_target_library(
                    pan, ops, parent, override_lib
                )
                library_id = int(library["id"])

                # 1. 宿主媒体库防冲突检查：复用已有条目目录、跳过已有集、不抢写既有 NFO/海报
                host_match = await _lookup_host_show(
                    ops,
                    library_id=library_id,
                    sub=sub,
                    mount_display_path=mount_display,
                )
                if (
                    host_match is not None
                    and (sub.season, target_ep) in host_match.owned_episodes
                    and not replace_existing
                ):
                    logger.info("宿主媒体库已存在《%s》S%02dE%02d，跳过重复投递", sub.title, sub.season, target_ep)
                    return await _record_skipped_existing(
                        "宿主媒体库已存在该集，已跳过避免重复投递",
                        source="host_library",
                    )

                existing_show_cid: str | None = None
                show_dir_name = sub.show_dir_name()
                season_dir_name = sub.season_dir_name()
                if host_match is not None and host_match.show_rel_parts:
                    located = await _locate_existing_dir(pan, mount_cid, host_match.show_rel_parts)
                    if located is not None:
                        existing_show_cid = located
                        show_cloud_path = "/".join(seg for seg in (mount_display, *host_match.show_rel_parts) if seg)
                        if sub.season in host_match.season_dir_names:
                            season_dir_name = host_match.season_dir_names[sub.season]
                if existing_show_cid is None:
                    show_cloud_path = "/".join(seg for seg in (parent_cloud_path, show_dir_name) if seg)
                    found_dir = await pan.find_entry(parent, show_dir_name)
                    if found_dir is not None and found_dir.is_dir:
                        existing_show_cid = found_dir.id

                # 2. 第二道防线：提交离线前先查 115 目标季目录，已存在同集视频则直接跳过
                stem = sub.episode_stem(target_ep)
                if existing_show_cid is not None and not replace_existing and not work_cid:
                    existing_season = await pan.find_entry(existing_show_cid, season_dir_name)
                    if existing_season is not None and existing_season.is_dir:
                        season_files = await pan.list_dir(existing_season.id)
                        if any(
                            not e.is_dir
                            and is_video(e.name)
                            and (
                                e.name.rsplit(".", 1)[0].casefold() == stem.casefold()
                                or _matches_season_ep_filename(e.name, sub.season, target_ep)
                            )
                            for e in season_files
                        ):
                            logger.info(
                                "115 目录已存在《%s》S%02dE%02d，跳过重复离线投递",
                                sub.title,
                                sub.season,
                                target_ep,
                            )
                            return await _record_skipped_existing(
                                "目标季目录已存在同集视频，跳过重复投递",
                                source="existing_115_file",
                            )

                # 3. 库外暂存区离线投递
                if not work_cid:
                    stage_root = await _ensure_staging_root(pan, ops, parent)
                    wrapper = await pan.ensure_dir(stage_root, job.job_id)
                    work_cid = await pan.ensure_dir(wrapper, "work")
                    await progress(
                        "submitting",
                        staging_wrapper=wrapper,
                        work_cid=work_cid,
                        library_id=library_id,
                        show_cloud_path=show_cloud_path,
                    )

                if "deadline" not in checkpoint:
                    submitted = await pan.offline_add(magnet, dir_id=work_cid)
                    info_hash = str(submitted.get("info_hash") or btih).lower()
                    await progress(
                        "waiting_for_landing",
                        info_hash=info_hash,
                        deadline=time.time() + LANDING_TIMEOUT_SECONDS,
                    )

                if not checkpoint.get("landed"):
                    tree = await _wait_for_landing(
                        job, pan, work_cid, checkpoint["info_hash"], float(checkpoint["deadline"])
                    )
                    await progress("organizing", landed=True)
                else:
                    tree = await _list_tree(pan, work_cid)

                await job.raise_if_cancelled()
                await _archive_ads(pan, job.job_id, tree)
                tree = await _list_tree(pan, work_cid)

                video_entry, sub_entries = _select_media_and_subtitles(tree, work_cid)
                rename_map, video_target, sub_targets = build_rename_plan(stem, video_entry, sub_entries)

                await progress("renaming", video_target=video_target)
                await pan.rename_files(rename_map)

                show_cid = existing_show_cid or await pan.ensure_dir(parent, show_dir_name)
                await _ensure_show_sidecars(
                    pan,
                    show_cid,
                    sub,
                    settings,
                    host_owns_entry=host_match is not None,
                    plugin_id=plugin_id,
                    poster_client_factory=poster_client_factory,
                )

                season_cid = await pan.ensure_dir(show_cid, season_dir_name)
                existing_season_entries = await pan.list_dir(season_cid)
                stem_cf = stem.casefold()
                conflicting = [
                    e
                    for e in existing_season_entries
                    if not e.is_dir
                    and (
                        e.name.rsplit(".", 1)[0].casefold() == stem_cf
                        or e.name.casefold().startswith(stem_cf + ".")
                        or (is_video(e.name) and _matches_season_ep_filename(e.name, sub.season, target_ep))
                    )
                ]
                if conflicting:
                    if replace_existing:
                        await pan.recycle_files([e.id for e in conflicting])
                    elif any(is_video(e.name) for e in conflicting):
                        await _cleanup_staging(pan, wrapper)
                        return await _record_skipped_existing(
                            "目标季目录已存在同集视频，已清理暂存并跳过覆盖",
                            source="existing_115_file",
                        )

                move_ids = [video_entry.id, *[s.id for s in sub_entries]]
                await pan.move_files(move_ids, season_cid)

                after_entries = await pan.list_dir(season_cid)
                if not any(not e.is_dir and e.id == video_entry.id for e in after_entries):
                    raise JobRetry("等待 115 确认单集移入季目录", delay_seconds=15, code="PUBLISH_PENDING")

                await progress("published", published=True, video_target=video_target)
                await _cleanup_staging(pan, wrapper)

                now = int(time.time())
                await mikan_store.mark_episode(
                    sub,
                    target_ep,
                    {
                        "btih": btih,
                        "revision": revision,
                        "file_name": video_target,
                        "subtitles": sub_targets,
                        "status": "delivered",
                        "delivered_at": now,
                    },
                )
                await mikan_store.update_seen_btih(
                    sub_id,
                    btih,
                    {
                        "btih": btih,
                        "episode": target_ep,
                        "revision": revision,
                        "status": "delivered",
                        "attempts": 1,
                        "updated_at": now,
                    },
                )
                await mikan_store.record_history(
                    sub_id,
                    f"s{sub.season:02d}e{target_ep:02d}:{btih[:8]}",
                    {
                        "title": sub.title,
                        "season": sub.season,
                        "episode": target_ep,
                        "revision": revision,
                        "subgroup": sub.subgroup_name,
                        "raw_title": raw_title,
                        "file_name": video_target,
                        "btih": btih,
                        "status": "delivered",
                        "at": now,
                    },
                )
            except Pan115Error as exc:
                if exc.kind in ("network", "rate"):
                    raise JobRetry(f"115 暂时不可用：{exc}", delay_seconds=30, code="PAN_TEMPORARY") from None
                if exc.kind == "auth":
                    await _cleanup_staging(pan, wrapper)
                    await _record_failure(
                        "115 登录态已失效，需要重新登录 115 后再试",
                        code="AUTH_EXPIRED",
                        retryable_across_rounds=False,
                    )
                    raise JobFailed("115 登录态已失效，需要重新登录 115 后再试", code="AUTH_EXPIRED") from None
                await _cleanup_staging(pan, wrapper)
                await _record_failure(str(exc), code="PAN_ERROR", retryable_across_rounds=True)
                raise JobFailed(str(exc), code="PAN_ERROR") from None
            except (JobRetry, JobCancelled):
                raise
            except JobFailed as exc:
                if exc.code == "LANDING_TIMEOUT":
                    logger.warning("115 离线等待超时，保留暂存容器 %s", wrapper)
                    await _record_failure(str(exc), code=exc.code, retryable_across_rounds=True)
                elif exc.code == "OFFLINE_FAILED":
                    await _cleanup_staging(pan, wrapper)
                    await _record_failure(str(exc), code=exc.code, retryable_across_rounds=True)
                else:
                    await _cleanup_staging(pan, wrapper)
                    await _record_failure(str(exc), code=exc.code or "DELIVERY_FAILED", retryable_across_rounds=False)
                raise
            finally:
                if pan is not None:
                    await pan.aclose()

    scan_triggered = False
    scan_skipped_reason = ""
    if library_id is not None:
        scan_triggered, scan_skipped_reason = await _trigger_targeted_scan(
            job, ops, library_id=int(library_id), show_cloud_path=show_cloud_path
        )

    if emit_landed is not None:
        evt = EpisodeLandedEvent(
            title=sub.title,
            season=sub.season,
            episode=target_ep,
            season_pad=f"{sub.season:02d}",
            episode_pad=f"{target_ep:02d}",
            subgroup=sub.subgroup_name or "未知字幕组",
            file_name=video_target,
        )
        res = emit_landed(evt)
        if asyncio.iscoroutine(res):
            await res

    return {
        "sub_id": sub_id,
        "category": category,
        "title": sub.title,
        "season": sub.season,
        "episode": target_ep,
        "revision": revision,
        "file_name": video_target,
        "cloud_path": show_cloud_path,
        "scan_triggered": scan_triggered,
        "scan_skipped_reason": scan_skipped_reason,
    }
