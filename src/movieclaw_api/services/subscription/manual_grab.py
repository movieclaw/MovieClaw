"""人工选择种子下载：把搜索结果里的一条种子直接投给指定订阅。

自动管线（被动匹配/主动搜索）之外的第三条投递路径——用户在搜索页看到了
一个合适的种子，不必再等规则组恰好放行：**手动选种即用户对规则的显式覆盖，
跳过规则过滤直接投递**。但身份匹配不跳过：种子必须能被确认为本条目、且
覆盖至少一个当前缺口或可洗版的已入库单元（规则组配了洗版目标时），否则给
可读中文错误——手动通道解决"规则太严"，不解决"下错片"。

洗版承接（quality-upgrade.md §13.8）：无缺口时手选即"人工换版本"——投递
带 ``manual`` 标记走 purpose="upgrade" 通道，入库后实测验证裁决：证明更优
则正常替换旧版，证明不了则新旧版本**共存保留**（用户显式挑的文件绝不被
系统丢弃，也不计熔断/排除清单）。

复用点（与自动管线同一套原语，不存在第二种口径）：
- attrs 优先用前端回传的搜索结果解析——它本就是搜索链路里服务端 enrich
  的现算产物，用户按它筛选后才选中这条；缺失时服务端重新推导兜底
  （title 本身就来自调用方，重算并无额外信任增益，回传反而保证"所见即所投"）；
- 身份匹配 match_identity + 覆盖展开 covered_units（发布时间上限同样生效）；
- 投递走 dispatch()（三级兜底、失败回滚、GRABBED 活动、救援巡检全部继承，
  source="手动选种" 让时间线可区分人与机器的动作）。
"""

from __future__ import annotations

import logging
from datetime import datetime

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from movieclaw_api.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
)
from movieclaw_api.i18n.stored import reference
from movieclaw_db.models import (
    LibraryFile,
    MediaItem,
    RuleSet,
    Subscription,
    SubscriptionStatus,
    WantedItem,
    WantedStatus,
    utcnow,
)
from movieclaw_enrich import enrich
from movieclaw_enrich.models import TorrentAttrs
from movieclaw_matcher import (
    MediaIdentity,
    QualitySnapshot,
    RuleSetSpec,
    RuleVerdict,
    TorrentCandidate,
    compare_ladder,
    ladder_vector,
    match_identity,
    quality_label,
)

logger = logging.getLogger("movieclaw_api.subscription_manual_grab")


async def resolve_replace_target(
    session: AsyncSession,
    subscription_id: int,
    replace_file_id: int,
    *,
    visible_libraries: set[int],
    member_id: int | None,
) -> tuple[Subscription, LibraryFile]:
    """为单文件手动换源定位（或无感按已完成态补建）所属订阅，绝不额外排队任何未请求缺口集。"""
    from movieclaw_api.services.library.routing import gather_facts
    from movieclaw_api.services.rule_sets import RuleSetService
    from movieclaw_db.repositories import SubscriptionRepository

    target_file = await session.get(LibraryFile, replace_file_id)
    if (
        target_file is None
        or target_file.state != "in_place"
        or target_file.library_id not in visible_libraries
    ):
        raise NotFoundException(message_key="errors.library.fileMissing")
    item = await session.get(MediaItem, target_file.media_item_id)
    if item is None or item.id is None or item.source != "tmdb":
        raise NotFoundException(message_key="errors.library.itemMissing")

    existing = (
        await session.get(Subscription, subscription_id)
        if subscription_id > 0
        else (
            await session.execute(
                select(Subscription).where(Subscription.media_item_id == item.id)
            )
        ).scalar_one_or_none()
    )
    if existing is not None:
        if existing.media_item_id != item.id:
            raise BadRequestException(message_key="errors.library.fileMissing")
        if member_id is not None and existing.created_by_member_id != member_id:
            raise ForbiddenException(message_key="errors.subscription.editPermission")
        return existing, target_file

    facts = await gather_facts(session, item)
    pick = await RuleSetService(session).pick(item.kind, facts)
    repo = SubscriptionRepository(session)
    created = await repo.save(
        Subscription(
            media_item_id=item.id,
            kind=item.kind,
            selected_seasons=[target_file.season_number] if item.kind == "tv" else [],
            follow_future=False,
            rule_set_id=pick.rule_set.id,
            selection_mode="rules",
            library_id=target_file.library_id,
            status=SubscriptionStatus.COMPLETED,
            created_by_member_id=member_id,
        )
    )
    return created, target_file


async def grab_manual(
    session: AsyncSession,
    subscription_id: int,
    *,
    site_id: str,
    torrent_id: str,
    title: str,
    subtitle: str = "",
    category: str | None = None,
    attrs: dict | None = None,
    download_url: str | None = None,
    size_bytes: int | None = None,
    seeders: int | None = None,
    is_free: bool | None = None,
    hit_and_run: bool | None = None,
    imdb_id: str | None = None,
    douban_id: str | None = None,
    publish_time: datetime | None = None,
    actor_member_id: int | None = None,
    replace_file_id: int | None = None,
) -> list[WantedItem]:
    """把一条种子手动投给订阅，返回它满足的工单列表。

    ``actor_member_id``：点下载的人（超管为 0）。「开始下载」不推给他自己——是他刚点的。

    交互式搜索的结果现算现返、不落种子索引，因此种子字段由前端原样回传
    （与 dl.submit 拿 download_url 的信任模型一致——调用方本就是管理员）。
    """
    from movieclaw_api.services.subscription.dispatch import dispatch
    from movieclaw_api.services.subscription.matching import (
        covered_units,
        episode_ranges_of,
        load_season_titles,
        publish_calendar_date,
        season_blocks_of,
    )
    from movieclaw_api.services.subscription.unit_recheck import recheck_file_units

    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFoundException(
            message_key="errors.subscription.missing", params={"id": subscription_id}
        )
    if subscription.status == SubscriptionStatus.PAUSED and replace_file_id is None:
        raise BadRequestException(message_key="errors.subscription.manualGrabPaused")
    item = await session.get(MediaItem, subscription.media_item_id)
    assert item is not None  # 外键保证

    spec: RuleSetSpec | None = None
    rule_set = (
        await session.get(RuleSet, subscription.rule_set_id) if subscription.rule_set_id else None
    )
    if rule_set is not None:
        try:
            spec = RuleSetSpec.model_validate(rule_set.spec or {})
        except ValueError:
            spec = None
    if subscription.selection_mode == "smart":
        from movieclaw_api.services.subscription.smart_profiles import read_policy

        spec = read_policy(subscription)
        if spec is None:
            raise BadRequestException(message_key="errors.subscription.smartSnapshotInvalid")

    open_wanted: dict[tuple[int, int], WantedItem] = {}
    upgrade_pool: dict[tuple[int, int], WantedItem] = {}
    if replace_file_id is not None:
        from movieclaw_api.services.subscription.upgrade import fill_snapshots
        from movieclaw_db.models import MediaEpisode

        target_file = await session.get(LibraryFile, replace_file_id)
        if (
            target_file is None
            or target_file.state != "in_place"
            or target_file.media_item_id != subscription.media_item_id
        ):
            raise NotFoundException(message_key="errors.library.fileMissing")
        unit = (target_file.season_number, target_file.episode_number)
        ep_air_date = (
            await session.execute(
                select(MediaEpisode.air_date).where(
                    MediaEpisode.media_item_id == subscription.media_item_id,
                    MediaEpisode.season_number == unit[0],
                    MediaEpisode.episode_number == unit[1],
                )
            )
        ).scalar_one_or_none()
        target_wanted = (
            await session.execute(
                select(WantedItem).where(
                    WantedItem.subscription_id == subscription_id,
                    WantedItem.season_number == unit[0],
                    WantedItem.episode_number == unit[1],
                )
            )
        ).scalar_one_or_none()
        now = utcnow()
        if target_wanted is None:
            target_wanted = WantedItem(
                subscription_id=subscription_id,
                media_item_id=subscription.media_item_id,
                season_number=unit[0],
                episode_number=unit[1],
                status=WantedStatus.IMPORTED,
                in_scope=True,
                air_date=ep_air_date,
                imported_at=target_file.created_at or now,
            )
            session.add(target_wanted)
            await session.flush()
        else:
            target_wanted.in_scope = True
            if target_wanted.air_date is None and ep_air_date is not None:
                target_wanted.air_date = ep_air_date
            if target_wanted.status != WantedStatus.IMPORTED:
                target_wanted.status = WantedStatus.IMPORTED
                target_wanted.imported_at = (
                    target_wanted.imported_at or target_file.created_at or now
                )
        await fill_snapshots(session, subscription.media_item_id, [target_wanted])
        await session.commit()
        upgrade_pool = {unit: target_wanted}
    else:
        open_wanted = {
            (w.season_number, w.episode_number): w
            for w in (
                await session.execute(
                    select(WantedItem).where(
                        WantedItem.subscription_id == subscription_id,
                        WantedItem.status == WantedStatus.WANTED,
                        WantedItem.in_scope.is_(True),  # type: ignore[attr-defined]
                    )
                )
            )
            .scalars()
            .all()
        }
        if spec is not None and spec.upgrade_source is not None:
            upgrade_pool = {
                (w.season_number, w.episode_number): w
                for w in (
                    await session.execute(
                        select(WantedItem).where(
                            WantedItem.subscription_id == subscription_id,
                            WantedItem.status == WantedStatus.IMPORTED,
                            WantedItem.in_scope.is_(True),  # type: ignore[attr-defined]
                        )
                    )
                )
                .scalars()
                .all()
            }
    # TMDB 少录集数时手选新集也会撞到这里（issue #640）：告诉用户出路
    floor_tip = reference("subscription.manual.episodeFloorHint") if item.kind == "tv" else ""
    if not open_wanted and not upgrade_pool:
        if spec is None or spec.upgrade_source is None:
            raise BadRequestException(
                message_key="errors.subscription.noGapsUpgradeHint",
                params={"title": item.title, "hint": floor_tip},
            )
        raise BadRequestException(
            message_key="errors.subscription.noReplaceableUnits",
            params={"title": item.title, "hint": floor_tip},
        )

    # attrs 是前端原样回传的解析结果：结构不合法（陈旧客户端/字段漂移）不算
    # 致命错误，退回服务端 enrich 重新推导兜底，别把 500 甩给用户
    parsed_attrs: TorrentAttrs | None = None
    if attrs:
        try:
            parsed_attrs = TorrentAttrs.model_validate(attrs)
        except ValidationError:
            logger.warning(
                "手动选种回传的种子属性无法解析，改用服务端重新推导：site=%s torrent=%s",
                site_id,
                torrent_id,
            )
    if parsed_attrs is None:
        parsed_attrs = enrich(title, subtitle, category)

    candidate = TorrentCandidate(
        site_id=site_id,
        torrent_id=torrent_id,
        title=title,
        subtitle=subtitle,
        attrs=parsed_attrs,
        imdb_id=imdb_id,
        douban_id=douban_id,
        size_bytes=size_bytes,
        seeders=seeders,
        is_free=is_free,
        hit_and_run=hit_and_run,
        download_url=download_url,
        publish_time=publish_time,
    )
    if subscription.selection_mode == "smart" and replace_file_id is None:
        from movieclaw_matcher.smart import eligible

        if not eligible(candidate, spec):
            raise BadRequestException(message_key="errors.subscription.belowSmartMinimum")
    identity = MediaIdentity(
        kind=item.kind,
        year=item.year,
        aliases=tuple(item.aliases),
        imdb_id=item.imdb_id,
        douban_id=item.douban_id,
        season_numbers=tuple(sorted({s for s, _ in open_wanted} | {s for s, _ in upgrade_pool})),
        season_titles=await load_season_titles(session, subscription.media_item_id),
        # 站点季号映射（issue #1155）：少了它，手动投 S02 包会报 unitsNotCovered
        season_blocks=season_blocks_of(item),
        episode_ranges=episode_ranges_of(item),
    )
    match = match_identity(candidate, identity)
    if match is not None:
        match = await recheck_file_units(session, candidate, identity, match)
    if match is None:
        raise BadRequestException(
            message_key="errors.subscription.identityUnconfirmed",
            params={
                "release": title[:60],
                "title": item.title,
                "year": reference("units.year.parenthesized", year=item.year) if item.year else "",
            },
        )

    published = publish_calendar_date(publish_time)
    covered = covered_units(match, open_wanted, published=published)
    upgrade_covered = covered_units(match, upgrade_pool, published=published)
    if replace_file_id is not None and not upgrade_covered and len(upgrade_pool) == 1:
        (rep_season, rep_ep), rep_wanted = next(iter(upgrade_pool.items()))
        within_declared = not (
            match.declared_total and match.declared_total > 0 and rep_ep > match.declared_total
        )
        if (
            rep_wanted.air_date is None
            and within_declared
            and (
                rep_season in match.pack_seasons
                or (match.is_complete_series and not (rep_season == 0 and rep_ep > 0))
            )
        ):
            upgrade_covered = [rep_wanted]
    if not covered and not upgrade_covered:
        targets = sorted(open_wanted) + sorted(upgrade_pool)
        target_text = {
            "message_list": [
                reference("media.kind.feature") if s == 0 and e == 0 else f"S{s:02d}E{e:02d}"
                for s, e in targets[:8]
            ],
            "separator_key": "common.list.separator",
        }
        raise BadRequestException(
            message_key="errors.subscription.unitsNotCovered",
            params={
                "match": _match_text(match),
                "targets": target_text,
                "ellipsis": "…" if len(targets) > 8 else "",
                "hint": floor_tip,
            },
        )
    upgrade_labels: tuple[str, str] | None = None
    upgrade_relation: str | None = None
    strictly_upgraded: list[WantedItem] = []
    if upgrade_covered:
        upgrade_relation, strictly_upgraded, label_baseline = _classify_manual_upgrade(
            parsed_attrs, upgrade_covered, spec
        )
        upgrade_labels = (
            quality_label(
                QualitySnapshot.model_validate(label_baseline.quality or {}), spec
            ),
            quality_label(parsed_attrs, spec),
        )

    # 手动选种 = 用户显式覆盖规则组：verdict 直接放行（score=0 只进活动 payload）
    from movieclaw_api.services.subscription.file_selection import UnsatisfiableSelection

    try:
        done = await dispatch(
            session,
            subscription=subscription,
            item=item,
            wanted_rows=covered,
            candidate=candidate,
            verdict=RuleVerdict(accepted=True, score=0),
            # i18n-ignore: audit source label for logs and activity payload
            source="手动选种",
            upgrade_rows=upgrade_covered,
            upgrade_labels=upgrade_labels,
            upgrade_relation=upgrade_relation,
            upgraded_rows=strictly_upgraded if upgrade_relation == "partial" else None,
            manual=True,
            match=match,
            actor_member_id=actor_member_id,
            replace_file_id=replace_file_id,
            raise_unsatisfiable=True,
        )
    except UnsatisfiableSelection as exc:
        raise BadRequestException(
            message_key=exc.ref["message_key"],
            params=exc.ref.get("params"),
        ) from exc
    if not done:
        raise ConflictException(message_key="errors.subscription.alreadySubmitted")
    return covered + upgrade_covered


def _compare_manual_candidate(
    parsed_attrs: TorrentAttrs, wanted: WantedItem, spec: object
) -> int | None:
    """按订阅生效的品质比较口径，判断手动选种候选相对于该单元当前基线的关系。

    返回：``1`` 严格更高，``0`` 同档，``-1`` 低于当前，``None`` 不可比/无法证明更高。
    """
    from movieclaw_matcher.smart import SmartPolicy, is_upgrade, quality_vector

    snapshot = QualitySnapshot.model_validate(wanted.quality or {})
    if isinstance(spec, SmartPolicy):
        if is_upgrade(parsed_attrs, snapshot, spec):
            return 1
        new, old = quality_vector(parsed_attrs), quality_vector(snapshot)
        if any(v is None for v in (*new, *old)):
            return None
        if new == old:
            return 0
        if all(a <= b for a, b in zip(new, old, strict=True)):
            return -1
        return None
    if isinstance(spec, RuleSetSpec):
        return compare_ladder(ladder_vector(parsed_attrs, spec), ladder_vector(snapshot, spec))
    return None


def _classify_manual_upgrade(
    parsed_attrs: TorrentAttrs,
    upgrade_covered: list[WantedItem],
    spec: object,
) -> tuple[str | None, list[WantedItem], WantedItem]:
    """把手动选种覆盖的已入库单元按「是否严格高于当前」分类。

    返回 ``(relation, strictly_upgraded, label_baseline)``：
    - ``relation is None``：覆盖的所有单元均严格高于当前，可按正常洗版动态播报；
    - ``relation == "partial"``：仅部分单元高于当前，其余同档/更低/不可比；
    - ``relation in {"same", "lower", "notHigher", "unknown"}``：没有任何单元
      可证明高于当前，不得误报「发现更高版本」。
    """
    comparisons = [
        (wanted, _compare_manual_candidate(parsed_attrs, wanted, spec))
        for wanted in upgrade_covered
    ]
    strictly_upgraded = [wanted for wanted, rel in comparisons if rel == 1]
    if len(strictly_upgraded) == len(upgrade_covered):
        return None, strictly_upgraded, strictly_upgraded[0]
    if strictly_upgraded:
        return "partial", strictly_upgraded, strictly_upgraded[0]
    rels = {rel for _, rel in comparisons}
    if rels == {0}:
        relation = "same"
    elif rels == {-1}:
        relation = "lower"
    elif rels <= {0, -1}:
        relation = "notHigher"
    else:
        relation = "unknown"
    return relation, [], upgrade_covered[0]


def _match_text(match) -> dict:  # noqa: ANN001 -- IdentityMatch
    if match.is_complete_series:
        return reference("subscription.manual.completeSeries")
    parts = [f"S{s:02d}E{e:02d}" for s, e in sorted(match.episodes)]
    parts.extend(
        reference("subscription.manual.seasonPack", number=s) for s in sorted(match.pack_seasons)
    )
    return (
        {"message_list": parts, "separator_key": "common.list.separator"}
        if parts
        else reference("subscription.manual.unknownUnits")
    )
