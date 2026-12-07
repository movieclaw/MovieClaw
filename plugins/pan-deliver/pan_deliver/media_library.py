"""整形已落地的投递目录，并写入与实际视频匹配的侧车。"""

import logging
import re
import unicodedata
from collections.abc import Iterable
from xml.etree.ElementTree import Element, SubElement, tostring

from .note import DeliveryNote
from .pan115 import Pan115Client, Pan115Entry, Pan115Error, _clean_name, file_basename

VIDEO_EXTS = frozenset(
    {
        ".mp4", ".mkv", ".avi", ".wmv", ".mov", ".m4v", ".ts", ".m2ts", ".mts",
        ".rmvb", ".rm", ".flv", ".mpg", ".mpeg", ".webm", ".vob", ".iso", ".3gp",
    }
)

# 仅识别常见的明确推广用语，保留可能出现在普通片名中的词。
PROMO_WORDS = (
    "社区最新情报", "社區最新情報", "最新网址", "最新網址",
    "永久网址", "永久網址", "备用网址", "備用網址", "视频中广告", "視頻中廣告",
)
_PROMO_SEPARATORS = re.compile(r"[^\w]|_", re.UNICODE)
AD_ARCHIVE_DIR = "_pan-deliver-ads"
_XML_CONTROL = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_SHOW_ROOT_SIDECARS = frozenset({"tvshow.nfo", "poster.jpg", "poster.png", "poster.webp"})


class FileConflictError(Exception):
    """合并追加时目标目录已有同名但内容不同的文件或类型冲突。"""


def season_dir_name(season: int) -> str:
    return f"Season {season:02d}"


logger = logging.getLogger(__name__)
_SIDECAR_EXTS = frozenset({".nfo", ".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".smi", ".sup",
                           ".jpg", ".jpeg", ".png", ".webp"})
_SUBTITLE_EXTS = frozenset({".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".smi", ".sup"})
_EPISODE_TITLE_FORBIDDEN = re.compile(r'[\\/:*?"<>|%\x00-\x1f]')
_ART_NAMES = frozenset({"poster", "cover", "folder", "fanart", "backdrop", "thumb", "banner"})
#: 季 / 碟这类目录名本身带结构含义，不能当成发布包装拍平。
_TV_SEASON_DIR = re.compile(
    r"^(?:(?:season|series|s)[\s._-]*\d{1,2}|第\s*(?:\d{1,3}|[一二三四五六七八九十百]+)\s*季)$",
    re.I,
)
_OTHER_STRUCTURAL_DIR = re.compile(
    r"^(?:cd|disc|disk|part)[\s._-]*\d{1,2}$"
    r"|^第\s*(?:\d{1,3}|[一二三四五六七八九十百]+)\s*[集話话部碟]$",
    re.I,
)
#: 花絮、样片、蓝光结构等辅助目录：可以留在树里，但侧车只写到媒体所在的正片目录。
_AUX_DIR_NAMES = frozenset({
    "extras", "extra", "featurettes", "behind the scenes", "deleted scenes", "trailers",
    "sample", "samples", "bdmv", "certificate", "backup", "subs", "subtitles",
    "scans", "artwork", "screens", "screenshots", "花絮", "特典", "字幕", "样片", "预览",
})
#: 单集文件名：S01E03 / S01.E03 / S01-E03-E04 / 1x03 / 第3集。用来区分剧集与电影侧车。
_EPISODE = re.compile(
    r"(?<![a-z0-9])s\d{1,2}(?:[\s._-]*e\d{1,3})+(?![a-z0-9])"
    r"|(?<![a-z0-9])\d{1,2}x\d{2,3}(?![a-z0-9])"
    r"|第\s*\d+\s*[集話话]",
    re.I,
)


def normalize_promo_text(name: str) -> str:
    """匹配推广词用的归一化：NFKC（全角→半角、全角空格）、小写、去掉分隔符与空白。

    ``社 區 最 新 情 報.mp4``、``【社区·最新·情报】.MP4`` 这类写法归一化后
    都会被子串匹配命中表里的词。
    """
    text = unicodedata.normalize("NFKC", str(name or "")).lower()
    return _PROMO_SEPARATORS.sub("", text)


#: 词表本身也归一化一遍（表里有拉丁字母的词，比较时才不会被大小写破坏）
_PROMO_NORMALIZED: tuple[str, ...] = tuple(
    text for text in (normalize_promo_text(word) for word in PROMO_WORDS) if text
)


def promo_word_in(name: str) -> str:
    """文件名命中了推广词表就返回那个词，否则空串（全角 / 半角 / 空格 / 大小写都归一化过）。"""
    text = normalize_promo_text(name)
    if not text:
        return ""
    for word in _PROMO_NORMALIZED:
        if word in text:
            return word
    return ""


def is_video(name: str) -> bool:
    """这个文件名是不是视频（按扩展名判断）。"""
    base = file_basename(name).lower()
    index = base.rfind(".")
    return index > 0 and base[index:] in VIDEO_EXTS


def build_nfo(note: DeliveryNote, *, series: bool = False) -> bytes:
    """电影写 ``<movie>``；整季投递写一份 ``<tvshow>``（Kodi 的 tvshow.nfo）。"""
    root = Element("tvshow" if series else "movie")

    def add(parent: Element, tag: str, value: str | int | None) -> None:
        if value is not None:
            SubElement(parent, tag).text = _XML_CONTROL.sub("", str(value))

    add(root, "title", note.title)
    add(root, "year", note.year)
    if note.tmdb_id is not None:
        add(root, "tmdbid", note.tmdb_id)
        SubElement(root, "uniqueid", type="tmdb", default="true").text = str(note.tmdb_id)
    if note.meta is not None:
        meta = note.meta
        for tag, value in (
            ("plot", meta.plot), ("originaltitle", meta.original_title),
            ("premiered", meta.premiered), ("runtime", meta.runtime),
        ):
            add(root, tag, value)
        for tag, values in (
            ("genre", meta.genres), ("tag", meta.tags), ("studio", meta.studios),
            ("director", meta.directors),
        ):
            for value in dict.fromkeys(values):
                add(root, tag, value)
        for actor in dict.fromkeys(meta.actors):
            add(SubElement(root, "actor"), "name", actor)
    return tostring(root, encoding="utf-8", xml_declaration=True)


async def list_tree(pan: Pan115Client, cid: str) -> dict[str, list[Pan115Entry]]:
    """只遍历本投递单的目录，保留季、碟等有意义的多层布局。"""
    pending = [cid]
    tree: dict[str, list[Pan115Entry]] = {}
    while pending:
        current = pending.pop()
        if current in tree or len(tree) >= 200:
            raise Pan115Error("115 投递目录结构异常或超过 200 个目录")
        entries = await pan.list_dir(current, require_complete=True)
        tree[current] = entries
        pending.extend(entry.id for entry in entries if entry.is_dir)
    return tree


def videos(entries: Iterable[Pan115Entry]) -> list[Pan115Entry]:
    return [entry for entry in entries if not entry.is_dir and is_video(entry.name)]


def is_episode(name: str) -> bool:
    """文件名看起来是不是一集剧集（SxxEyy / 第 x 集）。"""
    return bool(_EPISODE.search(file_basename(name)))


def is_structural_dir(name: str) -> bool:
    """季、碟、花絮这类目录是结构的一部分，不是可以拍平的发布包装。"""
    text = unicodedata.normalize("NFKC", str(name or "")).strip().casefold()
    return is_aux_dir(text) or bool(_TV_SEASON_DIR.fullmatch(text) or _OTHER_STRUCTURAL_DIR.fullmatch(text))


def is_aux_dir(name: str) -> bool:
    text = unicodedata.normalize("NFKC", str(name or "")).strip().casefold()
    return text.startswith(".") or text in _AUX_DIR_NAMES


def folder_paths(tree: dict[str, list[Pan115Entry]], root: str) -> dict[str, tuple[str, ...]]:
    """从投递目录根往下算每个子目录的相对路径，用来识别 Extras/Sample/BDMV。"""
    paths: dict[str, tuple[str, ...]] = {root: ()}
    pending = [root]
    while pending:
        current = pending.pop()
        for entry in tree.get(current, ()):
            if entry.is_dir and entry.id not in paths:
                paths[entry.id] = paths[current] + (entry.name,)
                pending.append(entry.id)
    return paths


def is_aux_path(path: Iterable[str]) -> bool:
    """这条目录路径上是否有花絮 / 样片 / 蓝光结构目录。"""
    return any(is_aux_dir(part) for part in path)


def is_episode_path(name: str, folders: Iterable[str]) -> bool:
    return is_episode(name) or any(
        _TV_SEASON_DIR.fullmatch(unicodedata.normalize("NFKC", folder).strip()) for folder in folders
    )


async def _move_and_confirm(pan: Pan115Client, entries: list[Pan115Entry], target: str) -> None:
    await pan.move_files([entry.id for entry in entries], target)
    current = await pan.list_dir(target, require_complete=True)
    expected = {(entry.id, entry.name) for entry in entries}
    if not expected <= {(entry.id, entry.name) for entry in current if not entry.is_dir}:
        raise Pan115Error("115 尚未确认文件已按原名移动", kind="network")


async def _finish_single_file_lift(
    pan: Pan115Client, cid: str, root: list[Pan115Entry], tree: dict[str, list[Pan115Entry]],
    staged: list[Pan115Entry],
) -> None:
    """临时文件在 Job 容器内，始终位于最终发布目录之外。"""
    staged_videos = videos(staged)
    if len(staged_videos) > 1:
        raise Pan115Error("Job 容器内的暂存视频不唯一", kind="network")
    wrapper = next(
        (entry for entry in root if entry.is_dir and is_video(entry.name) and (
            entry.name.casefold() == staged_videos[0].name.casefold() if staged_videos else
            any(video.name.casefold() == entry.name.casefold() for video in videos(tree[entry.id]))
        )),
        None,
    )
    try:
        if wrapper is not None:
            remaining = await pan.list_dir(wrapper.id, require_complete=True)
            reason = "目录非空"
            if not remaining:
                try:
                    await pan.recycle_files([wrapper.id])
                    reason = "115 尚未确认同名目录已回收"
                except Pan115Error as exc:
                    reason = str(exc)
            current = await pan.list_dir(cid, require_complete=True)
            if any(entry.is_dir and entry.id == wrapper.id for entry in current):
                await _move_and_confirm(pan, staged, wrapper.id)
                logger.warning("115 单文件种子保留同名包装 %s：%s", wrapper.name, reason)
                return
            root = current
        if {entry.name.casefold() for entry in staged} & {entry.name.casefold() for entry in root}:
            raise Pan115Error("115 暂存文件与成品目录重名")
        await _move_and_confirm(pan, staged, cid)
    except Pan115Error as exc:
        # 视频可能已经离开包装，交给重试恢复，避免失败清理回收 Job 容器。
        raise Pan115Error(f"115 单文件种子上提尚未完成：{exc}", kind="network") from exc


async def flatten_offline_folder(
    pan: Pan115Client, cid: str, tree: dict[str, list[Pan115Entry]], *,
    workspace_id: str | None = None,
) -> None:
    """从单层包装上提媒体文件和侧车，保留无关内容和子目录。"""
    root = tree[cid]
    workspace = await pan.list_dir(workspace_id, require_complete=True) if workspace_id else []
    staged = [entry for entry in workspace if not entry.is_dir]
    if staged:
        await _finish_single_file_lift(pan, cid, root, tree, staged)
        return
    folders = [entry for entry in root if entry.is_dir and not is_aux_dir(entry.name)]

    def single_file_wrapper(folder: Pan115Entry) -> bool:
        media = videos(tree.get(folder.id, ()))
        return len(media) == 1 and is_video(folder.name) and (
            folder.name.rsplit(".", 1)[0].casefold() == media[0].name.rsplit(".", 1)[0].casefold()
        )

    if len(folders) != 1:
        return
    folder = folders[0]
    if is_structural_dir(folder.name):
        return  # 季 / 碟 / 花絮目录拍平会丢掉层级，整季包必须原样保留。
    if folder.id in ("", "0", cid) or folder.id not in tree:
        raise Pan115Error("包装目录 ID 异常")
    inner = tree[folder.id]
    ids = {entry.id for entry in inner}
    if (
        len(ids) != len(inner)
        or ids & {"", "0", cid}
        or ids & {entry.id for entry in root}
        or any(not entry.is_dir and entry.id in tree for entry in inner)
        or any(entry.is_dir and entry.name.casefold() == folder.name.casefold() for entry in inner)
    ):
        raise Pan115Error("单层包装内存在同名目录或异常文件 ID")

    media = videos(inner)
    media_names = {entry.name.casefold() for entry in media}
    outer_videos = videos(root)
    if len(media_names) != len(media) or media_names & {entry.name.casefold() for entry in outer_videos}:
        raise Pan115Error("单层包装内存在同名视频")
    if any(entry.is_dir and not is_aux_dir(entry.name) for entry in inner):
        return  # 保留未知的深层目录及季 / 碟结构。
    if len([entry for entry in media if not promo_word_in(entry.name)]) != 1:
        return
    if single_file_wrapper(folder) and folder.name.casefold() in media_names:
        if not workspace_id or any(entry.is_dir for entry in inner):
            logger.warning("115 单文件种子保留同名包装 %s：无法腾空目录", folder.name)
            return
        outer_names = {entry.name.casefold() for entry in root if entry.id != folder.id}
        inner_names = {entry.name.casefold() for entry in inner}
        if len(inner_names) != len(inner) or inner_names & outer_names:
            raise Pan115Error("单文件包装内外存在同名文件")
        if inner_names & {entry.name.casefold() for entry in workspace}:
            logger.warning("115 单文件种子保留同名包装 %s：Job 容器中有同名条目", folder.name)
            return
        try:
            await _move_and_confirm(pan, inner, workspace_id)
        except Pan115Error as exc:
            raise Pan115Error(f"115 单文件种子移入临时目录未确认：{exc}", kind="network") from exc
        await _finish_single_file_lift(pan, cid, root, tree, inner)
        return
    if outer_videos:
        return

    stems = {entry.name.rsplit(".", 1)[0].casefold() for entry in media}
    selected = list(media)
    for entry in inner:
        stem, dot, ext = entry.name.casefold().rpartition(".")
        if entry.is_dir or not dot or f".{ext}" not in _SIDECAR_EXTS:
            continue
        if stem in _ART_NAMES or any(
            stem == name or stem.startswith(name + ".") or stem in {name + "-poster", name + "-thumb"}
            for name in stems
        ):
            selected.append(entry)

    names = {entry.name.casefold() for entry in selected}
    expected = {entry.id: entry.name for entry in selected}
    if len(names) != len(selected) or names & {entry.name.casefold() for entry in root}:
        raise Pan115Error("单层包装内存在同名文件或异常文件 ID")
    await pan.move_files(sorted(expected), cid)
    current = await pan.list_dir(cid, require_complete=True)
    if not expected.items() <= {entry.id: entry.name for entry in current if not entry.is_dir}.items():
        raise Pan115Error("115 尚未确认包装目录内的文件已按原名移动")
    if await pan.list_dir(folder.id, require_complete=True):
        logger.info("115 包装目录 %s 仍有内容，保留目录", folder.id)
        return
    await pan.recycle_files([folder.id])


async def archive_ads(
    pan: Pan115Client, cid: str, tree: dict[str, list[Pan115Entry]]
) -> None:
    ads = [
        entry.id for entries in tree.values() for entry in videos(entries)
        if promo_word_in(entry.name)
    ]
    if not ads:
        return
    archive = await pan.ensure_dir("0", AD_ARCHIVE_DIR)
    target = await pan.ensure_dir(archive, cid)
    await pan.move_files(ads, target)
    archived = await pan.list_dir(target, require_complete=True)
    if not set(ads) <= {entry.id for entry in archived if not entry.is_dir}:
        raise Pan115Error("115 尚未确认推广视频已归档")


async def replace_sidecar(pan: Pan115Client, cid: str, name: str, content: bytes) -> None:
    if _clean_name(name) != name:
        raise Pan115Error("115 无法保留侧车文件名")
    entries = await pan.list_dir(cid, require_complete=True)
    matches = [entry for entry in entries if entry.name.casefold() == name.casefold()]
    if any(entry.is_dir or entry.id == cid for entry in matches):
        raise Pan115Error("侧车文件名被目录占用或文件 ID 异常")
    if matches:
        await pan.recycle_files([entry.id for entry in matches])
    await pan.put_file(name, content, dir_id=cid)
    entries = await pan.list_dir(cid, require_complete=True)
    if [entry.name for entry in entries if entry.name.casefold() == name.casefold()] != [name]:
        raise Pan115Error("115 尚未确认同名侧车已写入")


async def _move_entries_and_confirm(
    pan: Pan115Client, entries: list[Pan115Entry], target: str
) -> None:
    if not entries:
        return
    await pan.move_files([entry.id for entry in entries], target)
    current = await pan.list_dir(target, require_complete=True)
    expected = {(entry.id, entry.name, entry.is_dir) for entry in entries}
    actual = {(entry.id, entry.name, entry.is_dir) for entry in current}
    if not expected <= actual:
        raise Pan115Error("115 尚未确认条目已按原名移动", kind="network")


async def place_into_season_dir(
    pan: Pan115Client, cid: str, tree: dict[str, list[Pan115Entry]], season: int
) -> dict[str, list[Pan115Entry]]:
    """将暂存目录内的媒体条目整理到 ``Season XX`` 子目录，避免套娃。"""
    target_name = season_dir_name(season)
    root = tree[cid]
    existing_season = next(
        (entry for entry in root if entry.is_dir and entry.name.casefold() == target_name.casefold()),
        None,
    )
    if existing_season is not None:
        loose = [
            entry for entry in root
            if entry.id != existing_season.id
            and not (entry.is_dir and is_aux_dir(entry.name))
            and (entry.is_dir or entry.name.casefold() not in _SHOW_ROOT_SIDECARS)
        ]
        if not loose:
            return tree
        season_entries = await pan.list_dir(existing_season.id, require_complete=True)
        existing_names = {entry.name.casefold() for entry in season_entries}
        if existing_names & {entry.name.casefold() for entry in loose}:
            raise FileConflictError(f"{target_name} 内已存在同名条目，无法整理")
        await _move_entries_and_confirm(pan, loose, existing_season.id)
        return await list_tree(pan, cid)

    season_dirs = [
        entry for entry in root
        if entry.is_dir
        and not is_aux_dir(entry.name)
        and bool(_TV_SEASON_DIR.fullmatch(unicodedata.normalize("NFKC", entry.name).strip()))
    ]
    if len(season_dirs) == 1 and not videos(root):
        source = season_dirs[0]
        children = tree.get(source.id, ())
        season_cid = await pan.ensure_dir(cid, target_name)
        await _move_entries_and_confirm(pan, list(children), season_cid)
        if not await pan.list_dir(source.id, require_complete=True):
            await pan.recycle_files([source.id])
        loose = [
            entry for entry in root
            if entry.id not in (source.id, season_cid)
            and not (entry.is_dir and is_aux_dir(entry.name))
            and (entry.is_dir or entry.name.casefold() not in _SHOW_ROOT_SIDECARS)
        ]
        await _move_entries_and_confirm(pan, loose, season_cid)
        return await list_tree(pan, cid)

    to_move = [
        entry for entry in root
        if not (entry.is_dir and is_aux_dir(entry.name))
        and (entry.is_dir or entry.name.casefold() not in _SHOW_ROOT_SIDECARS)
    ]
    if not to_move:
        return tree
    season_cid = await pan.ensure_dir(cid, target_name)
    await _move_entries_and_confirm(pan, to_move, season_cid)
    return await list_tree(pan, cid)


def _is_same_file(src: Pan115Entry, dst: Pan115Entry) -> bool:
    if src.sha1 and dst.sha1:
        return src.sha1.upper() == dst.sha1.upper()
    return src.size > 0 and src.size == dst.size


async def _check_merge_conflicts(
    pan: Pan115Client, src_cid: str, dst_cid: str, *, is_root: bool
) -> None:
    src_entries = await pan.list_dir(src_cid, require_complete=True)
    dst_entries = await pan.list_dir(dst_cid, require_complete=True)
    dst_by_name = {entry.name.casefold(): entry for entry in dst_entries}
    for entry in src_entries:
        existing = dst_by_name.get(entry.name.casefold())
        if existing is None:
            continue
        if entry.is_dir and existing.is_dir:
            await _check_merge_conflicts(pan, entry.id, existing.id, is_root=False)
            continue
        if entry.is_dir != existing.is_dir:
            raise FileConflictError(f"目标目录已有同名但类型冲突的条目：{entry.name}")
        if is_root and entry.name.casefold() in _SHOW_ROOT_SIDECARS:
            continue
        if _is_same_file(entry, existing):
            continue
        raise FileConflictError(f"目标目录已有同名但内容不同的文件：{entry.name}")


async def _execute_merge(
    pan: Pan115Client, src_cid: str, dst_cid: str, *, is_root: bool
) -> None:
    src_entries = await pan.list_dir(src_cid, require_complete=True)
    dst_entries = await pan.list_dir(dst_cid, require_complete=True)
    dst_by_name = {entry.name.casefold(): entry for entry in dst_entries}
    to_move: list[Pan115Entry] = []
    to_recycle: list[Pan115Entry] = []
    sub_merges: list[tuple[Pan115Entry, Pan115Entry]] = []

    for entry in src_entries:
        existing = dst_by_name.get(entry.name.casefold())
        if existing is None:
            to_move.append(entry)
        elif entry.is_dir and existing.is_dir:
            sub_merges.append((entry, existing))
        elif entry.is_dir != existing.is_dir:
            raise FileConflictError(f"目标目录已有同名但类型冲突的条目：{entry.name}")
        elif is_root and entry.name.casefold() in _SHOW_ROOT_SIDECARS:
            to_recycle.append(entry)
        elif _is_same_file(entry, existing):
            logger.info("目标目录已有相同文件 %s，幂等跳过", entry.name)
            to_recycle.append(entry)
        else:
            raise FileConflictError(f"目标目录已有同名但内容不同的文件：{entry.name}")

    await _move_entries_and_confirm(pan, to_move, dst_cid)
    for src_sub, dst_sub in sub_merges:
        await _execute_merge(pan, src_sub.id, dst_sub.id, is_root=False)
        if not await pan.list_dir(src_sub.id, require_complete=True):
            await pan.recycle_files([src_sub.id])
    if to_recycle:
        await pan.recycle_files([entry.id for entry in to_recycle])


async def merge_directories(pan: Pan115Client, src_cid: str, dst_cid: str) -> None:
    """将暂存目录 ``src_cid`` 合并追加到已有目标目录 ``dst_cid``。

    先完整预检冲突再执行移动，避免部分文件落库后因冲突中断。
    """
    await _check_merge_conflicts(pan, src_cid, dst_cid, is_root=True)
    await _execute_merge(pan, src_cid, dst_cid, is_root=True)


def _clean_episode_title(title: str, fallback: str) -> str:
    cleaned = _EPISODE_TITLE_FORBIDDEN.sub(" ", str(title or "")).strip()
    cleaned = " ".join(cleaned.split()).strip(". ")
    return cleaned or fallback


async def rename_episode_files(
    pan: Pan115Client,
    cid: str,
    tree: dict[str, list[Pan115Entry]],
    note: DeliveryNote,
    *,
    existing_dir_entries: list[Pan115Entry] | None = None,
) -> dict[str, list[Pan115Entry]]:
    """单集剧集按 ``{剧名} - S{season:02d}E{episode:02d}{原扩展名}`` 重命名正片及同名字幕。

    多版本自动追加 `` - v2`` / `` - v3`` 后缀防撞名；多视频合集包不做重命名。
    """
    if note.season is None or note.episode is None:
        return tree
    paths = folder_paths(tree, cid)
    main_videos: list[tuple[str, Pan115Entry]] = []
    for folder, entries in tree.items():
        if is_aux_path(paths[folder]):
            continue
        for entry in videos(entries):
            if not promo_word_in(entry.name):
                main_videos.append((folder, entry))
    if len(main_videos) != 1:
        return tree

    folder, video = main_videos[0]
    folder_entries = tree.get(folder, [])
    old_stem, dot, ext = video.name.rpartition(".")
    if not dot or not old_stem:
        return tree
    ext_with_dot = f".{ext}"

    show_title = _clean_episode_title(note.title, note.directory_name)
    base_stem = f"{show_title} - S{note.season:02d}E{note.episode:02d}"
    dest_by_name = {entry.name.casefold(): entry for entry in (existing_dir_entries or ()) if not entry.is_dir}
    sibling_names = {entry.name.casefold() for entry in folder_entries if entry.id != video.id}

    start_ver = note.revision if (note.revision is not None and note.revision > 1) else 1
    chosen_stem = base_stem
    for ver in range(start_ver, start_ver + 100):
        stem = base_stem if ver == 1 else f"{base_stem} - v{ver}"
        candidate = f"{stem}{ext_with_dot}"
        existing = dest_by_name.get(candidate.casefold())
        if existing is not None:
            if _is_same_file(video, existing):
                chosen_stem = stem
                break
            continue
        if candidate.casefold() in sibling_names:
            continue
        chosen_stem = stem
        break

    rename_map: dict[str, str] = {}
    new_video_name = f"{chosen_stem}{ext_with_dot}"
    if new_video_name != video.name:
        rename_map[video.id] = new_video_name

    old_prefix = old_stem.casefold() + "."
    used_names = {entry.name.casefold() for entry in folder_entries if entry.id != video.id}
    used_names.add(new_video_name.casefold())
    for entry in folder_entries:
        if entry.is_dir or entry.id == video.id:
            continue
        lower = entry.name.casefold()
        _, sub_dot, sub_ext = lower.rpartition(".")
        if not sub_dot or f".{sub_ext}" not in _SUBTITLE_EXTS:
            continue
        if not lower.startswith(old_prefix):
            continue
        suffix = entry.name[len(old_stem):]
        new_sub_name = f"{chosen_stem}{suffix}"
        if new_sub_name == entry.name:
            continue
        if new_sub_name.casefold() in used_names:
            continue
        rename_map[entry.id] = new_sub_name
        used_names.add(new_sub_name.casefold())

    if not rename_map:
        return tree
    await pan.rename_files(rename_map)
    return await list_tree(pan, cid)
