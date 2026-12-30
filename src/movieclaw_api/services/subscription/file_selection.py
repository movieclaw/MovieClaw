"""订阅投递的文件级选择性下载（docs/design/subscription.md 推论二的落地）。

整季包覆盖的单元远多于本次认领的缺口时（"只缺 S01E08，包里却有整季"），
投递以暂停态进入下载器，把包里不需要的文件标记为不下载，再恢复下载——
省流量，也避免重复版本混入库。本模块是链路的**大脑**，两段职责：

1. :func:`selective_units_for`——投递前判定是否值得启用（候选呈包形态、
   且是剧集），返回要保障的单元集合；单集资源返回 None，最常见的追新
   路径完全不进入暂停→恢复流程。
2. :func:`plan_file_selection`——拿到种子内文件清单后做纯规划：解析每个
   文件的季集号，产出保留/跳过的文件索引。**不做任何 IO**，真正写下载器
   在 torrent_submit 编排。

以下“不确定即全量”只适用于旧规则模式。智能模式使用
:func:`plan_strict_file_selection`，不确定时保持暂停，不回落全量。

旧规则规划铁律是**不确定即全量**：任何要保障的单元映射不到文件、或文件解析
不出确定的季集号，宁可直接放弃选择让种子全量下载——跳错文件会让工单
以 GRABBED 永久挂起（文件清单里"看得到"、磁盘上却没有，库存对账既不
退回也不关单），比多下几个 GB 严重得多。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

from movieclaw_api.i18n.stored import reference, source_render
from movieclaw_api.services.library.layout import SUBTITLE_EXTS, VIDEO_EXTS
from movieclaw_api.services.library.units import FileUnit, resolve_units
from movieclaw_matcher.seasons import EPISODE_AMBIGUOUS, SeasonMapping, normalize_unit

logger = logging.getLogger("movieclaw_api.file_selection")

_COMBINED_EPISODE_RE = re.compile(
    r"(?:EP?\d+|(?<![0-9A-Za-z])\d{1,2}x\d{2,3}(?!\d))"
    r"\s*(?:[-~+&]\s*(?:S\d+)?(?:EP?)?\d{1,3}(?![0-9A-Za-z])|E\d+)",
    re.I,
)
_EXPLICIT_EPISODE_TOKEN_RE = re.compile(
    r"S\d+E\d+|(?<![0-9A-Za-z])\d{1,2}x\d{2,3}(?!\d)", re.I
)


def _is_multi_episode_stem(stem: str) -> bool:
    return (
        bool(_COMBINED_EPISODE_RE.search(stem))
        or len(_EXPLICIT_EPISODE_TOKEN_RE.findall(stem)) > 1
    )


def _video_resolved_unit(path: Path, unit: FileUnit | None) -> tuple[int, int] | None:
    if (
        unit is None
        or unit.season is None
        or unit.episode <= 0
        or unit.explicit_pilot
        or unit.rejected_reason is not None
        or _is_multi_episode_stem(path.stem)
    ):
        return None
    return (unit.season, unit.episode)


class UnsatisfiableSelection(ValueError):
    """种子文件清单证明这份发布满足不了 ``units``。

    结论只取决于文件清单，重放同一意图永远得到同样的结果——调用方必须给
    这些单元一个终态（退回重找并记负面记忆），不能当作网络故障无限重试。
    """

    def __init__(
        self,
        ref: dict,
        units: Collection[tuple[int, int]],
        *,
        info_hash: str | None = None,
        confirmed_missing: bool = True,
    ) -> None:
        super().__init__(source_render(ref))
        self.ref = ref
        self.units = frozenset(units)
        self.info_hash = info_hash.lower() if info_hash else None
        self.confirmed_missing = confirmed_missing
        self.task_removed: bool = True


def _unit_labels(units: Collection[tuple[int, int]]) -> str:
    return "、".join(f"S{season:02d}E{episode:02d}" for season, episode in sorted(units))


@dataclass(frozen=True)
class FileSelectionPlan:
    """一次选择性下载的文件取舍结论（索引对应文件清单的下标）。"""

    keep_indices: list[int]
    skip_indices: list[int]
    # 被跳过文件的总字节数，活动文案里换算成"省下多少"
    skip_bytes: int


def selective_units_for(
    match,  # noqa: ANN001 -- movieclaw_matcher.IdentityMatch（避免运行期硬依赖其导入路径）
    targets: Sequence[tuple[int, int]],
    kind: str,
) -> set[tuple[int, int]] | None:
    """按候选的覆盖形态判定要不要启用选择性下载。

    只有三条路都满足才启用：剧集、身份匹配在结果里、且候选明显覆盖了
    多于本次要下载的单元（整季包/全集包/多集包）。返回要保障的单元集合
    （缺口 + 洗版单元），None = 不启用、按原样整包投递。
    """
    if kind != "tv" or match is None or not targets:
        return None
    needed = set(targets)
    pack_like = bool(match.pack_seasons) or match.is_complete_series
    if not pack_like and len(match.episodes) <= len(needed):
        return None
    return needed


def plan_file_selection(
    file_paths: Sequence[str],
    needed_units: set[tuple[int, int]],
    *,
    file_sizes: Sequence[int] | None = None,
    known_seasons: Collection[int] | None = None,
    season_mapping: SeasonMapping | None = None,
) -> FileSelectionPlan | None:
    """规划种子内文件的取舍：跳过确定不需要的，保留其余一切。

    :param file_paths: 种子内相对路径（下载器文件清单顺序，即文件索引）。
    :param needed_units: 要保障的 (季, 集) 集合——这些单元对应的文件必须
        全部保留，且每个单元至少要有一个文件可下载。
    :param file_sizes: 与 file_paths 对齐的字节数，用于估算省下的体积。
    :param known_seasons: 条目真实存在的季号（订阅勾选的季），借给
        resolve_units 做季号推断守卫。
    :param season_mapping: 条目的站点季号映射（issue #1155）。站点 S02 的文件
        要先翻译成 ``(1, 13)`` 才和 ``needed_units`` 对得上；不翻译的话它们
        会被当成"不需要"全部跳过，等于把要下的集全标成不下载。
    :returns: 取舍结论；``None`` = 不做选择（没有任何可跳过的文件，或
        保障单元映射不全，调用方应直接恢复全量下载）。

    可跳过的只有一种文件：**视频文件 且 确定解析出 (季, 集) 且不在保障
    集合里**。非视频文件（nfo/封面等，体积极小）、季号挂起、集号解析
    失败、E00 特辑一律保留——多选的代价是几 MB，选错的代价是工单挂死。
    """
    if not file_paths or not needed_units:
        return None
    paths = [Path(p) for p in file_paths]
    units = resolve_units(paths, known_seasons=known_seasons, season_mapping=season_mapping)

    keep: list[int] = []
    skip: list[int] = []
    skip_bytes = 0
    video_count = 0
    unresolved_videos: list[str] = []
    resolved: set[tuple[int, int]] = set()
    for index, path in enumerate(paths):
        is_video = path.suffix.lower() in VIDEO_EXTS
        resolved_unit = _video_resolved_unit(path, units.get(path)) if is_video else None
        if is_video:
            video_count += 1
            if resolved_unit is None:
                unresolved_videos.append(path.name)
            else:
                resolved.add(resolved_unit)
        skippable = resolved_unit is not None and resolved_unit not in needed_units
        if skippable:
            skip.append(index)
            if file_sizes is not None and index < len(file_sizes):
                skip_bytes += int(file_sizes[index] or 0)
        else:
            keep.append(index)

    # 安全阀：所需单元在清单中缺失时：
    # - 清单存在视频且所有视频均明确解析出季集号：
    #   * 所需单元全部不在清单中 → 确定不可满足（issue #1459），拒绝并移除暂停任务；
    #   * 部分命中 → 照常按选择计划只下载包内存在的集，缺失集交由下载完成核验退回并记负面记忆；
    # - 存在无法解析/多集合并/无视频文件等不确定情形 → 记 warning 并保留全量回退。
    missing = needed_units - resolved
    if missing:
        if video_count > 0 and not unresolved_videos:
            matched = needed_units & resolved
            if not matched:
                raise UnsatisfiableSelection(
                    reference("subscription.smart.missingEpisodes", units=_unit_labels(missing)),
                    missing,
                    confirmed_missing=True,
                )
            logger.warning(
                "选择性下载仅部分命中：清单缺少 %s，将仅下载包内存在的 %s",
                _unit_labels(missing),
                _unit_labels(matched),
            )
        else:
            if unresolved_videos:
                logger.warning(
                    "选择性下载无法定位所需单元 %s，清单存在 %d 个未明确解析的视频文件（如 %s），"
                    "回退全量下载",
                    _unit_labels(missing),
                    len(unresolved_videos),
                    unresolved_videos[0],
                )
            else:
                logger.warning(
                    "选择性下载无法定位所需单元 %s，清单不含可解析的视频文件，回退全量下载",
                    _unit_labels(missing),
                )
            return None
    if not skip:
        return None  # 没有可跳过的文件，选择没有意义
    return FileSelectionPlan(keep_indices=keep, skip_indices=skip, skip_bytes=skip_bytes)


def plan_strict_file_selection(
    file_paths: Sequence[str],
    needed_units: set[tuple[int, int]],
    *,
    known_seasons: Collection[int] | None = None,
    season_mapping: SeasonMapping | None = None,
) -> FileSelectionPlan:
    """智能补缺：只选可确定映射的独立正片文件，未知不回落全量。

    认不出季集、合并多集或集号为 0 的文件一律**不选**（issue #996）——它们
    不会被下载，也不会被当成任何一集；裁决只看每个需要的单元是否恰好落在
    一个可确定的文件上。合辑包里个别怪命名文件不再连累整颗候选。

    外挂字幕（SUBTITLE_EXTS）解析出所需单元的一并选中——跟随正片、体积极
    小；解析不出或对应其他单元的照旧不选，也不参与缺失/重复裁决（字幕替
    代不了正片，同集多份语言字幕都保留）。

    ``season_mapping``：条目站点季号映射（issue #1155），口径同
    :func:`plan_file_selection`——站点 S02 的文件必须先翻译成 ``(1, 13)``，
    否则它们全部不选，整包等于什么都没下。
    """
    from movieclaw_api.services.library.layout import (
        explicit_episode,
        explicit_unit,
        pack_season,
        season_from_dir,
    )

    paths = [Path(p) for p in file_paths]
    seasons = set(known_seasons or ()) - {0}
    sole_season = next(iter(seasons)) if len(seasons) == 1 else None

    def _translate(key: tuple[int, int] | None) -> tuple[int, int] | None:
        if key is None or key[0] is None:
            return key
        translated = normalize_unit(season_mapping, key[0], key[1])
        if translated.reason == EPISODE_AMBIGUOUS:
            raise UnsatisfiableSelection(
                reference("subscription.smart.episodeBaseAmbiguous"),
                needed_units,
                confirmed_missing=False,
            )
        return translated.unit

    selected, found, unclear = [], set(), []
    for index, path in enumerate(paths):
        suffix = path.suffix.lower()
        is_subtitle = suffix not in VIDEO_EXTS and suffix in SUBTITLE_EXTS
        if suffix not in VIDEO_EXTS and not is_subtitle:
            continue  # 压缩包和其他非视频文件不自动下载。
        # 只用显式标记与季目录、单季台账，不用模型猜测文件季集号。
        key = explicit_unit(path.stem)
        if key is None:
            season = season_from_dir(path.parent) or pack_season(path.parent.name) or sole_season
            episode = explicit_episode(path.stem)
            key = (season, episode) if season is not None and episode is not None else None
        multi_episode = _is_multi_episode_stem(path.stem)
        key = _translate(key)
        if multi_episode or key is None or key[1] <= 0:
            if not is_subtitle:
                unclear.append(path.name)  # 季集不明确或不可拆分：不选，也不算作任何一集
            continue
        if key in needed_units:
            if is_subtitle:
                selected.append(index)  # 字幕跟随命中单元：可多份语言，不参与 found/重复裁决
                continue
            if key in found:
                raise UnsatisfiableSelection(
                    reference("subscription.smart.duplicateEpisodeFile", name=path.name),
                    {key},
                    confirmed_missing=False,
                )
            selected.append(index)
            found.add(key)
    if not needed_units:
        # i18n-ignore: programming invariant
        raise ValueError("没有需要选择的集")
    if found != needed_units:
        missing = needed_units - found
        if unclear:
            reason = reference(
                "subscription.smart.missingEpisodesUnclear",
                units=_unit_labels(missing),
                count=len(unclear),
                example=unclear[0],
            )
        else:
            reason = reference("subscription.smart.missingEpisodes", units=_unit_labels(missing))
        raise UnsatisfiableSelection(reason, missing, confirmed_missing=not unclear)
    return FileSelectionPlan(selected, [i for i in range(len(paths)) if i not in selected], 0)
