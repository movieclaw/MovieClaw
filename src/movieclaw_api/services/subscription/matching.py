"""订阅匹配的共享评估管道——被动匹配（F2）与主动搜索（F4）的汇合点。

给定一批 ``site_torrent`` 行，对所有活跃订阅执行：
身份匹配（内核第一级）→ 规则过滤（第二级）→ 选优 → 投递（F5）。
两条路径共用本管道，保证行为与活动记录完全一致（docs/design/subscription-p4.md 第 2 节）。

活动记录粒度（防爆表的关键决策，已确认）：
- 身份不匹配：不记录（海量噪音）；
- 身份命中但规则拒绝：记 MATCH_REJECTED（可解释性的核心），同一
  (订阅, 站点, 种子) 只记一次；
- 通过并投递：由投递层记 GRABBED / DISPATCH_FAILED。
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Row, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

# 注册种子索引检索文本（site_torrent.match_text）的写入维护：订阅链路的写入与
# 发布预测的预筛都依赖它与源字段一致（见 services/torrent_match_text.py）
import movieclaw_api.services.torrent_match_text  # noqa: F401
from movieclaw_api import hooks
from movieclaw_api.i18n.stored import reference, source_render, source_text, stored_fields
from movieclaw_api.services.subscription.identity_recheck import (
    fetch_external_ids,
    needs_external_id_recheck,
)
from movieclaw_api.services.subscription.smart_profiles import read_policy
from movieclaw_api.services.subscription.twins import ambiguous_verdict, ensure_twins
from movieclaw_api.services.subscription.unit_recheck import (
    FILE_LIST_UNAVAILABLE,
    recheck_file_units,
)
from movieclaw_db.models import (
    ActivityType,
    MediaEpisode,
    MediaItem,
    MediaMetadata,
    MediaSeason,
    RuleSet,
    SiteCredential,
    SiteTorrent,
    Subscription,
    SubscriptionActivity,
    SubscriptionStatus,
    WantedItem,
    WantedStatus,
    utcnow,
)
from movieclaw_db.repositories import SubscriptionRepository
from movieclaw_enrich.models import TorrentAttrs
from movieclaw_matcher import (
    IdentityMatch,
    MediaIdentity,
    QualitySnapshot,
    RuleSetSpec,
    RuleVerdict,
    TorrentCandidate,
    absurdly_small_for_runtime,
    candidate_ladder_rank,
    evaluate_rules,
    implausible_for_runtime,
    match_identity,
    site_rank,
)
from movieclaw_matcher.seasons import SNAPSHOT_KEY
from movieclaw_matcher.smart import SmartPolicy, candidate_key
from movieclaw_tracker.datetime_utils import DEFAULT_SITE_TIMEZONE

logger = logging.getLogger("movieclaw_api.subscription_matching")

# ---------------------------------------------------------------------------
# 管线参数（docs/design/subscription-p4.md 第 8 节；标注 ⚠ 的需真实站点试跑校准）
# ---------------------------------------------------------------------------

SEARCH_TICK_SECONDS = 300  # ⚠ F4 tick 间隔
# ⚠ 站点压力主阀门。计量单位是**搜索次数**而不是条目组数：一个条目组要下发
# 几个召回词（英文名/中文名/原名，见 wanted_search.recall_keywords）取决于它
# 的标题，按组计数会让"多一个召回词"把对站点的压力悄悄放大数倍。按次计数后，
# 加召回词只会让每 tick 覆盖的条目组变少——补旧走 15min→7d 的退避曲线，本来
# 就不急，这才是对 PT 站诚实的克制。
# 一个条目组**不中途截断**（合并去重的语义要求一轮完整下发），所以末组可能
# 超出预算，每 tick 每站的硬上限是 SEARCH_REQUESTS_PER_TICK - 1 + 3 = 6 次。
SEARCH_REQUESTS_PER_TICK = 4
SEARCH_BACKOFF = (  # ⚠ 退避曲线：按 search_attempts 取档，超出取末档
    timedelta(minutes=15),
    timedelta(hours=1),
    timedelta(hours=6),
    timedelta(hours=24),
    timedelta(days=7),
)
SEARCH_FAILURE_RETRY = timedelta(minutes=15)  # 搜索本身失败（非无结果）的重试间隔
DISPATCH_RETRY_DELAY = timedelta(minutes=30)  # 投递失败后经调度通道重试
MATCH_BATCH_SIZE = 500  # 被动匹配每批处理的种子行数
REFRESH_PER_TICK = 5  # F3 每 tick 刷新的条目数

# -- 洗版调度参数（docs/design/quality-upgrade.md §6.4）------------------------
# 被动匹配是洗版主通道，主动搜索只是极低频兜底：洗版不急，对 PT 站克制是铁律
UPGRADE_BACKOFF = (timedelta(days=7), timedelta(days=14), timedelta(days=30))
UPGRADE_PRIORITY = -10  # 永远排在补旧(0)与追新(10)后面
UPGRADE_FUSE_LIMIT = 3  # 连续证伪熔断阈值（§6.3）
UPGRADE_FUSE_COOLDOWN = timedelta(days=30)  # 熔断后的长冷却
UPGRADE_FIRST_SEARCH_SPREAD_HOURS = 24  # 首搜在 24h 内错峰，避免瞬时搜索风暴
# 覆盖了缺口单元的候选在"洗版档位"这一排序位上的取值：空元组低于任何非空
# 向量，使缺口单元的竞争者之间仍完全由评分决定顺序（§15.4）。
# 用空元组而不是 (-1, -1)：档位向量的长度随规则组的 upgrade_ladder 变化，
# 定长哨兵会在多维阶梯下与真实向量按位比较出无意义的结果
_NO_UPGRADE_RANK: tuple[int, ...] = ()
UNIT_UNRESOLVED_MEMORY_KEY = "unit_unresolved"
IMPORTED_CONFLICT_SOURCES_KEY = "imported_conflict_sources"
IMPORTED_UNIT_CONFLICT_CODE = "imported_unit_conflict"


def upgrade_backoff_delay(attempts: int) -> timedelta:
    """洗版搜索退避档位（7d → 14d → 30d 封顶）。"""
    return UPGRADE_BACKOFF[min(attempts, len(UPGRADE_BACKOFF) - 1)]


_SITE_CALENDAR_TIMEZONE = ZoneInfo(DEFAULT_SITE_TIMEZONE)


# 追新工单的漏抓宽限期：air_date + 该值 = 首个真实搜索到期时刻。
# 被动匹配通常在到点前满足工单；真到点仍缺的，worker 捞起即漏抓兜底。
FUTURE_GRACE = timedelta(hours=48)

# 明确单集的提前发布容错（issue #1044）：TMDB 记录的播出日常比站点首发晚
# 一两天（平台抢先上线、时区与录入偏差）。标题写明季集号的单集资源，播出日
# 不晚于"发布日 + 该值"即视为可覆盖；整季/全集包展开仍以发布日为硬上限，
# 不拿容错去批量承诺未来集。发布时间预测（release_forecast）采样用同一口径。
EARLY_RELEASE_TOLERANCE = timedelta(days=2)


def publish_calendar_date(value: datetime | None) -> date:
    """把库内 UTC 发布时间换回站点业务日历日期。

    播出日与集数有效期按中国站点的本地日期判断。直接对 naive UTC 调 ``date``
    会把本地凌晨发布误算到前一天，导致本该覆盖的单集资源被过滤。
    """
    utc_value = value or utcnow()
    aware = utc_value.replace(tzinfo=UTC) if utc_value.tzinfo is None else utc_value.astimezone(UTC)
    return aware.astimezone(_SITE_CALENDAR_TIMEZONE).date()


def backoff_delay(attempts: int) -> timedelta:
    """按已尝试次数取退避档位（attempts 从 0 起：首次未果 → 15 分钟后再试）。"""
    return SEARCH_BACKOFF[min(attempts, len(SEARCH_BACKOFF) - 1)]


# ---------------------------------------------------------------------------
# 匹配上下文：一次加载，整批复用
# ---------------------------------------------------------------------------


@dataclass
class MediaContext:
    """单个媒体条目的匹配上下文：身份 + 该条目的未满足工单与规则。

    洗版（quality-upgrade.md §5/§6）：``upgrade_wanted`` 是"已入库但可证明
    低于洗版目标、且当前无在途洗版投递"的单元；``upgrade_snapshots`` 是
    这些单元的当前版本质量快照（比较基线）；``upgrade_excluded`` 是该订阅
    既往证伪候选的 (site_id, torrent_id) 排除清单。
    """

    item: MediaItem
    identity: MediaIdentity
    subscription: Subscription
    spec: RuleSetSpec
    open_wanted: dict[tuple[int, int], WantedItem]
    # 内容核验的负面记忆：{(季, 集): {(站点, 种子ID), ...}}——这些发布下完后
    # 被证明不含该集，选种阶段直接跳过，否则会无限重抓（见
    # SubscriptionDownloadAttempt.content_missing）
    content_missing: dict[tuple[int, int], set[tuple[str, str]]] = field(default_factory=dict)
    # 文件季集号在某份映射下无法解释的来源；只在条目仍使用同一映射快照时排除。
    unit_unresolved: dict[tuple[int, int], set[tuple[str, str]]] = field(default_factory=dict)
    upgrade_wanted: dict[tuple[int, int], WantedItem] = field(default_factory=dict)
    upgrade_snapshots: dict[tuple[int, int], QualitySnapshot] = field(default_factory=dict)
    upgrade_excluded: frozenset[tuple[str, str]] = frozenset()
    upgrade_current_sources: dict[tuple[int, int], set[tuple[str, str]]] = field(
        default_factory=dict
    )
    # 已入库但**不可洗**的单元（到顶/快照不可比/熔断冷却/洗版在途）：
    # 整季包铁律的另一半——包覆盖到任何一个这样的单元就整体放弃洗版维度，
    # 否则"为洗一部分重下整季"会把已到顶的集也重新下一遍
    upgrade_blocked: dict[tuple[int, int], WantedItem] = field(default_factory=dict)
    # 条目完整的 TMDB 季列表（media_season）。identity.season_numbers 只是本轮
    # 缺口/洗版涉及的季，判"站点的季号是不是 TMDB 根本没有的"要看这一份
    tmdb_seasons: frozenset[int] = frozenset()
    # 本订阅已作为其他单元入库的来源：{(站点, 种子ID): (info_hash, frozenset[(季, 集)])}
    # 防止 TMDB 重复列集时同一种子跨单元重复投递（issue #1394）
    imported_sources: dict[tuple[str, str], tuple[str, frozenset[tuple[int, int]]]] = field(
        default_factory=dict
    )


@dataclass
class MatchSummary:
    """一批评估的结果统计（活动与日志用）。"""

    torrents_seen: int = 0
    identity_hits: int = 0
    rejected: int = 0
    dispatched_units: int = 0
    dispatched_torrents: list[str] = field(default_factory=list)


async def _load_specs(session: AsyncSession) -> dict[int, RuleSetSpec | None]:
    """一次载入全部规则组并解析 spec。

    None = spec 解析失败的坏规则组（如版本回退后 JSON 里有当前版本不认识的
    枚举值）：跳过引用它的订阅并大声报错，绝不让一条脏配置拖垮整轮匹配，
    也不静默降级为"全不限"（那会乱抓资源）。
    """
    specs: dict[int, RuleSetSpec | None] = {}
    for rule_set in (await session.execute(select(RuleSet))).scalars():
        if rule_set.id is None:
            continue
        try:
            specs[rule_set.id] = RuleSetSpec.model_validate(rule_set.spec or {})
        except ValueError:
            specs[rule_set.id] = None
            logger.exception(
                "规则组「%s」(id=%s) 的过滤参数无法解析，引用它的订阅本轮"
                "跳过匹配。常见原因：应用回退到旧版本后规则组包含新版本"
                "字段值，请在规则组页面重新保存修正",
                rule_set.name,
                rule_set.id,
            )
    return specs


async def load_season_titles(session: AsyncSession, media_item_id: int) -> tuple[str, ...]:
    """条目的季名清单（media_season.name，空串剔除）。

    参与身份匹配的"别名+季名"组合等式（见 movieclaw_matcher/identity.py）：
    国综把季副标题并进片名，只靠主标题别名会漏配。所有构造 MediaIdentity
    的路径（缺口匹配/人工选种/换源救援/发布预测）都应带上它，判定口径才一致。
    """
    return tuple(
        name
        for name in (
            await session.execute(
                select(MediaSeason.name).where(MediaSeason.media_item_id == media_item_id)
            )
        )
        .scalars()
        .all()
        if name
    )


def season_blocks_of(item: MediaItem) -> tuple[tuple[int, int, int, int], ...]:
    """条目的站点季号映射（``media_item.season_mapping``）→ 内核形状。

    所有构造 ``MediaIdentity`` 的路径都应带上它，判定口径才一致（同
    ``load_season_titles`` 的理由）：缺口匹配、人工选种、换源救援、发布预测
    四条路各自算一遍的话，会出现"自动匹配认得 S02、手动投递却拒收"的分裂。
    NULL/[] 都读成空元组——匹配语义上"没算过"与"无需映射"等价。
    """
    from movieclaw_matcher.seasons import mapping_from_json

    return mapping_from_json(item.season_mapping).as_identity_blocks()


def episode_ranges_of(item: MediaItem) -> tuple[tuple[int, int, int], ...]:
    """条目的跨季连续绝对集号区间；普通剧返回空元组。"""
    from movieclaw_matcher.seasons import mapping_from_json

    return mapping_from_json(item.season_mapping).as_identity_episode_ranges()


async def media_identity(
    session: AsyncSession, item: MediaItem, *, season_numbers: tuple[int, ...]
) -> MediaIdentity:
    """条目的内核身份切片（缺口匹配与集数证据探测共用同一口径）。"""
    assert item.id is not None
    season_titles = await load_season_titles(session, item.id)
    # 片长：体积÷片长 的反证要用（§6）。冷门片 TMDB 常缺，缺了反证自动跳过
    runtime_minutes = (
        await session.execute(
            select(MediaMetadata.runtime_minutes).where(MediaMetadata.media_item_id == item.id)
        )
    ).scalar_one_or_none()
    # 已播集：与包种子声明的「全 N 集」对照，识破同名的另一部剧
    aired_episodes = tuple(
        (
            await session.execute(
                select(MediaEpisode.season_number, MediaEpisode.air_date).where(
                    MediaEpisode.media_item_id == item.id,
                    MediaEpisode.season_number != 0,
                    MediaEpisode.air_date.is_not(None),  # type: ignore[union-attr]
                )
            )
        )
        .tuples()
        .all()
    )
    return MediaIdentity(
        kind=item.kind,
        year=item.year,
        aliases=tuple(item.aliases),
        imdb_id=item.imdb_id,
        douban_id=item.douban_id,
        season_numbers=season_numbers,
        season_titles=season_titles,
        runtime_minutes=runtime_minutes,
        aired_episodes=aired_episodes,
        season_blocks=season_blocks_of(item),
        episode_ranges=episode_ranges_of(item),
    )


async def _ensure_context(
    session: AsyncSession,
    contexts: dict[int, MediaContext],
    media_item_id: int,
    subscription: Subscription,
    spec: RuleSetSpec,
) -> MediaContext | None:
    """按需创建条目上下文（缺口与洗版两条加载路径共用）。"""
    ctx = contexts.get(media_item_id)
    if ctx is not None:
        return ctx
    item = await session.get(MediaItem, media_item_id)
    if item is None:  # 外键保证下理论不可达
        return None
    ctx = MediaContext(
        item=item,
        # 季号先占位，收集完工单后统一回填
        identity=await media_identity(session, item, season_numbers=()),
        subscription=subscription,
        spec=spec,
        open_wanted={},
        tmdb_seasons=frozenset(
            (
                await session.execute(
                    select(MediaSeason.season_number).where(
                        MediaSeason.media_item_id == media_item_id
                    )
                )
            )
            .scalars()
            .all()
        ),
    )
    contexts[media_item_id] = ctx
    return ctx


def upgrade_ready(wanted: WantedItem, spec: RuleSetSpec, *, now: datetime) -> bool:
    """该单元当下是否可参与洗版（quality-upgrade.md §2.4/§6.3 的调度口径）。

    - 快照必须能证明"低于洗版目标"（证明不了的安静，不打扰站点）；
    - 证伪熔断中的单元（连续证伪达阈值且长冷却**未到期**）不参与。
      冷却到期即恢复（计数由 postpone_upgrade_wanted 在恢复后清零重新观察）；
      next_search_at 为 None 不算熔断中——排期缺失不能变成永久停摆。
    """
    from movieclaw_matcher import provably_below_cutoff, subtitle_satisfied

    if not wanted.quality:  # NULL 未回填 / {} 无法识别哨兵
        return False
    snapshot = QualitySnapshot.model_validate(wanted.quality)
    if (
        isinstance(spec, SmartPolicy)
        and (wanted.selection_state or {}).get("target_reached")
        and subtitle_satisfied(snapshot, spec)
    ):
        return False
    if not provably_below_cutoff(snapshot, spec):
        return False
    fused = (  # 熔断冷却中
        wanted.upgrade_verify_failures >= UPGRADE_FUSE_LIMIT
        and wanted.next_search_at is not None
        and wanted.next_search_at > now
    )
    return not fused


async def load_match_context(
    session: AsyncSession, *, subscription_ids: set[int] | None = None
) -> dict[int, MediaContext]:
    """加载匹配上下文：缺口单元 + 洗版单元，{media_item_id: MediaContext}。

    活跃订阅通常只有几十个，整体载入进程内、逐种子比对是可承受的；
    返回空 dict 表示当下既没有缺口也没有洗版目标，调用方应快速返回。
    """
    from movieclaw_matcher import QualitySnapshot

    specs = await _load_specs(session)

    contexts: dict[int, MediaContext] = {}
    result = await session.execute(
        select(WantedItem, Subscription)
        .join(Subscription, WantedItem.subscription_id == Subscription.id)  # type: ignore[arg-type]
        .where(
            WantedItem.status == WantedStatus.WANTED,
            WantedItem.in_scope.is_(True),  # type: ignore[attr-defined]
            Subscription.status == SubscriptionStatus.ACTIVE,
            Subscription.id.in_(subscription_ids) if subscription_ids is not None else True,
        )
    )
    for wanted, subscription in result.all():
        spec = (
            read_policy(subscription)
            if subscription.selection_mode == "smart"
            else specs.get(subscription.rule_set_id, RuleSetSpec())
        )
        if spec is None:
            continue  # 坏规则组，_load_specs 已报错
        ctx = await _ensure_context(session, contexts, wanted.media_item_id, subscription, spec)
        if ctx is None:
            continue
        ctx.open_wanted[(wanted.season_number, wanted.episode_number)] = wanted

    # -- 洗版单元（quality-upgrade.md §5）------------------------------------
    upgrade_rule_ids = {
        rid for rid, spec in specs.items() if spec is not None and spec.upgrade_source is not None
    }
    if (
        upgrade_rule_ids
        or (
            await session.execute(
                select(Subscription.id).where(Subscription.selection_mode == "smart").limit(1)
            )
        ).first()
    ):
        now = utcnow()
        # 拿全部 imported 单元（含 quality NULL 的）：可洗的进 upgrade_wanted，
        # 其余进 upgrade_blocked——铁律需要知道"包会不会碰到不该重下的集"
        result = await session.execute(
            select(WantedItem, Subscription)
            .join(Subscription, WantedItem.subscription_id == Subscription.id)  # type: ignore[arg-type]
            .where(
                WantedItem.status == WantedStatus.IMPORTED,
                WantedItem.in_scope.is_(True),  # type: ignore[attr-defined]
                # 洗版的主场景恰恰是"已收齐"（completed）的订阅——只有
                # 用户显式暂停才停（quality-upgrade.md §6.3）
                Subscription.status != SubscriptionStatus.PAUSED,  # type: ignore[arg-type]
                Subscription.id.in_(subscription_ids) if subscription_ids is not None else True,
                or_(
                    Subscription.rule_set_id.in_(upgrade_rule_ids),
                    Subscription.selection_mode == "smart",
                ),
            )
        )
        upgrade_subs: set[int] = set()
        for wanted, subscription in result.all():
            spec = (
                read_policy(subscription)
                if subscription.selection_mode == "smart"
                else specs.get(subscription.rule_set_id)
            )
            if spec is None:
                continue
            ctx = await _ensure_context(session, contexts, wanted.media_item_id, subscription, spec)
            if ctx is None:
                continue
            unit = (wanted.season_number, wanted.episode_number)
            if wanted.quality and upgrade_ready(wanted, spec, now=now):
                ctx.upgrade_wanted[unit] = wanted
                ctx.upgrade_snapshots[unit] = QualitySnapshot.model_validate(wanted.quality)
                if subscription.id is not None:
                    upgrade_subs.add(subscription.id)
            else:
                ctx.upgrade_blocked[unit] = wanted

        if upgrade_subs:
            # 在途去重、证伪排除与当前在库来源记忆（同档字幕修补时避免重抓当前同一颗种子）
            from movieclaw_api.services.download_sources import stamps_for_files
            from movieclaw_db.models import (
                DownloadAttemptStatus,
                LibraryFile,
                SubscriptionDownloadAttempt,
            )

            all_sub_attempts = list(
                (
                    await session.execute(
                        select(SubscriptionDownloadAttempt).where(
                            SubscriptionDownloadAttempt.subscription_id.in_(upgrade_subs),  # type: ignore[union-attr]
                        )
                    )
                ).scalars()
            )
            in_flight: dict[int, set[tuple[int, int]]] = {}
            excluded: dict[int, set[tuple[str, str]]] = {}
            source_by_hash: dict[tuple[int, str], tuple[str, str]] = {}
            terminal = {
                DownloadAttemptStatus.SUPERSEDED,
                DownloadAttemptStatus.RETAINED,
                DownloadAttemptStatus.IMPORTED,
                DownloadAttemptStatus.FAILED,
                DownloadAttemptStatus.CANCELLED,
            }
            for attempt in all_sub_attempts:
                if attempt.info_hash and attempt.site_id and attempt.torrent_id:
                    source_by_hash[(attempt.subscription_id, attempt.info_hash.lower())] = (
                        attempt.site_id,
                        attempt.torrent_id,
                    )
                if attempt.purpose != "upgrade":
                    continue
                units = {
                    (int(u[0]), int(u[1]))
                    for u in attempt.units
                    if isinstance(u, list) and len(u) == 2
                }
                if attempt.status == DownloadAttemptStatus.FAILED:
                    # 证伪的候选进排除清单（§4.3），同一假资源不抓第二次
                    if attempt.site_id and attempt.torrent_id:
                        excluded.setdefault(attempt.subscription_id, set()).add(
                            (attempt.site_id, attempt.torrent_id)
                        )
                elif attempt.status not in terminal:
                    in_flight.setdefault(attempt.subscription_id, set()).update(units)

            upgrade_item_ids = {
                ctx.item.id
                for ctx in contexts.values()
                if ctx.upgrade_wanted and ctx.item.id is not None
            }
            file_sources_by_item: dict[int, dict[tuple[int, int], set[tuple[str, str]]]] = {}
            if upgrade_item_ids:
                item_files = list(
                    (
                        await session.execute(
                            select(LibraryFile).where(
                                LibraryFile.media_item_id.in_(upgrade_item_ids),  # type: ignore[union-attr]
                                LibraryFile.in_place(),
                            )
                        )
                    ).scalars()
                )
                file_stamps = await stamps_for_files(
                    session, [f.id for f in item_files if f.id is not None]
                )
                for f in item_files:
                    stamp = file_stamps.get(f.id or 0)
                    if stamp and stamp[0] and stamp[1]:
                        file_sources_by_item.setdefault(f.media_item_id, {}).setdefault(
                            (f.season_number, f.episode_number), set()
                        ).add((stamp[0], stamp[1]))

            for ctx in contexts.values():
                sub_id = ctx.subscription.id
                if sub_id is None or not ctx.upgrade_wanted:
                    continue
                for unit in in_flight.get(sub_id, ()):  # 在途单元本轮不再比，转入铁律阻挡集
                    moved = ctx.upgrade_wanted.pop(unit, None)
                    ctx.upgrade_snapshots.pop(unit, None)
                    if moved is not None:
                        ctx.upgrade_blocked[unit] = moved
                ctx.upgrade_excluded = frozenset(excluded.get(sub_id, set()))
                by_unit = dict(file_sources_by_item.get(ctx.item.id or 0, {}))
                for unit, wanted in ctx.upgrade_wanted.items():
                    sources = set(by_unit.get(unit, set()))
                    if wanted.info_hash:
                        src = source_by_hash.get((sub_id, wanted.info_hash.lower()))
                        if src:
                            sources.add(src)
                    if sources:
                        ctx.upgrade_current_sources[unit] = sources

    # 空上下文（缺口与洗版都为零）没有比对价值，剔除以便调用方快速返回
    contexts = {
        media_id: ctx for media_id, ctx in contexts.items() if ctx.open_wanted or ctx.upgrade_wanted
    }

    # -- 下载核验的负面记忆 ---------------------------------------------------
    # 实测缺集的来源永久按单元排除（缺口与洗版共用，纯洗版订阅也要加载）；
    # 文件集号无法解释的来源通常只在映射快照未变时排除。旧快照仍有单元在途时
    # 也暂不放行，避免同一 hash 同时承担两份解释。
    active_contexts_by_sub = {
        ctx.subscription.id: ctx
        for ctx in contexts.values()
        if ctx.subscription.id is not None
    }
    if active_contexts_by_sub:
        from movieclaw_db.models import SubscriptionDownloadAttempt

        proven: dict[int, dict[tuple[int, int], set[tuple[str, str]]]] = {}
        unresolved: dict[int, dict[tuple[int, int], set[tuple[str, str]]]] = {}
        in_flight_tasks = {
            (subscription_id, info_hash.lower())
            for subscription_id, info_hash in (
                await session.execute(
                    select(WantedItem.subscription_id, WantedItem.info_hash).where(
                        WantedItem.subscription_id.in_(active_contexts_by_sub),  # type: ignore[union-attr]
                        WantedItem.info_hash.is_not(None),  # type: ignore[union-attr]
                        WantedItem.status.in_(  # type: ignore[attr-defined]
                            (WantedStatus.GRABBED, WantedStatus.DOWNLOADED)
                        ),
                    )
                )
            ).tuples()
            if info_hash
        }
        attempts = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id.in_(active_contexts_by_sub),  # type: ignore[union-attr]
                )
            )
        ).scalars()
        for attempt in attempts:
            memory = attempt.content_missing or {}
            sources = {
                (str(source[0]), str(source[1]))
                for source in memory.get("sources", [])
                if isinstance(source, list) and len(source) == 2
            }
            if sources:
                for unit in memory.get("units", []):
                    if isinstance(unit, list) and len(unit) == 2:
                        proven.setdefault(attempt.subscription_id, {}).setdefault(
                            (int(unit[0]), int(unit[1])), set()
                        ).update(sources)
            ctx = active_contexts_by_sub.get(attempt.subscription_id)
            if ctx is None:
                continue
            current_mapping = ctx.item.season_mapping or []
            submission = attempt.submission or {}
            frozen_mapping = submission.get(SNAPSHOT_KEY)
            task_still_active = (
                attempt.subscription_id,
                attempt.info_hash.lower(),
            ) in in_flight_tasks
            for memory in submission.get(UNIT_UNRESOLVED_MEMORY_KEY, []):
                if not isinstance(memory, dict):
                    continue
                memory_mapping = memory.get("mapping")
                if memory_mapping != current_mapping and not (
                    task_still_active and frozen_mapping == memory_mapping
                ):
                    continue
                sources = {
                    (str(source[0]), str(source[1]))
                    for source in memory.get("sources", [])
                    if isinstance(source, list) and len(source) == 2
                }
                if memory_mapping != current_mapping:
                    # 旧快照仍有单元在途时，同一来源不能抢先按新边界认领任何
                    # 当前缺口；等旧解释结束后，映射版本变化才让它重新参选。
                    for unit in ctx.open_wanted:
                        unresolved.setdefault(attempt.subscription_id, {}).setdefault(
                            unit, set()
                        ).update(sources)
                    continue
                for unit in memory.get("units", []):
                    if isinstance(unit, list) and len(unit) == 2:
                        unresolved.setdefault(attempt.subscription_id, {}).setdefault(
                            (int(unit[0]), int(unit[1])), set()
                        ).update(sources)
        for ctx in contexts.values():
            if ctx.subscription.id is not None:
                ctx.content_missing = proven.get(ctx.subscription.id, {})
                ctx.unit_unresolved = unresolved.get(ctx.subscription.id, {})

    # -- 同 info_hash 已入库单元记忆（issue #1394）----------------------------
    # 同一份资源已经作为别的单元入库时，后续搜索即使命中季号映射也不能再静默
    # 投给另一组单元。按 (subscription_id, info_hash) 查真实在库工单，再通过
    # attempt 反查已知站点来源（含跨站冲突后补记的来源）。
    if active_contexts_by_sub:
        from movieclaw_db.models import SubscriptionDownloadAttempt

        imported_by_hash: dict[tuple[int, str], set[tuple[int, int]]] = {}
        imported_rows = (
            await session.execute(
                select(
                    WantedItem.subscription_id,
                    WantedItem.info_hash,
                    WantedItem.season_number,
                    WantedItem.episode_number,
                ).where(
                    WantedItem.subscription_id.in_(active_contexts_by_sub),  # type: ignore[union-attr]
                    WantedItem.status == WantedStatus.IMPORTED,
                    WantedItem.info_hash.is_not(None),  # type: ignore[union-attr]
                )
            )
        ).tuples()
        for sub_id, info_hash, season, episode in imported_rows:
            if info_hash:
                imported_by_hash.setdefault((sub_id, info_hash.lower()), set()).add(
                    (int(season), int(episode))
                )
        if imported_by_hash:
            sub_ids_with_imported = {sub_id for sub_id, _ in imported_by_hash}
            imported_attempts = (
                await session.execute(
                    select(SubscriptionDownloadAttempt).where(
                        SubscriptionDownloadAttempt.subscription_id.in_(sub_ids_with_imported),  # type: ignore[union-attr]
                    )
                )
            ).scalars()
            for attempt in imported_attempts:
                normalized_hash = attempt.info_hash.lower()
                units = imported_by_hash.get((attempt.subscription_id, normalized_hash))
                if not units:
                    continue
                ctx = active_contexts_by_sub.get(attempt.subscription_id)
                if ctx is None:
                    continue
                submission = attempt.submission or {}
                current_mapping = ctx.item.season_mapping or []
                retrying_new_mapping = (
                    SNAPSHOT_KEY in submission
                    and submission[SNAPSHOT_KEY] != current_mapping
                    and any(
                        record.get("mapping") == submission.get(SNAPSHOT_KEY)
                        for record in submission.get(UNIT_UNRESOLVED_MEMORY_KEY, [])
                        if isinstance(record, dict)
                    )
                )
                if retrying_new_mapping:
                    continue
                sources: set[tuple[str, str]] = set()
                if attempt.site_id and attempt.torrent_id:
                    sources.add((attempt.site_id, attempt.torrent_id))
                for entry in submission.get(IMPORTED_CONFLICT_SOURCES_KEY, []):
                    if isinstance(entry, list) and len(entry) == 2:
                        sources.add((str(entry[0]), str(entry[1])))
                frozen_units = frozenset(units)
                for source_key in sources:
                    ctx.imported_sources[source_key] = (normalized_hash, frozen_units)

    # 回填已知季号（"无季号单集"的安全推断依赖它；从工单推导即覆盖订阅关心的季）
    for ctx in contexts.values():
        seasons = tuple(
            sorted({s for s, _ in ctx.open_wanted} | {s for s, _ in ctx.upgrade_wanted})
        )
        # 用 replace 而不是逐字段重建：逐字段重建会在 MediaIdentity 长出新字段
        # 时**静默丢掉**它（判定口径的裂缝就是这么来的），这里只改季号一项
        ctx.identity = replace(ctx.identity, season_numbers=seasons)
    return contexts


# ---------------------------------------------------------------------------
# 评估与投递
# ---------------------------------------------------------------------------


# 站点分类粗筛：这些分类的资源不可能满足影视订阅。真实教训——《霸王别姬》
# 的原声音乐专辑（标题含英文名+年份精确匹配）曾胜出投递：站点已经明确告诉
# 我们它是 music，必须在进内核之前剔除。分类 NULL（未知）与 other（杂项，
# 语义模糊）不剔除，宁可多算——电影/剧集互斥由 attrs.media_type 冲突检查兜住。
_NON_VIDEO_CATEGORIES = frozenset({"music", "game", "av"})


def to_candidate(row: SiteTorrent | Row) -> TorrentCandidate | None:
    """SiteTorrent 行 → 内核候选。粗筛：未扩充属性 / 明确非影视分类的行不可匹配。

    也接受只选了同名列的 Core 行（发布预测按列批量取回几万行，不装配 ORM 对象）。
    """
    if not row.attrs:
        return None
    if row.category in _NON_VIDEO_CATEGORIES:
        return None
    return TorrentCandidate(
        site_id=row.site_id,
        torrent_id=row.torrent_id,
        title=row.title,
        subtitle=row.subtitle,
        attrs=TorrentAttrs.model_validate(row.attrs),
        imdb_id=row.imdb_id,
        douban_id=row.douban_id,
        size_bytes=row.size_bytes,
        seeders=row.seeders,
        is_free=row.is_free,
        hit_and_run=row.hit_and_run,
        download_url=row.download_url,
        publish_time=row.publish_time,
    )


def _id_conflict_verdict(match: IdentityMatch) -> RuleVerdict:
    """把内核报告的 ID 冲突包装成一条可进活动流水的拒绝理由。

    借用 RuleVerdict 只是为了复用 ``_log_rejection`` 的去重与单集履历注解，
    它并非规则过滤的结论——身份阶段就被否掉的候选压根走不到规则那一步。
    """
    return RuleVerdict(
        accepted=False,
        reason_code="identity_id_conflict",
        # matcher 的裁决只收字符串：落中文原文，展示侧按读者语言另给引用
        reason_text=source_text("subscription.matching.idConflict", conflict=match.id_conflict),
    )


def _ambiguous_verdict(outcome: str, reason: str) -> RuleVerdict:
    """同名同年歧义的拒绝理由（``reject`` 自动否决 / ``ask`` 已转待确认）。"""
    return RuleVerdict(
        accepted=False,
        reason_code=f"identity_ambiguous_{outcome}",
        reason_text=reason,
    )


def _absurd_size_verdict(reason: str) -> RuleVerdict:
    """体积极端档的拒绝理由。

    与 ``_id_conflict_verdict`` 同理，借 RuleVerdict 复用 ``_log_rejection``
    的去重与单集履历注解——它不是规则过滤的结论，而是身份层的反证。
    """
    return RuleVerdict(
        accepted=False,
        reason_code="size_absurd_for_runtime",
        reason_text=source_text("subscription.matching.absurdSize", reason=reason),
    )


def _recheck_mismatch_verdict(candidate: TorrentCandidate) -> RuleVerdict:
    """复核取回 ID 后连身份都不成立了——理论上不可达（片名年份没变），但
    真出现说明这个候选的证据自相矛盾，按拒绝处理并留痕。"""
    return RuleVerdict(
        accepted=False,
        reason_code="identity_recheck_failed",
        reason_text=source_text(
            "subscription.matching.recheckFailed", title=candidate.title[:60]
        ),
    )


# 身份证据强度的选优次序：ID 佐证过的候选永远优先于只靠片名+年份蒙的。
# 缺了这一档，一个"只靠片名蒙的、做种数多"的候选会赢过"IMDb 精确命中、
# 做种数少"的候选——正是同名同年错配能走到投递的原因之一。
_CONFIDENCE_RANK = {"exact_id": 2, "title_year": 1, "title_only": 0}


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _forecast_earliest_at(wanted: WantedItem) -> datetime | None:
    """读取工单预测发布窗口下界（aware UTC）：优先 ``window_start``，缺失时退回 ``predicted_at``。

    ``predicted_at`` 是历史发布偏移的中位数，完整资源早于中位数几分钟发布属常态；
    以窗口下界 ``window_start`` 为准，避免永久排除在窗口内正常发布的整季包。
    无预测、快照不匹配当前播出日或格式异常时返回 None。
    """
    forecast = wanted.release_forecast
    if not isinstance(forecast, dict):
        return None
    target_air_date = forecast.get("target_air_date")
    if (
        isinstance(target_air_date, str)
        and wanted.air_date is not None
        and target_air_date != wanted.air_date.isoformat()
    ):
        return None
    for key in ("window_start", "predicted_at"):
        raw = forecast.get(key)
        if not isinstance(raw, str):
            continue
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            continue
        return _as_utc(parsed)
    return None


def covered_units(
    match: IdentityMatch,
    open_units: dict[tuple[int, int], WantedItem],
    *,
    published,
    published_at: datetime | None = None,
) -> list[WantedItem]:
    """身份匹配结果 × 未满足工单 → 本候选能满足的工单列表（整季/全集包在此展开）。

    **发布时间是覆盖范围的物理上限**（真实教训：2025-12 发布的他剧整季包曾把
    2026-06 才开播订阅的未播集标记为已投递）：
    - 整季/全集包展开只覆盖"种子发布时已播出"的集；未定档集无证据，不覆盖；
      在播出日当天（``w.air_date == published``），若工单已有发布时间预测
      （优先 ``release_forecast.window_start``，缺失时退回 ``predicted_at``）
      且种子有发布时刻（``published_at``），发布早于该下界的整季/全集包不覆盖
      该集，防止同日早些时候发布的半季包误认领当晚才播的集（issue #1459）；
    - 显式声明的集号（标题写明 E05）信其声明，容许播出日比发布日晚
      ``EARLY_RELEASE_TOLERANCE``（平台常提前一两天首发，issue #1044）；再晚的
      仍剔除——远期集在物理上不可能已经存在于种子里。
    ``published``：种子发布日期（date）；未知时调用方传评估当日（保守可用）。
    ``published_at``：种子发布时刻（datetime，可选）；提供时对播出当天的整季/全集包
    启用预测窗口下界比较。
    """
    published_utc = _as_utc(published_at) if published_at is not None else None

    def _airable(w: WantedItem, *, require_dated: bool) -> bool:
        if w.air_date is None:
            return not require_dated
        if w.air_date > published:
            return False
        if w.air_date == published and published_utc is not None:
            earliest_at = _forecast_earliest_at(w)
            if earliest_at is not None and published_utc < earliest_at:
                return False
        return True

    def _explicit_airable(w: WantedItem) -> bool:
        # 标题明确写了这一集：容许常见的一两天提前首发（EARLY_RELEASE_TOLERANCE），
        # 再往前就更像集号错配/远期集，仍剔除
        if w.air_date is None:
            return True
        return w.air_date <= published + EARLY_RELEASE_TOLERANCE

    def _declared(w: WantedItem) -> bool:
        # 「全 N 集」声明兜住未定档单元（多为超出 TMDB 的占位集，issue #640）：
        # 它们没有播出日期可比发布时间，包里有没有只能信标题声明的总集数。
        # 只在能确定声明指向哪一季时采信——多季包的"全 N 集"说不清是哪季的
        total = match.declared_total
        return w.air_date is None and total is not None and 0 < w.episode_number <= total

    def _beyond_declared(w: WantedItem) -> bool:
        # 「全 N 集」也是上限：包里不可能有第 N+1 集。真实教训：全 8 集的同名剧
        # 整季包被展开到 13 集的纪录片订阅上，E09~E13 永远选不到文件、对账空转
        total = match.declared_total
        return total is not None and total > 0 and w.episode_number > total

    if match.is_complete_series:
        # 全集包不承诺特别篇（season 0 的具体集）：市面上的"全集/合集"几乎
        # 从不收录 SP/短剧集，赌它包含的代价是工单挂上一个永远等不来的种子
        # （真实教训：绝命毒师全集包 62 个文件全是 S01-S05 正剧，S00 工单
        # 以 grabbed 卡死"等待入库"）。特别篇只信显式声明——标题写明 S00/SP
        # 时走 episodes / pack_seasons 通道覆盖。电影单元 (0, 0) 不受影响。
        regular_seasons = {s for s, _ in open_units if s != 0}
        single_season = len(regular_seasons) == 1
        return [
            w
            for w in open_units.values()
            if not (w.season_number == 0 and w.episode_number > 0)
            and not (single_season and _beyond_declared(w))
            and (
                _airable(w, require_dated=True)
                or (single_season and w.season_number != 0 and _declared(w))
            )
        ]
    if match.normalized_pack:
        # 站点整季包平移成的集区间（issue #1155）：区间已按声明总集数截断，覆盖
        # 语义同下面的单季 pack_seasons 通道——只认发布前已播出的集，未定档的
        # 只在声明了总集数时才认（截断后的区间就是声明范围）。不能走显式集号
        # 通道：那条路信标题写明的集号，会认领包里根本没有的远期/未定档集
        return [
            w
            for key, w in open_units.items()
            if key in match.episodes
            and (
                _airable(w, require_dated=True)
                or (w.air_date is None and bool(match.declared_total))
            )
        ]
    result = [
        w for key, w in open_units.items() if key in match.episodes and _explicit_airable(w)
    ]
    if match.pack_seasons:
        single_pack = len(match.pack_seasons) == 1
        result.extend(
            w
            for (season, _), w in open_units.items()
            if season in match.pack_seasons
            and w not in result
            and not (single_pack and _beyond_declared(w))
            and (_airable(w, require_dated=True) or (single_pack and _declared(w)))
        )
    return result


def drop_proven_missing(
    ctx: MediaContext, candidate: TorrentCandidate, covered: list[WantedItem]
) -> list[WantedItem]:
    """剔除该来源实测缺失、或在当前映射下无法解释的集。

    负面记忆按 (季, 集) 记，不是整个候选一票否决：全集包缺一集特别篇时，它对
    其余集仍然有效。集号无法解释的结论还带映射快照，元数据修正后允许重试。
    """
    if not ctx.content_missing and not ctx.unit_unresolved:
        return covered
    source = (candidate.site_id, candidate.torrent_id)
    return [
        wanted
        for wanted in covered
        if source
        not in ctx.content_missing.get((wanted.season_number, wanted.episode_number), ())
        and source
        not in ctx.unit_unresolved.get((wanted.season_number, wanted.episode_number), ())
    ]


async def _resolve_upgrade(
    repo: SubscriptionRepository,
    ctx: MediaContext,
    candidate: TorrentCandidate,
    match: IdentityMatch,
    units: dict[tuple[int, int], WantedItem],
    published,
    source: str,
    *,
    quiet: bool = False,
) -> tuple[list[WantedItem], tuple[str, str] | None]:
    """候选对洗版单元的判定（quality-upgrade.md §5）。

    整季包铁律：候选覆盖的**每个**洗版单元都必须构成合法升级，任一判否即
    整体放弃洗版维度（缺口维度不受影响）——杜绝"为洗 3 集重下整季"。

    噪音控制：``upgrade_not_better`` / ``upgrade_at_cutoff`` 是常态不记活动；
    ``upgrade_not_comparable`` 是用户该知道的数据质量问题，按 MATCH_REJECTED
    既有去重规则记录（第二遍 ``quiet=True`` 不重复记）。

    返回 (可洗单元列表, (当前档位, 候选档位) 标签)——标签供投递活动文案。
    """
    from movieclaw_matcher import compare_upgrade, subtitle_satisfied

    if not units:
        return [], None
    cand_source = (candidate.site_id, candidate.torrent_id)
    if cand_source in ctx.upgrade_excluded:
        return [], None  # 既往证伪的候选（§4.3），不抓第二次
    covered = [
        w
        for w in drop_proven_missing(
            ctx,
            candidate,
            covered_units(
                match, units, published=published, published_at=candidate.publish_time
            ),
        )
        if cand_source
        not in ctx.upgrade_current_sources.get((w.season_number, w.episode_number), ())
    ]
    if not covered:
        return [], None
    # 铁律的另一半：常规画质洗版中，包若覆盖了不可洗的已入库单元（到顶/不可比/在途）→
    # 整体放弃洗版维度。但若包覆盖的单元存在实测字幕缺陷（空壳或缺失字幕），允许按选择性
    # 下载只抓取需要修补的单集，不因同季其他已修好集一票否决（issue #1366）
    smart = isinstance(ctx.spec, SmartPolicy)
    partial_subtitle_repair = any(
        not subtitle_satisfied(ctx.upgrade_snapshots[u], ctx.spec)
        for w in covered
        if (u := (w.season_number, w.episode_number)) in ctx.upgrade_snapshots
    )
    allow_partial = smart or partial_subtitle_repair
    if (
        not allow_partial
        and ctx.upgrade_blocked
        and covered_units(
            match, ctx.upgrade_blocked, published=published, published_at=candidate.publish_time
        )
    ):
        return [], None
    labels: tuple[str, str] | None = None
    accepted = []
    for wanted in covered:
        snapshot = ctx.upgrade_snapshots.get((wanted.season_number, wanted.episode_number))
        if snapshot is None:  # 理论不可达：快照与单元同步维护
            if allow_partial:
                continue
            return [], None
        upgrade_verdict = compare_upgrade(candidate, snapshot, ctx.spec)
        if not upgrade_verdict.accepted:
            if upgrade_verdict.reason_code == "upgrade_not_comparable" and not quiet:
                await _log_rejection(repo, ctx, candidate, covered, upgrade_verdict, source)
            if allow_partial:
                continue
            return [], None
        accepted.append(wanted)
        if labels is None and upgrade_verdict.current_label and upgrade_verdict.candidate_label:
            labels = (upgrade_verdict.current_label, upgrade_verdict.candidate_label)
    return accepted, labels


async def drop_protected_sites(
    session: AsyncSession, torrents: list[SiteTorrent]
) -> list[SiteTorrent]:
    """站点保护第二道闸（第一道在搜索扇出）：剔除受保护站点的种子行。

    被动匹配（种子同步照常索引受保护站点）只有这一道闸，绝不可绕过，
    见 docs/design/site-protection-ratio-boost.md 1.2。
    """
    if not torrents:
        return torrents
    protected_sites = set(
        (
            await session.execute(
                select(SiteCredential.site_id).where(
                    SiteCredential.protected == True  # noqa: E712 -- SQL 表达式需用 ==
                )
            )
        )
        .scalars()
        .all()
    )
    if not protected_sites:
        return torrents
    return [t for t in torrents if t.site_id not in protected_sites]


async def evaluate_and_dispatch(
    session: AsyncSession,
    torrents: list[SiteTorrent],
    *,
    source: str,
    subscription_ids: set[int] | None = None,
) -> MatchSummary:
    """共享管道主入口：一批种子 × 全部活跃缺口 → 匹配/过滤/选优/投递。

    ``source`` 是可读中文（"被动匹配"/"主动搜索"），进日志与活动 payload。
    """
    # 循环导入规避：投递层引用本模块的常量
    from movieclaw_api.services.subscription.dispatch import dispatch

    summary = MatchSummary(torrents_seen=len(torrents))
    torrents = await drop_protected_sites(session, torrents)
    # 集数证据要看"缺口已清零"的订阅：TMDB 少录集数的剧恰恰停在这一步，
    # 下面的缺口上下文根本不会装载它们（issue #640）
    from movieclaw_api.services.subscription.episode_floor import record_episode_overflow

    await record_episode_overflow(session, torrents, subscription_ids=subscription_ids)
    contexts = await load_match_context(session, subscription_ids=subscription_ids)
    if not contexts:
        return summary

    # 第一遍：逐种子评估，按条目聚合通过的候选，规则拒绝当场记活动
    accepted: dict[
        int, list[tuple[TorrentCandidate, IdentityMatch, RuleVerdict, tuple[int, ...]]]
    ] = {}
    repo = SubscriptionRepository(session)
    from movieclaw_api.services.subscription.smart_selection import candidate_pool, plan_selection

    pools = await candidate_pool(session, contexts, torrents)
    identity_rejections_by_media = {}
    # 候选覆盖的单元：插件淘汰（subscription.candidates.filter）时按它记订阅动态
    covered_by_key: dict[int, dict[str, list[WantedItem]]] = {}
    for media_id, ctx in contexts.items():
        pool = await drop_protected_sites(session, pools[media_id])
        for row in pool:
            candidate = to_candidate(row)
            if candidate is None:
                continue
            published = publish_calendar_date(candidate.publish_time)
            match = match_identity(candidate, ctx.identity)
            if match is None:
                continue
            match = await recheck_file_units(session, candidate, ctx.identity, match)
            if match.unit_rejection:
                summary.rejected += 1
                await _log_unit_rejection(repo, ctx, candidate, match, source)
                continue
            covered = drop_proven_missing(
                ctx,
                candidate,
                covered_units(
                    match,
                    ctx.open_wanted,
                    published=published,
                    published_at=candidate.publish_time,
                ),
            )
            upgrade_covered, _ = await _resolve_upgrade(
                repo, ctx, candidate, match, ctx.upgrade_wanted, published, source
            )
            if not covered and not upgrade_covered:
                # 两种完全不同的情形，不能共用一个静默的 continue（issue #1155）：
                # - 包里就是没有我要的集：日常情况，保持静默（全记下来会刷屏）；
                # - 该条目的季号被站点拆开发布、而这个季号在内核眼里根本不存在
                #   （"我读不懂它的编号"）：这是一条真问题，必须留下解释，
                #   否则用户只看到"没有资源"，分不清是站点没发还是软件坏了
                if _season_unmapped(ctx, match):
                    summary.rejected += 1
                    await _log_uncovered(repo, ctx, candidate, match, source)
                continue  # 身份命中但既无缺口也无可洗单元，无需任何动作
            summary.identity_hits += 1
            imported_record = ctx.imported_sources.get((candidate.site_id, candidate.torrent_id))
            if imported_record is not None:
                imported_hash, imported_units = imported_record
                target_rows = covered or upgrade_covered
                target_units = {(w.season_number, w.episode_number) for w in covered} | {
                    (w.season_number, w.episode_number) for w in upgrade_covered
                }
                if has_imported_unit_conflict(imported_units, target_units, match):
                    summary.rejected += 1
                    assert ctx.subscription.id is not None
                    await log_imported_unit_conflict(
                        repo,
                        ctx.subscription.id,
                        candidate,
                        target_rows,
                        imported_units,
                        source,
                        info_hash=imported_hash,
                    )
                    continue
            if match.season_normalized:
                # 站点季号换算成功且真的覆盖到了单元：留一条说明，回答
                # "为什么站点的第 2 季能补第 13 集"（设计 §8）
                await _log_season_mapped(repo, ctx, candidate, match, source)
            if match.id_conflict:
                if ctx.item.kind == "movie":
                    identity_rejections_by_media.setdefault(media_id, {})[
                        candidate_key(candidate)
                    ] = reference(
                        "subscription.matching.identityRejected",
                        title=candidate.title,
                        reason=reference(
                            "subscription.matching.idConflict", conflict=match.id_conflict
                        ),
                    )
                # 外部 ID 反证：站点明确说了这是另一部片。当下没有别的上下文
                # 可以推翻它（时长/体积反证与孪生条目探测尚未落地），按保守
                # 口径否决——但**必须留下解释**：站点的 IMDb 是上传者手填的，
                # 填错真实存在，用户看到活动流水才可能发现"这是站点标错了"
                # 并手动选种。静默拒绝会让漏配变成一个查不出原因的哑巴故障
                summary.rejected += 1
                await _log_rejection(
                    repo,
                    ctx,
                    candidate,
                    covered or upgrade_covered,
                    _id_conflict_verdict(match),
                    source,
                )
                continue
            pack_units = len(match.episodes) or (len(covered) + len(upgrade_covered))
            verdict = evaluate_rules(candidate, ctx.spec, pack_episode_count=pack_units)
            if not verdict.accepted:
                summary.rejected += 1
                await _log_rejection(
                    repo, ctx, candidate, covered or upgrade_covered, verdict, source
                )
                continue
            # 体积÷片长 的**极端档**：离谱到不可能是正片的直接否决
            # （identity-confidence.md §6；贴近阈值的可疑档仍走下面的 shadow）。
            # 位置在这里而不是投递前，是因为选优只在"多个合格候选"里挑好的——
            # 一个预告片只要通过了规则，在只剩它一个的那一轮就必然中选，体积
            # 根本不参与打分。放在这里它压根进不了候选池，拒绝原因也走现成的
            # 去重记账，用户在活动流水里看得见（真实教训：113 MB 的「1080p
            # 正片」是那一轮唯一的合格候选，被原样投了出去）
            if absurd := absurdly_small_for_runtime(candidate, ctx.identity):
                summary.rejected += 1
                await _log_rejection(
                    repo,
                    ctx,
                    candidate,
                    covered or upgrade_covered,
                    _absurd_size_verdict(absurd),
                    source,
                )
                continue
            # 洗版选优的排序位次（§15.4）：只有**纯洗版**候选才带真实档位。
            # 判据带上 `not covered` 是有意的——凡是覆盖了缺口单元的候选一律
            # 取哨兵值，于是缺口单元的竞争者之间仍完全按评分排序，本次改动
            # 对缺口侧的选优结果可证明为零影响（免费优先是既有决策，
            # 不该被一个只修洗版的补丁顺带改掉）。
            upgrade_rank = (
                candidate_ladder_rank(candidate.attrs, ctx.spec)
                if upgrade_covered and not covered
                else _NO_UPGRADE_RANK
            )
            accepted.setdefault(media_id, []).append((candidate, match, verdict, upgrade_rank))
            covered_by_key.setdefault(media_id, {})[candidate_key(candidate)] = (
                covered or upgrade_covered
            )

    # 第二遍：按条目选优投递。整季包优先（已确认决策）；一个候选投出后，
    # 它覆盖的单元从缺口/洗版清单里划掉，剩余单元继续由次优候选补。
    # 洗版档位排在评分之前（§15.4）：洗版不急，宁可等一个档位更高的，也不要
    # 因为免费加分先抓个"只高半档"的版本、下一轮再洗一次（同一单元两次下载）。
    # 缺口侧不受影响——覆盖缺口的候选档位位次恒为 _NO_UPGRADE_RANK（见上），
    # 而纯洗版候选按定义不碰缺口单元，两侧的选优互不干扰。
    for media_id, ctx in contexts.items():
        entries = accepted.get(media_id, [])
        # 插件规则在核心规则之后再淘汰一轮（plugin-phase2b.md §2）；淘汰原因与核心拒绝一样记动态
        covered_here = covered_by_key.get(media_id, {})
        entries = await _plugin_filter(repo, ctx, entries, covered_here, source, summary)
        # 身份证据强度排在洗版档位与评分之前：先要**对的片**，再谈档位和评分。
        # 位置在 is_pack 之后是刻意的——"整季包优先"是既有的已确认决策，本次
        # 只补身份维度，不顺手改包优先的语义。站点优先级紧挨评分之前（#806）：
        # 用户排在前面的站点有合格资源，就不让后面站点的免费加分抢走
        from movieclaw_matcher import subtitle_satisfied

        repairing_subtitles = any(
            not subtitle_satisfied(snap, ctx.spec) for snap in ctx.upgrade_snapshots.values()
        )
        entries.sort(
            key=lambda e: (
                e[1].is_pack,
                _CONFIDENCE_RANK.get(e[1].confidence, 0),
                e[3],
                site_rank(e[0], ctx.spec),
                int(
                    repairing_subtitles
                    and ("repack" in e[0].title.casefold() or "proper" in e[0].title.casefold())
                ),
                e[2].score,
                e[0].seeders or 0,
            ),
            reverse=True,
        )
        entries = await plugin_rank(
            ctx.item, ctx.subscription, ctx.spec, entries, covered_here, purpose="wanted"
        )
        # 身份核验先于智能品质/等待决策：被拦截的候选不能占位或消耗等待预算。
        identity_rejections = identity_rejections_by_media.get(media_id, {})
        verified = []
        for candidate, match, verdict, rank in entries:
            published = publish_calendar_date(candidate.publish_time)
            targets = drop_proven_missing(
                ctx,
                candidate,
                covered_units(
                    match,
                    ctx.open_wanted,
                    published=published,
                    published_at=candidate.publish_time,
                ),
            )
            upgrade_targets, _ = await _resolve_upgrade(
                repo, ctx, candidate, match, ctx.upgrade_wanted, published, source, quiet=True
            )
            # 仅复核已通过规则的电影候选；结果回填索引，后续无需重复查询。
            if needs_external_id_recheck(candidate, ctx.identity):
                enriched = await fetch_external_ids(session, candidate)
                if enriched is not candidate:
                    rechecked = match_identity(enriched, ctx.identity)
                    if rechecked is None or rechecked.id_conflict:
                        summary.rejected += 1
                        await _log_rejection(
                            repo,
                            ctx,
                            enriched,
                            targets or upgrade_targets,
                            _id_conflict_verdict(rechecked)
                            if rechecked is not None
                            else _recheck_mismatch_verdict(enriched),
                            source,
                        )
                        identity_rejections[candidate_key(candidate)] = reference(
                            "subscription.matching.idMismatch", title=candidate.title
                        )
                        continue
                    # 证据变强了：候选与判定一起换成复核后的版本，投递台账
                    # 记下的就是 exact_id
                    candidate, match = enriched, rechecked
            # 同名同年歧义（§9）：走到这里还只有"片名+年份"这一条证据的电影，
            # 先问一句"这部片有没有同名同年的兄弟"。有兄弟就不能再凭片名年份
            # 自动投——那正是本次错配的成因。ID 佐证过的（exact_id）不受影响
            if match.confidence != "exact_id" and ctx.item.kind == "movie":
                twins = await ensure_twins(session, ctx.item)
                if twins:
                    assert ctx.subscription.id is not None
                    outcome, reason = await ambiguous_verdict(
                        session,
                        subscription_id=ctx.subscription.id,
                        item=ctx.item,
                        identity=ctx.identity,
                        candidate=candidate,
                        twins=twins,
                    )
                    summary.rejected += 1
                    await _log_rejection(
                        repo,
                        ctx,
                        candidate,
                        targets or upgrade_targets,
                        _ambiguous_verdict(outcome, reason),
                        source,
                    )
                    identity_rejections[candidate_key(candidate)] = reference(
                        "subscription.matching.identityRejected",
                        title=candidate.title,
                        reason=reason,
                    )
                    continue
            verified.append((candidate, match, verdict, rank))
        entries = verified
        selection_versions = {}
        if isinstance(ctx.spec, SmartPolicy):
            entries, selection_versions = await plan_selection(
                session, ctx, entries, identity_rejections=identity_rejections
            )
        remaining = dict(ctx.open_wanted)
        remaining_upgrade = dict(ctx.upgrade_wanted)
        for candidate, match, verdict, _rank in entries:
            published = publish_calendar_date(candidate.publish_time)
            targets = drop_proven_missing(
                ctx,
                candidate,
                covered_units(
                    match,
                    remaining,
                    published=published,
                    published_at=candidate.publish_time,
                ),
            )
            upgrade_targets, upgrade_labels = await _resolve_upgrade(
                repo, ctx, candidate, match, remaining_upgrade, published, source, quiet=True
            )
            if isinstance(ctx.spec, SmartPolicy):
                chosen_ids = selection_versions.get(candidate_key(candidate), {})
                targets = [w for w in targets if w.id in chosen_ids]
                upgrade_targets = [w for w in upgrade_targets if w.id in chosen_ids]
            if not targets and not upgrade_targets:
                continue
            # 体积÷片长 反证：**shadow 模式，只记录不改变行为**
            # （docs/design/identity-confidence.md §10.2）。阈值是凭经验拍的，
            # 直接开成否决会误伤正常发布；先让它在真实流量上跑一段，用投递
            # 活动 payload 里的这条记录统计触发率与误报率，再决定是否生效。
            # 只在真的投递出去的候选上记——那正是"这条规则本会拦下什么"的
            # 待考察样本，被规则拒掉的候选不在此列
            shadow = implausible_for_runtime(candidate, ctx.identity)
            if shadow:
                logger.info(
                    "体积反证（shadow，未生效）：%s/%s %s",
                    candidate.site_id,
                    candidate.torrent_id,
                    shadow,
                )
            done = await dispatch(
                session,
                subscription=ctx.subscription,
                item=ctx.item,
                wanted_rows=targets,
                candidate=candidate,
                verdict=verdict,
                source=source,
                upgrade_rows=upgrade_targets,
                upgrade_labels=upgrade_labels,
                match=match,
                shadow_notes={"bitrate_reject": shadow} if shadow else None,
                selection_versions=selection_versions.get(candidate_key(candidate)),
            )
            if done:
                summary.dispatched_units += len(targets) + len(upgrade_targets)
                summary.dispatched_torrents.append(f"{candidate.site_id}/{candidate.torrent_id}")
                for w in targets:
                    remaining.pop((w.season_number, w.episode_number), None)
                for w in upgrade_targets:
                    remaining_upgrade.pop((w.season_number, w.episode_number), None)

    if summary.identity_hits:
        logger.info(
            "%s：评估 %d 个种子，身份命中 %d，规则拒绝 %d，投递覆盖 %d 个单元",
            source,
            summary.torrents_seen,
            summary.identity_hits,
            summary.rejected,
            summary.dispatched_units,
        )
    return summary


Entry = tuple[TorrentCandidate, IdentityMatch, RuleVerdict, tuple[int, ...]]


def _batch(
    item: MediaItem,
    subscription: Subscription,
    spec: object,
    entries: list[Entry],
    covered: dict[str, list[WantedItem]],
    purpose: str,
) -> hooks.CandidateBatch:
    def view(
        candidate: TorrentCandidate, match: IdentityMatch, verdict: RuleVerdict
    ) -> hooks.CandidateView:
        key = candidate_key(candidate)
        attrs = candidate.attrs
        return hooks.CandidateView(
            key=key,
            site_id=candidate.site_id,
            torrent_id=candidate.torrent_id,
            title=candidate.title,
            subtitle=candidate.subtitle or "",
            size_bytes=candidate.size_bytes,
            seeders=candidate.seeders,
            is_free=candidate.is_free,
            hit_and_run=candidate.hit_and_run,
            resolution=attrs.resolution,
            media_source=attrs.media_source,
            video_codec=attrs.video_codec,
            hdr=tuple(attrs.hdr),
            release_group=attrs.release_group,
            remux=attrs.remux,
            is_pack=match.is_pack,
            units=tuple((w.season_number, w.episode_number) for w in covered.get(key, [])),
            score=verdict.score,
        )

    return hooks.CandidateBatch(
        media=hooks.media_brief(item),
        subscription_id=subscription.id,
        selection_mode="smart" if isinstance(spec, SmartPolicy) else "rules",
        purpose=purpose,
        candidates=tuple(view(c, m, v) for c, m, v, _ in entries),
    )


async def plugin_rejections(
    item: MediaItem,
    subscription: Subscription,
    spec: object,
    entries: list[Entry],
    covered: dict[str, list[WantedItem]],
    *,
    purpose: str,
) -> dict[str, hooks.Rejection]:
    """插件淘汰哪些候选（subscription.candidates.filter）；没有插件在听时不构造任何东西。"""
    if not entries or not hooks.active(hooks.CANDIDATES_FILTER):
        return {}
    batch = _batch(item, subscription, spec, entries, covered, purpose)
    result = await hooks.waterfall(
        hooks.CANDIDATES_FILTER, batch, terminal=lambda _batch: hooks.FilterResult()
    )
    return {r.key: r for r in result.rejected}


async def _plugin_filter(
    repo: SubscriptionRepository,
    ctx: MediaContext,
    entries: list[Entry],
    covered: dict[str, list[WantedItem]],
    source: str,
    summary: MatchSummary,
) -> list[Entry]:
    """插件规则在核心规则之后再淘汰一轮：只能淘汰、不能添加，原因与核心拒绝一样记进订阅动态。"""
    rejected = await plugin_rejections(
        ctx.item, ctx.subscription, ctx.spec, entries, covered, purpose="wanted"
    )
    if not rejected:
        return entries
    kept = []
    for entry in entries:
        key = candidate_key(entry[0])
        rejection = rejected.get(key)
        if rejection is None:
            kept.append(entry)
            continue
        summary.rejected += 1
        verdict = RuleVerdict(
            accepted=False,
            reason_code=f"plugin:{rejection.reason_code}",
            reason_text=rejection.reason_text,
        )
        await _log_rejection(repo, ctx, entry[0], covered.get(key, []), verdict, source)
    return kept


async def plugin_rank(
    item: MediaItem,
    subscription: Subscription,
    spec: object,
    entries: list[Entry],
    covered: dict[str, list[WantedItem]],
    *,
    purpose: str,
) -> list[Entry]:
    """插件重排候选（subscription.candidates.rank）：结果必须是原集合的重排，否则保持核心顺序。"""
    if len(entries) < 2 or not hooks.active(hooks.CANDIDATES_RANK):
        return entries
    batch = _batch(item, subscription, spec, entries, covered, purpose)
    result = await hooks.waterfall(
        hooks.CANDIDATES_RANK,
        batch,
        terminal=lambda b: hooks.RankResult(order=tuple(c.key for c in b.candidates)),
    )
    by_key = {candidate_key(entry[0]): entry for entry in entries}
    if len(set(result.order)) != len(result.order) or set(result.order) != set(by_key):
        logger.warning("插件给出的候选顺序不是原候选的重排，已忽略，保持核心顺序")
        return entries
    return [by_key[key] for key in result.order]


def format_unit_codes(units: Collection[tuple[int, int]]) -> str:
    """单元集合 → 简短编号串（如 ``S02E03`` / ``S02E01、S02E02``），供冲突提示用。"""
    ordered = sorted(units)
    labels = [f"S{season:02d}E{episode:02d}" for season, episode in ordered[:6]]
    text = "、".join(labels)
    return f"{text}…" if len(ordered) > 6 else text


def has_imported_unit_conflict(
    imported_units: Collection[tuple[int, int]],
    target_units: Collection[tuple[int, int]],
    match: IdentityMatch | None,
    *,
    retrying_new_mapping: bool = False,
) -> bool:
    """同一 info_hash 已作为别的单元入库时，判定本次投递是否跨单元冲突（issue #1394）。

    允许的合法复用：
    - 整季包/多季包在所覆盖季内补选新增单元（如调大订阅上限）；
    - 多集资源且已入库单元就在它声明的集集合内（如 S01E01-E02 已入 E01、再补 E02，
      或映射后的整季包继续补选同一块内的其余集）；
    - 映射变更后重试旧快照未决单元（``retrying_new_mapping``）。
    """
    imported = set(imported_units)
    targets = set(target_units)
    if not imported or not targets or retrying_new_mapping:
        return False
    new_units = targets - imported
    if not new_units:
        return False
    if match is None:
        return True
    if match.is_complete_series:
        return False
    if match.episodes and imported <= match.episodes:
        return False
    return not (
        not match.season_normalized
        and match.pack_seasons
        and {season for season, _ in imported} <= match.pack_seasons
        and {season for season, _ in new_units} <= match.pack_seasons
    )


async def log_imported_unit_conflict(
    repo: SubscriptionRepository,
    subscription_id: int,
    candidate: TorrentCandidate,
    covered: list[WantedItem],
    imported_units: Collection[tuple[int, int]],
    source: str,
    *,
    info_hash: str | None = None,
) -> None:
    """记一条「同一资源已作为其他单元入库」的冲突活动；按 (订阅, 站点, 种子) 去重。"""
    recent = await repo.list_activities(subscription_id, limit=200)
    for activity in recent:
        if (
            activity.type == ActivityType.MATCH_REJECTED
            and activity.payload.get("site_id") == candidate.site_id
            and activity.payload.get("torrent_id") == candidate.torrent_id
            and activity.payload.get("reason_code") == IMPORTED_UNIT_CONFLICT_CODE
        ):
            return
    reason_ref = reference(
        "subscription.matching.importedUnitConflict",
        imported=format_unit_codes(imported_units),
    )
    reason_note = reference(
        "subscription.matching.rejectNote",
        reason=reason_ref,
        site=candidate.site_id,
        title=candidate.title[:60],
    )
    rendered_note = source_render(reason_note)
    for w in covered:
        w.last_reject_reason = rendered_note
    payload: dict = {
        "site_id": candidate.site_id,
        "torrent_id": candidate.torrent_id,
        "reason_code": IMPORTED_UNIT_CONFLICT_CODE,
        "source": source,
        "units": [[w.season_number, w.episode_number] for w in covered],
        "imported_units": [[season, episode] for season, episode in sorted(imported_units)],
    }
    if info_hash:
        payload["info_hash"] = info_hash.lower()
    await repo.add_activity(
        SubscriptionActivity(
            subscription_id=subscription_id,
            wanted_item_id=covered[0].id if covered else None,
            type=ActivityType.MATCH_REJECTED,
            payload=payload,
            **stored_fields(
                "activity.subscription.candidatesRejected",
                units=units_reference(covered),
                reason=reason_note,
            ),
        )
    )


async def _log_rejection(
    repo: SubscriptionRepository,
    ctx: MediaContext,
    candidate: TorrentCandidate,
    covered: list[WantedItem],
    verdict: RuleVerdict,
    source: str,
) -> None:
    """记一条规则拒绝活动；同一 (订阅, 站点, 种子) 去重（查最近活动）。"""
    subscription_id = ctx.subscription.id
    assert subscription_id is not None
    recent = await repo.list_activities(subscription_id, limit=200)
    for activity in recent:
        if (
            activity.type == ActivityType.MATCH_REJECTED
            and activity.payload.get("site_id") == candidate.site_id
            and activity.payload.get("torrent_id") == candidate.torrent_id
            and activity.payload.get("reason_code") == verdict.reason_code
        ):
            return  # 已经解释过这个候选为什么被拒，不重复刷屏
    reason_note = reference(
        "subscription.matching.rejectNote",
        reason=verdict.reason_text,
        site=candidate.site_id,
        title=candidate.title[:60],
    )
    # 单集履历注解：最近一次被拒原因冻结在工单上，详情页里程碑链的搜索站
    # 直接读。covered 行与本 repo 同一 session，setattr 进 dirty 集、随下方
    # add_activity 的 commit 一起落库。同一种子的重复评估在上方去重 return，
    # 不会用旧闻覆盖更新的拒绝原因。
    for w in covered:
        w.last_reject_reason = source_render(reason_note)
    await repo.add_activity(
        SubscriptionActivity(
            subscription_id=subscription_id,
            wanted_item_id=covered[0].id,
            type=ActivityType.MATCH_REJECTED,
            payload={
                "site_id": candidate.site_id,
                "torrent_id": candidate.torrent_id,
                "reason_code": verdict.reason_code,
                "source": source,
                "units": [[w.season_number, w.episode_number] for w in covered],
            },
            **stored_fields(
                "activity.subscription.candidatesRejected",
                units=units_reference(covered),
                reason=reason_note,
            ),
        )
    )


def _season_unmapped(ctx: MediaContext, match: IdentityMatch) -> bool:
    """这份候选的季号**每一个**都不在该条目的季台账里吗（issue #1155）？

    判据要保守：多季包里只要有一个季号在台账里，就说明我们读得懂这份发布的
    编号，空覆盖只是"包里没有我要的集"——那属于日常情况，不该记账。只有
    全部季号都读不懂时，才值得写一条 ``season_unmapped``：站点确实把条目
    拆成 TMDB 没有的季号发布了，而映射（还）没建立起来。

    身份命中是前提（调用方已在 match 非 None 的分支里）。认不出季号的情况
    （显式集列表 + 无季号）不在此列：那种候选的季号是从台账推断出来的。
    **已完成归一的候选也不在此列**——它的季号我们读懂了，空覆盖只是
    "包里没有我要的集"。
    """
    if match.season_normalized:
        return False
    seasons = set(match.pack_seasons) | set(match.site_seasons)
    if not seasons:
        return False
    return not (seasons & _known_seasons(ctx))


def _known_seasons(ctx: MediaContext) -> set[int]:
    """条目完整的 TMDB 季列表。

    不能只看 ``ctx.identity.season_numbers``：那是本轮缺口/洗版涉及的季。只订
    了第 5 季的五季剧，站点每发一个真实存在的 S01–S04 包都会被说成"读不懂
    季号"——既刷屏，文案「本条目只有 S05」也不是事实。
    """
    return set(ctx.tmdb_seasons) | set(ctx.identity.season_numbers)


async def _log_uncovered(
    repo: SubscriptionRepository,
    ctx: MediaContext,
    candidate: TorrentCandidate,
    match: IdentityMatch,
    source: str,
) -> None:
    """记一条「读不懂这份资源的季号」的拒绝；同一 (订阅, 站点, 种子) 去重。

    与 ``_log_rejection`` 同款去重：查最近活动里同站点/同种子/同 reason_code
    的记录。``wanted_item_id`` 为 None——这种候选没有覆盖任何工单
    （``subscription_activity.wanted_item_id`` 本来就允许为空）。
    """
    subscription_id = ctx.subscription.id
    assert subscription_id is not None
    if await _already_explained(repo, subscription_id, candidate, "season_unmapped"):
        return
    seasons = sorted(set(match.pack_seasons) | set(match.site_seasons))
    await repo.add_activity(
        SubscriptionActivity(
            subscription_id=subscription_id,
            wanted_item_id=None,
            type=ActivityType.MATCH_REJECTED,
            payload={
                "site_id": candidate.site_id,
                "torrent_id": candidate.torrent_id,
                "reason_code": "season_unmapped",
                "source": source,
                "site_seasons": seasons,
                "units": [],
            },
            **stored_fields(
                "activity.subscription.seasonUnmapped",
                title=candidate.title[:60],
                site=candidate.site_id,
                seasons="、".join(f"S{n:02d}" for n in seasons),
                known="、".join(f"S{n:02d}" for n in sorted(_known_seasons(ctx) - {0})) or "—",
            ),
        )
    )


async def _log_unit_rejection(
    repo: SubscriptionRepository,
    ctx: MediaContext,
    candidate: TorrentCandidate,
    match: IdentityMatch,
    source: str,
) -> None:
    """季集号越界、多落点或文件清单不可得：拒绝并留下可解释活动。"""
    from movieclaw_matcher.seasons import (
        EPISODE_AMBIGUOUS,
        EPISODE_OUT_OF_RANGE,
        EPISODE_ZERO,
    )

    subscription_id = ctx.subscription.id
    assert subscription_id is not None and match.unit_rejection is not None
    if await _already_explained(repo, subscription_id, candidate, match.unit_rejection):
        return
    reason_key = {
        FILE_LIST_UNAVAILABLE: "activity.subscription.episodeFileListUnavailable",
        EPISODE_AMBIGUOUS: "activity.subscription.episodeBaseAmbiguous",
        EPISODE_OUT_OF_RANGE: "activity.subscription.episodeOutOfRange",
        EPISODE_ZERO: "activity.subscription.episodeZeroRejected",
    }.get(match.unit_rejection, "activity.subscription.episodeOutOfRange")
    await repo.add_activity(
        SubscriptionActivity(
            subscription_id=subscription_id,
            wanted_item_id=None,
            type=ActivityType.MATCH_REJECTED,
            payload={
                "site_id": candidate.site_id,
                "torrent_id": candidate.torrent_id,
                "reason_code": match.unit_rejection,
                "source": source,
                "site_seasons": sorted(match.site_seasons),
                "units": [],
            },
            **stored_fields(
                "activity.subscription.episodeNumberRejected",
                title=candidate.title[:60],
                site=candidate.site_id,
                reason=reference(reason_key),
            ),
        )
    )


async def _log_season_mapped(
    repo: SubscriptionRepository,
    ctx: MediaContext,
    candidate: TorrentCandidate,
    match: IdentityMatch,
    source: str,
) -> None:
    """记一条「站点第 N 季已按 TMDB 集号纳入匹配」；按 (订阅, 站点, 种子) 去重。"""
    subscription_id = ctx.subscription.id
    assert subscription_id is not None
    if await _already_explained(repo, subscription_id, candidate, "season_mapped"):
        return
    mapped = _mapped_ranges(ctx, match)
    if not mapped:
        return
    await repo.add_activity(
        SubscriptionActivity(
            subscription_id=subscription_id,
            wanted_item_id=None,
            type=ActivityType.SEASON_MAPPED,
            payload={
                "site_id": candidate.site_id,
                "torrent_id": candidate.torrent_id,
                "source": source,
                "site_seasons": sorted(set(match.site_seasons)),
                "units": [[season, episode] for season, episode in sorted(match.episodes)],
            },
            **stored_fields(
                "activity.subscription.seasonMapped",
                site=_season_list_reference(sorted(set(match.site_seasons))),
                target=mapped,
                title=candidate.title[:60],
            ),
        )
    )


def _season_list_reference(seasons: list[int]) -> dict:
    """站点季号列表 → 可翻译的嵌套列表（复用既有的「第 N 季」文案）。"""
    return {
        "message_list": [reference("media.season.title", number=number) for number in seasons],
        "separator_key": "common.list.separator",
    }


def _mapped_ranges(ctx: MediaContext, match: IdentityMatch) -> dict | str:
    """换算后的 TMDB 集区间，做成可翻译的嵌套引用（多块时用、分隔）。"""
    from movieclaw_matcher.seasons import mapping_from_json

    blocks = {
        block.site_season: block for block in mapping_from_json(ctx.item.season_mapping).blocks
    }
    parts = []
    for site_season in sorted(set(match.site_seasons)):
        block = blocks.get(site_season)
        if block is None:
            continue
        if block.start == block.end:
            parts.append(
                reference(
                    "activity.subscription.seasonRangeSingle",
                    season=block.season,
                    start=block.start,
                )
            )
        else:
            parts.append(
                reference(
                    "activity.subscription.seasonRange",
                    season=block.season,
                    start=block.start,
                    end=block.end,
                )
            )
    if not parts and match.episodes:
        by_season: dict[int, list[int]] = {}
        for season, episode in sorted(match.episodes):
            by_season.setdefault(season, []).append(episode)
        for season, episodes in by_season.items():
            start = end = episodes[0]
            for episode in [*episodes[1:], None]:
                if episode is not None and episode == end + 1:
                    end = episode
                    continue
                parts.append(
                    reference(
                        "activity.subscription.seasonRangeSingle"
                        if start == end
                        else "activity.subscription.seasonRange",
                        season=season,
                        start=start,
                        **({"end": end} if start != end else {}),
                    )
                )
                if episode is not None:
                    start = end = episode
    if not parts:
        return ""
    return {"message_list": parts, "separator_key": "common.list.separator"}


async def _already_explained(
    repo: SubscriptionRepository, subscription_id: int, candidate: TorrentCandidate, code: str
) -> bool:
    """这条候选的这个结论是否已经记过（查最近活动，避免每轮刷屏）。

    去重键是 (站点, 种子, 结论)。``season_mapped`` 走 ``SEASON_MAPPED`` 类型，
    ``season_unmapped`` 走 ``MATCH_REJECTED``——**按类型分别判定**，不靠
    payload 里 ``reason_code`` 缺省值兜底：``SEASON_MAPPED`` 本来就没有这个键，
    靠 ``.get(..., "season_mapped")`` 的默认值凑巧成立，以后谁给它补上
    ``reason_code`` 就会串到拒绝侧去。
    """
    mapped = code == "season_mapped"
    expected = ActivityType.SEASON_MAPPED if mapped else ActivityType.MATCH_REJECTED
    for activity in await repo.list_activities(subscription_id, limit=200):
        if (
            activity.type == expected
            and activity.payload.get("site_id") == candidate.site_id
            and activity.payload.get("torrent_id") == candidate.torrent_id
            and (mapped or activity.payload.get("reason_code") == code)
        ):
            return True
    return False


def units_text(rows: list[WantedItem]) -> str:
    """工单列表 → 可读单元描述（中文原文，日志用）："正片" / "S02E01" / "S02E01 等 8 集"。"""
    return source_render(units_reference(rows))


def units_reference(rows: list[WantedItem]) -> dict | str:
    first = rows[0]
    if first.season_number == 0 and first.episode_number == 0:
        return reference("media.kind.feature")
    label = f"S{first.season_number:02d}E{first.episode_number:02d}"
    if len(rows) == 1:
        return label
    return reference("activity.subscription.multipleUnits", first=label, count=len(rows))
