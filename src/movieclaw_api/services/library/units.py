"""季集号解析的确定性层——把「单文件猜季集」换成「按批次仲裁 + 台账守卫」。

为什么需要这一层
----------------
``E01`` 这个字符串**根本不含季号**，任何模型都解不出来，只能幻觉。线上病例
（issue #185）：36 集单季包全部命名为 ``Show.E01..E36``，逐文件跑模型解出 25
个互不相同的季号，其中 15 个是「季号 == 集号」的幻觉（E10 → S10E10），整包被
散进 25 个 TMDB 里根本不存在的季目录，其余 21 个报解析失败。同一批文件在
torrent-ner v1/v2/v3 上分别错 0/2/15 个——结果完全随模型版本漂移。

三条设计原则
------------
1. **模型排在证据链最后**。季集号的确定性来源（显式 SxxEyy 标记、裸 E/EP 标记、
   季目录名、TMDB 台账）都比"对短串跑 NER"可靠得多。模型只负责前面全灭时的
   兜底，**永远不能单独决定季号**。
2. **决策粒度是批次，不是单文件**。同一个包里的文件季号必然相同——这个约束
   在单文件视角里根本看不见，于是 36 个文件各猜各的、互相矛盾也无人发觉。
   批次视角下，唯一的确定季号可以借给缺季号的同伴，发散的模型季号可以整体作废。
3. **台账是推断季号的守卫，不是确定性声明的守卫**。推断来的季号必须落在
   ``media_season`` 真实存在的季里才被采信（一次挡住所有幻觉季）；而显式标记与
   季目录名是发布组和用户的明确意图，TMDB 元数据可能滞后（新季刚开播、条目
   建档后没再刷过），不能反过来用台账否决它们——否则会把今天能正常入库的
   SxxEyy 包挡在门外。

   守卫只有这一条，是 NAS 生产数据审计的结果（6093 个真实文件消融）：季存在性
   守卫拦对 8、拦错 0；曾经并列的"集号超出该季 TMDB 宣称集数即否决"拦对 0、
   拦错 8，因为 ``media_season.episode_count`` 在真实数据里普遍滞后（《想见你》
   标 13 实为 14+、《书简阅中国》标 6 实为 12、《寻味顺德》标 3 实为 9），已按
   与 enrich v16 退役字幕否定护栏相同的标准（killed_correct 必须为 0）下线。

本模块是纯函数：不碰数据库、不做 I/O（只读路径字符串），台账由调用方查好传入。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

from movieclaw_api.i18n.stored import reference
from movieclaw_api.services.library.layout import (
    anime_episode,
    explicit_episode,
    explicit_unit,
    has_explicit_multi_unit,
    pack_season,
    season_from_dir,
    trailing_index_episode,
)
from movieclaw_enrich import enrich
from movieclaw_matcher.seasons import (
    EPISODE_AMBIGUOUS,
    SeasonMapping,
    normalize_unit,
)

__all__ = ["DeliveryUnitHint", "FileUnit", "resolve_units"]


@dataclass(frozen=True)
class DeliveryUnitHint:
    """订阅投递为某个文件提供的目标单元线索（纯值对象，不依赖数据库）。"""

    # 所属投递组标识（如 info_hash）；同一组的文件来自同一颗种子
    group_id: str
    # 该投递声明的目标单元集合（已去重排序），例如 ((2, 1),) 或 ((2, 1), (2, 2))
    units: tuple[tuple[int, int], ...]
    # 该种子包含的视频文件总数（由下载器文件清单或整条目快照确定）
    total_videos: int


@dataclass(frozen=True)
class FileUnit:
    """单个文件的季集结论。"""

    # None = 季号求解失败，挂起等人（绝不默认第 1 季错挂）
    season: int | None
    # 0 = 无集号
    episode: int
    # 显式声明的 E00（先导/特辑占位）。与"真正解析不出集号"性质完全不同：
    # 不自动入库，也不是解析缺口；由入库层决定整批跳过还是留待人工处理
    explicit_pilot: bool = False
    # 季号被台账守卫否决时的原因（文案引用），供上层写进台账 message。缺省 None
    # 表示压根没解出季号（而不是解出了但没通过守卫）——两者对用户是不同的故事
    rejected_reason: dict | None = None
    # 经订阅投递目标兜底入库时保留文件名原集号（例如 E41 → S02E01），供活动与日志核对
    delivery_fallback_episode: int | None = None


@dataclass
class _Evidence:
    """单文件的原始证据，仲裁前的中间态。"""

    episode: int
    explicit_pilot: bool
    # 确定性季号：显式 SxxEyy 标记、季目录名或季包目录名声明的，语义无歧义，
    # 不受台账守卫约束
    certain_season: int | None
    # 模型季号：去噪后的候选，须经批次共识 + 台账守卫才可能被采信
    model_season: int | None


def _file_evidence(file: Path) -> _Evidence:
    """逐文件取证：确定性通道尽力而为，够用就不惊动模型。

    集号优先级：显式 SxxEyy → 裸 E/EP → 模型 → 裸尾号兜底（「走向共和01」）。
    季号只认两个确定性来源，模型季号单独存放待仲裁。
    """
    stem = file.stem
    if has_explicit_multi_unit(stem):
        # 一个文件覆盖多个单元，而 FileUnit 只能表达一个；不再退回 NER 取首集。
        return _Evidence(episode=0, explicit_pilot=False, certain_season=None, model_season=None)
    unit = explicit_unit(stem)
    if unit is not None:
        # 显式 SxxEyy 语义确定，季集一次拿全，无需模型
        return _Evidence(
            episode=unit[1],
            explicit_pilot=unit[1] == 0,
            certain_season=unit[0],
            model_season=None,
        )

    bare = explicit_episode(stem)
    # 季目录名；父目录是带片名的季包（"House.M.D.S04.1080p"）时取它声明的季号
    dir_season = season_from_dir(file.parent)
    if dir_season is None:
        dir_season = pack_season(file.parent.name)
    if bare is not None and dir_season is not None:
        # 两轴都由确定性来源拿到，跳过模型（快路径）
        return _Evidence(
            episode=bare,
            explicit_pilot=bare == 0,
            certain_season=dir_season,
            model_season=None,
        )

    attrs = enrich(stem)
    episode = bare if bare is not None else (attrs.episodes[0] if attrs.episodes else 0)
    if not episode:
        # 常规集号与模型全灭才退回番剧发布组命名（" - 05 " / "[01]"）与裸尾号兜底：
        # 常规标记语义强得多，兜底抢跑会把「S01E03.特辑2」这类名字带偏
        episode = anime_episode(stem) or trailing_index_episode(stem) or 0

    model_season = attrs.seasons[0] if attrs.seasons else None
    if model_season is not None and bare is not None and model_season == bare:
        # 幻觉指纹：文件名里只有裸 E 标记，模型却把同一个数字又吐了一份当季号
        # （E10 → seasons=[10] + episodes=[10]）。这是 issue #185 的确切形态，
        # 确定性可识别——直接作废，不让它污染后面的批次共识。
        #
        # 已知代价：区分不了"复读裸 E 数字"与"文件名确实写了第二季、集号恰好
        # 也是 2"的巧合，对后者是误杀。之所以仍然值得：一个季包里这种巧合最多
        # 命中一个文件，其余文件的季号照常存活并形成批次共识，被误杀的那个由
        # 共识补回（见 test_batch_consensus_rescues_fingerprint_false_kill）。
        # 只有"单文件、无季目录、无台账"三者同时成立时才真正丢结论——那正是
        # 库扫描逐文件走的场景，回落特别季与修复前行为一致，不构成回归。
        model_season = None
    if model_season is None:
        # 文件名含明确的「第三季 / S03 / Season 3」而模型缺席或漏抽时由确定性规则补齐；
        # 仍归入 model_season 走批次共识与台账/映射守卫，不压过 SxxEyy 与季目录声明
        model_season = pack_season(stem)

    return _Evidence(
        episode=episode,
        explicit_pilot=bare == 0,
        certain_season=dir_season,
        model_season=model_season,
    )


def _sole(values: Collection[int]) -> int | None:
    """候选恰好只有一个不同取值时返回它，否则 None（有分歧就不猜）。"""
    unique = set(values)
    return next(iter(unique)) if len(unique) == 1 else None


def _format_unit(season: int, episode: int) -> str:
    return f"S{season:02d}E{episode:02d}"


def resolve_units(
    files: Sequence[Path],
    *,
    entry_name: str | None = None,
    known_seasons: Collection[int] | None = None,
    season_mapping: SeasonMapping | None = None,
    season_mapping_for: Callable[[Path], SeasonMapping] | None = None,
    delivery_hint_for: Callable[[Path], DeliveryUnitHint | None] | None = None,
) -> dict[Path, FileUnit]:
    """一批文件（同一个包 / 同一个目录）的季集号。

    :param files: 同批文件的完整路径——季目录判定要用到父目录名。
    :param entry_name: 条目名/包名。缺省表示调用方没有这层上下文（库扫描按目录
        逐文件走，父目录季号已在证据里，不必再为每个文件跑一遍模型）。
    :param known_seasons: TMDB 台账里该条目真实存在的季号。给定时作为推断季号的
        守卫；``None`` 表示调用方拿不到台账，跳过守卫。
    :param season_mapping: 条目的站点季号映射（issue #1155）。**显式声明的季号**
        不在台账里、却命中映射时，把它翻译成 TMDB 季号而不是否决——那是不改原意
        地翻译，翻译后它仍落在真实存在的季里（与"台账不许否决显式声明"不冲突）。
    :param season_mapping_for: 按文件给出投递时冻结的映射；监听目录混有多个单集任务
        时，各文件必须沿用各自任务的快照。未给时统一使用 ``season_mapping``。
    :param delivery_hint_for: 按文件给出订阅投递的目标单元线索（issue #1374）；
        缺省表示无订阅上下文（库扫描、手工拖入），行为完全不变。
    :return: 文件路径 → 结论。
    """
    evidence = {file: _file_evidence(file) for file in files}
    certain = {e.certain_season for e in evidence.values() if e.certain_season is not None}
    # 台账里唯一的正片季（特别季 S00 不参与判定）。既是推断链的兜底，也是
    # 幻觉季被否决后的改判对象
    regular = {s for s in (known_seasons or ()) if s != 0}
    ledger_sole = _sole(regular) if regular else None

    # 批次统一季号
    batch_season: int | None = None
    reason: dict | None = None
    if len(certain) == 1:
        # 批次内唯一的确定季号借给缺季号的同伴——"S02E01 + 裸 E05 混编"这类包
        # 全批归位。确定性可传递，不必再受台账约束
        batch_season = next(iter(certain))
    elif not certain:
        # 推断链，由强到弱。三者都是"关于这个包"的证据，台账垫底不是因为它不
        # 可靠，而是因为它说的是剧集结构、不是这个包装了哪一季——只有前两者
        # 都哑火时，"这剧统共就一季"才成为可用的推断
        batch_season = (
            # 包名声明的季号：一句话管整批，比单集文件名强
            (
                (_sole(enrich(entry_name).seasons) or pack_season(entry_name))
                if entry_name
                else None
            )
            # 模型在各文件上的共识（幻觉指纹已在取证阶段去噪）
            or _sole([e.model_season for e in evidence.values() if e.model_season is not None])
            or ledger_sole
        )

        def _mapped_to_known_season(season_num: int) -> bool:
            if not known_seasons:
                return False
            if season_mapping_for is not None:
                mappings = [season_mapping_for(file) for file in files]
                return bool(mappings) and all(
                    (block := m.by_site_season(season_num)) is not None
                    and block.season in known_seasons
                    for m in mappings
                )
            if season_mapping is None:
                return False
            block = season_mapping.by_site_season(season_num)
            return block is not None and block.season in known_seasons

        if (
            batch_season is not None
            and known_seasons
            and batch_season not in known_seasons
            and not _mapped_to_known_season(batch_season)
        ):
            # 台账否决幻觉季：1 季的剧推断出第 36 季，落盘就会建出 Season 36/。
            # 命中站点季号映射（指向台账真实存在的季）的推断季号不视为幻觉，
            # 保留交给下方 _unit 经 normalize_unit 平移成 TMDB 季集号（issue #1327）。
            # 否决之后不是直接放弃——推断值既然已被证伪，台账里若只有一个正片季，
            # 它就是唯一可能的答案（NAS 实测《人生第二次》：模型误判第 2 季被拦下，
            # 改判台账唯一的第 1 季即为正确结果）。台账有多季才真的没法定案
            reason = reference("library.ingest.seasonRejected", season=batch_season)
            batch_season = ledger_sole
            if batch_season is not None:
                reason = None
    # len(certain) > 1 是真·多季合集包：不设批次季号，各文件用各自的，
    # 没有确定季号的那些宁可挂起，也不硬塞进其中某一季

    def _unit(file: Path, ev: _Evidence) -> tuple[int | None, int, dict | None, str | None]:
        """(季, 集)，含站点季号归一（issue #1155）。

        站点把 TMDB 的一季拆成 S01/S02 发布时，``S02E01`` / ``Season 02/`` 这类
        显式声明在台账里查无此季。命中映射就**不改原意地翻译**成 TMDB 编号继续
        入库（季号与集号一起平移，``S02E01`` → ``(1, 13)``）——这与「台账不许
        否决显式声明」不冲突，翻译后它仍落在真实存在的季里。没命中映射就原样
        保留，行为与改动前一致。映射里不会有 TMDB 真实存在的季号（落库前已
        剔除），E00 也不换算（仍是 ``explicit_pilot``，见 translate_unit）。
        """
        season = ev.certain_season if ev.certain_season is not None else batch_season
        if season is None:
            return season, ev.episode, reason, None
        if ev.explicit_pilot:
            return season, ev.episode, None, None
        mapping = season_mapping_for(file) if season_mapping_for is not None else season_mapping
        translated = normalize_unit(mapping, season, ev.episode)
        if translated.reason:
            key = (
                "library.ingest.episodeAmbiguous"
                if translated.reason == EPISODE_AMBIGUOUS
                else "library.ingest.episodeOutOfRange"
            )
            return None, ev.episode, reference(key, season=season, episode=ev.episode), None
        assert translated.unit is not None
        return *translated.unit, None, translated.mode

    resolved = {file: _unit(file, ev) for file, ev in evidence.items()}
    fallback_episodes: dict[Path, int] = {}

    if delivery_hint_for is not None:
        hints = {file: delivery_hint_for(file) for file in files}

        def _mapping_for(file: Path) -> SeasonMapping | None:
            return season_mapping_for(file) if season_mapping_for is not None else season_mapping

        def _absolute_candidates(file: Path, episode: int) -> list[tuple[int, int]]:
            mapping = _mapping_for(file)
            if mapping is None or not mapping.episode_ranges or episode <= 0:
                return []
            return [
                (item.season, episode)
                for item in mapping.episode_ranges
                if item.start <= episode <= item.end
            ]

        # 1. 单视频文件种子含显式/确定季号声明且与投递目标冲突时拒绝并说明原因，不静默选一个。
        for file, ev in evidence.items():
            hint = hints.get(file)
            if hint is None or not hint.units or hint.total_videos != 1:
                continue
            season, episode, unit_reason, mode = resolved[file]
            if (
                ev.certain_season is None
                or ev.explicit_pilot
                or season is None
                or episode <= 0
                or unit_reason is not None
            ):
                continue
            if (season, episode) not in hint.units:
                target_label = " / ".join(_format_unit(s, e) for s, e in hint.units)
                resolved[file] = (
                    None,
                    episode,
                    reference(
                        "library.ingest.deliveryUnitConflict",
                        file_unit=_format_unit(season, episode),
                        target_unit=target_label,
                    ),
                    mode,
                )

        # 2. 按投递组（info_hash）为无任何季号证据的文件做投递目标兜底：
        #    - 单视频文件种子且记录仅声明 1 个单元 → 使用该目标单元（不让绝对换算覆盖）
        #    - 多视频文件种子 → 仅当每个非占位文件都能按集号唯一对应声明单元时才兜底
        groups: dict[str, list[Path]] = {}
        group_hints: dict[str, DeliveryUnitHint] = {}
        for file in files:
            hint = hints.get(file)
            if hint is None or not hint.units:
                continue
            groups.setdefault(hint.group_id, []).append(file)
            group_hints[hint.group_id] = hint

        for group_id, group_files in groups.items():
            hint = group_hints[group_id]
            eligible = [
                file
                for file in group_files
                if resolved[file][0] is None
                and resolved[file][2] is None
                and evidence[file].certain_season is None
                and evidence[file].model_season is None
                and not evidence[file].explicit_pilot
                and resolved[file][1] > 0
            ]
            if not eligible:
                continue

            if hint.total_videos == 1 and len(group_files) == 1:
                file = eligible[0]
                parsed_ep = resolved[file][1]
                if len(hint.units) != 1:
                    candidates = " / ".join(_format_unit(s, e) for s, e in hint.units)
                    resolved[file] = (
                        None,
                        parsed_ep,
                        reference("library.ingest.deliveryUnitAmbiguous", candidates=candidates),
                        None,
                    )
                    continue
                target = hint.units[0]
                abs_targets = _absolute_candidates(file, parsed_ep)
                if abs_targets and (len(abs_targets) > 1 or abs_targets[0] != target):
                    all_candidates = sorted(set(abs_targets) | {target})
                    candidates = " / ".join(_format_unit(s, e) for s, e in all_candidates)
                    resolved[file] = (
                        None,
                        parsed_ep,
                        reference("library.ingest.deliveryUnitAmbiguous", candidates=candidates),
                        None,
                    )
                    continue
                resolved[file] = (target[0], target[1], None, "delivery_target")
                fallback_episodes[file] = parsed_ep
                continue

            if len(group_files) != hint.total_videos:
                continue
            other_unresolved = [
                file
                for file in group_files
                if file not in eligible
                and not evidence[file].explicit_pilot
                and resolved[file][0] is None
            ]
            if other_unresolved:
                continue
            already_resolved_units = {
                (resolved[file][0], resolved[file][1])
                for file in group_files
                if file not in eligible
                and not evidence[file].explicit_pilot
                and resolved[file][0] is not None
                and resolved[file][1] > 0
            }
            proposed: dict[Path, tuple[int, int]] = {}
            ambiguous: dict[Path, list[tuple[int, int]]] = {}
            for file in eligible:
                parsed_ep = resolved[file][1]
                matches = [
                    unit
                    for unit in hint.units
                    if unit[1] == parsed_ep and unit not in already_resolved_units
                ]
                abs_targets = _absolute_candidates(file, parsed_ep)
                if len(matches) > 1:
                    ambiguous[file] = sorted(set(matches) | set(abs_targets))
                elif len(matches) == 1:
                    target = matches[0]
                    if abs_targets and (len(abs_targets) > 1 or abs_targets[0] != target):
                        ambiguous[file] = sorted(set(abs_targets) | {target})
                    else:
                        proposed[file] = target
            for file, cands in ambiguous.items():
                candidates = " / ".join(_format_unit(s, e) for s, e in cands)
                resolved[file] = (
                    None,
                    resolved[file][1],
                    reference("library.ingest.deliveryUnitAmbiguous", candidates=candidates),
                    None,
                )
            if (
                not ambiguous
                and len(proposed) == len(eligible)
                and len(set(proposed.values())) == len(proposed)
            ):
                for file, target in proposed.items():
                    parsed_ep = resolved[file][1]
                    resolved[file] = (target[0], target[1], None, "delivery_target")
                    fallback_episodes[file] = parsed_ep

    units: dict[Path, FileUnit] = {}
    for file, ev in evidence.items():
        season, episode, unit_reason, _mode = resolved[file]
        units[file] = FileUnit(
            season=season,
            episode=episode,
            explicit_pilot=ev.explicit_pilot,
            rejected_reason=unit_reason,
            delivery_fallback_episode=fallback_episodes.get(file),
        )
    return units
