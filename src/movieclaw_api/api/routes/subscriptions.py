from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from movieclaw_api.api.deps import (
    require_admin,
    require_direct_download_capability,
    require_login,
    require_subscribe_capability,
)
from movieclaw_api.exceptions import (
    AppException,
    BadRequestException,
    ForbiddenException,
    NotFoundException,
    UpstreamServiceException,
)
from movieclaw_api.i18n import t
from movieclaw_api.i18n.labels import language_name
from movieclaw_api.i18n.stored import reference, render_value
from movieclaw_api.schemas.response import ApiResponse, ok
from movieclaw_api.schemas.subscription import (
    ActivityView,
    DispatchPreviewView,
    DoubanEpisodesView,
    DownloadUnitView,
    EpisodeCapSpec,
    EpisodeHintDismissPayload,
    EpisodeHintView,
    EpisodeSeasonView,
    EpisodeWindowView,
    GrabPayload,
    GrabResultView,
    MediaBrief,
    PipelineHealthView,
    PrepareView,
    RecentArrivalUnitView,
    RecentArrivalView,
    ResolveCandidateView,
    RetainedTorrentView,
    SearchNowView,
    SeasonCleanupPayload,
    SeasonOverview,
    SmartDefaultsPayload,
    SmartDefaultsView,
    SmartHabitView,
    SmartLanguageOptionView,
    SmartLanguageView,
    SmartMemoryPatch,
    SmartMemoryView,
    SmartPlanView,
    SmartQuestionView,
    SmartScopeOptionView,
    SmartSubtitleView,
    SubscriptionCreatePayload,
    SubscriptionCreateView,
    SubscriptionDeleteView,
    SubscriptionDetailView,
    SubscriptionDownloadView,
    SubscriptionFollowFuturePayload,
    SubscriptionRemovalPreviewView,
    SubscriptionTargetPreviewPayload,
    SubscriptionTrackingState,
    SubscriptionTrackingStatePayload,
    SubscriptionUpdatePayload,
    SubscriptionView,
    TodayArrivalView,
    UpgradeRunPayload,
    UpgradeRunView,
)
from movieclaw_api.services.auth import Principal
from movieclaw_api.services.library.access import visible_library_ids
from movieclaw_api.services.library.recycle import DEFAULT_RETENTION
from movieclaw_api.services.media_discover import get_tmdb_client
from movieclaw_api.services.media_library import MediaLibraryService
from movieclaw_api.services.subscription import (
    SubscriptionService,
    forecast_refresh_pending,
    recent_arrivals,
)
from movieclaw_api.services.subscription.episode_cap import (
    EpisodeCap,
    airing_season,
    caps_of,
    season_episode_max_many,
    windows_of,
)
from movieclaw_api.services.subscription.episode_floor import (
    floors_of,
    pending_hints,
    refresh_douban_evidence_soon,
    season_episode_max,
    set_douban_ref,
    tracks_season,
)
from movieclaw_api.services.subscription.smart_memory import SmartChoice
from movieclaw_api.services.subscription.smart_presentation import (
    selection_presentation,
    smart_presentation,
)
from movieclaw_api.services.subscription.smart_profiles import save_profile
from movieclaw_api.services.title_discovery import (
    get_title_discovery_service,
    parse_title_ref,
)
from movieclaw_api.services.tmdb_images import local_media_files
from movieclaw_db.engine import get_session
from movieclaw_db.models import MediaItem, SmartProfile, Subscription, WantedItem
from movieclaw_db.repositories import LibraryFileRepository, MediaItemRepository
from movieclaw_matcher.smart import SmartPreferences
from movieclaw_media import DoubanError, TmdbError
from movieclaw_media.library import ResolveStatus
from movieclaw_media.models import MediaKind, MediaSource

router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])
logger = logging.getLogger("movieclaw_api.routes.subscriptions")


class SmartProfilePayload(BaseModel):
    revision: int = Field(ge=0)
    preferences: SmartPreferences


@router.get("/smart-profiles/{kind}", operation_id="subscriptions.get-smart-profile")
async def get_smart_profile(
    kind: Literal["movie", "tv"], session: AsyncSession = Depends(get_session)
):
    row = await session.get(SmartProfile, kind)
    return ok(
        {
            "kind": kind,
            "revision": row.revision if row else 0,
            "preferences": row.preferences if row else None,
        }
    )


@router.put(
    "/smart-profiles/{kind}",
    dependencies=[Depends(require_admin)],
    operation_id="subscriptions.save-smart-profile",
)
async def put_smart_profile(
    kind: Literal["movie", "tv"],
    payload: SmartProfilePayload,
    session: AsyncSession = Depends(get_session),
):
    row = await save_profile(session, kind, payload.preferences, payload.revision)
    return ok({"kind": kind, "revision": row.revision, "preferences": row.preferences})


def _wait_reference(seconds: int) -> dict:
    if seconds == 0:
        return reference("subscription.smart.asap")
    if seconds % 86400 == 0:
        return reference("subscription.smart.waitDays", count=seconds // 86400)
    return reference("subscription.smart.waitHours", count=seconds // 3600)


async def _smart_plan_view(
    session: AsyncSession, item: MediaItem, *, is_admin: bool
) -> SmartPlanView:
    from movieclaw_api.services.subscription.smart_memory import plan_for

    plan = await plan_for(session, item)
    resolved, prefs = plan.resolved, plan.prefs
    if resolved is None or prefs is None or plan.profile is None:
        return SmartPlanView(
            configured=False, memory_revision=plan.memory.revision, can_edit=is_admin
        )
    language = resolved.subtitle_language
    rendered = smart_presentation(resolved)
    wait = reference(
        "subscription.smart.waitPlan",
        wait=_wait_reference(prefs.wait_seconds),
        upgrade="yes" if prefs.allow_upgrade else "no",
        strict="yes" if prefs.strict_resolution else "no",
        resolution="4K" if resolved.resolution == "2160p" else "1080p",
    )
    return SmartPlanView(
        configured=True,
        allow_upgrade=prefs.allow_upgrade,
        profile_revision=plan.profile.revision,
        memory_revision=plan.memory.revision,
        resolution=resolved.resolution,
        source=resolved.source,
        quality_label=rendered["quality_label"],
        quality_note=rendered["quality_note"],
        quality_shadow=rendered["quality_shadow"],
        wait_label=render_value(wait),
        subtitle_language=language,
        subtitle_language_label=language_name(language) if language else None,
        subtitle_understood=None if language is None else not resolved.watchable_languages,
        subtitle_line=rendered["subtitle_line"],
        question=SmartQuestionView(**rendered["question"])
        if resolved.question and is_admin
        else None,
        subtitle_edit_question=SmartQuestionView(
            language=language,
            prompt=t("subscription.smart.editLanguageQuestion", language=language_name(language)),
            subtitles_label=t(
                "subscription.smart.requireSubtitles",
                acceptable=t("media.language.or").join(
                    language_name(code) for code in resolved.watchable_languages
                ),
            )
            if resolved.watchable_languages
            else t("subscription.smart.genericRequireSubtitles"),
            understood_label=t(
                "subscription.smart.understoodAnswer", language=language_name(language)
            ),
        )
        if language and is_admin
        else None,
        scope_options=[SmartScopeOptionView(**o) for o in rendered["scope_options"]],
        can_edit=is_admin,
    )


@router.get(
    "/smart-defaults",
    response_model=ApiResponse[SmartDefaultsView],
    dependencies=[Depends(require_admin)],
    operation_id="subscriptions.get-smart-defaults",
)
async def get_smart_defaults(session: AsyncSession = Depends(get_session)):
    """智能设置（一套）：画质、洗版、最低要求共用，等待时间电影和剧集各一个。"""
    movie = await session.get(SmartProfile, "movie")
    tv = await session.get(SmartProfile, "tv")
    base = (movie or tv).preferences if (movie or tv) else {}
    shared = SmartPreferences.model_validate(base) if base else SmartPreferences()
    return ok(
        SmartDefaultsView(
            configured=movie is not None and tv is not None,
            movie_revision=movie.revision if movie else 0,
            tv_revision=tv.revision if tv else 0,
            resolution=shared.resolution,
            source=shared.source,
            allow_upgrade=shared.allow_upgrade,
            strict_resolution=shared.strict_resolution,
            movie_wait_seconds=movie.preferences["wait_seconds"] if movie else 86400,
            tv_wait_seconds=tv.preferences["wait_seconds"] if tv else 10800,
        )
    )


@router.put(
    "/smart-defaults",
    response_model=ApiResponse[SmartDefaultsView],
    dependencies=[Depends(require_admin)],
    operation_id="subscriptions.save-smart-defaults",
)
async def put_smart_defaults(
    payload: SmartDefaultsPayload, session: AsyncSession = Depends(get_session)
):
    from movieclaw_api.services.subscription.smart_profiles import save_defaults

    shared = SmartPreferences(
        resolution=payload.resolution,
        source=payload.source,
        allow_upgrade=payload.allow_upgrade,
        strict_resolution=payload.strict_resolution,
        wait_seconds=payload.movie_wait_seconds,
    )
    await save_defaults(
        session,
        shared,
        movie_wait_seconds=payload.movie_wait_seconds,
        tv_wait_seconds=payload.tv_wait_seconds,
        movie_revision=payload.movie_revision,
        tv_revision=payload.tv_revision,
    )
    return await get_smart_defaults(session)


async def _memory_view(session: AsyncSession) -> SmartMemoryView:
    from movieclaw_api.services.subscription.smart_memory import load_memory
    from movieclaw_matcher.smart_memory import (
        COMMON_LANGUAGES,
        DEFAULT_UNDERSTOOD,
        quality_reference,
    )

    memory = await load_memory(session)
    understood = [a for a in memory.languages if a.understood and a.key != DEFAULT_UNDERSTOOD]
    keys = {DEFAULT_UNDERSTOOD, *(a.key for a in understood)}

    def habit_quality(h) -> str:
        if h.resolution and h.source:
            return render_value(quality_reference(h.resolution, h.source))
        return {
            "2160p": "4K",
            "1080p": "1080p",
            "web-dl": "WEB-DL",
            "blu-ray": t("subscription.smart.bluray"),
            "remux": "Remux",
        }[h.resolution or h.source]

    return SmartMemoryView(
        revision=memory.revision,
        languages=[
            SmartLanguageView(
                key=DEFAULT_UNDERSTOOD, label=language_name(DEFAULT_UNDERSTOOD), removable=False
            ),
            *(
                SmartLanguageView(
                    key=a.key, label=language_name(a.key), source_title=a.source_title
                )
                for a in sorted(understood, key=lambda a: a.at.timestamp() if a.at else 0.0)
            ),
        ],
        addable_languages=[
            SmartLanguageOptionView(key=k, label=language_name(k))
            for k in COMMON_LANGUAGES
            if k not in keys
        ],
        habits=[
            SmartHabitView(
                key=h.key,
                label=render_value(h.label_message),
                quality_label=habit_quality(h),
                source_title=h.source_title,
            )
            for h in memory.habits
            if h.resolution or h.source
        ],
    )


@router.get(
    "/smart-memory",
    response_model=ApiResponse[SmartMemoryView],
    dependencies=[Depends(require_admin)],
    operation_id="subscriptions.get-smart-memory",
)
async def get_smart_memory(session: AsyncSession = Depends(get_session)):
    """智能订阅记住的东西：看得懂的语言、按地区/平台/类型的画质习惯。"""
    return ok(await _memory_view(session))


@router.patch(
    "/smart-memory",
    response_model=ApiResponse[SmartMemoryView],
    dependencies=[Depends(require_admin)],
    operation_id="subscriptions.update-smart-memory",
)
async def patch_smart_memory(
    payload: SmartMemoryPatch, session: AsyncSession = Depends(get_session)
):
    """设一种语言看不看得懂，或删一条画质习惯。新订阅和还在等的订阅立即按新的来。"""
    from movieclaw_api.services.subscription.smart_memory import (
        apply_to_subscriptions,
        load_memory,
        store_memory,
    )
    from movieclaw_api.services.subscription.smart_profiles import conflict
    from movieclaw_db.models.base import utcnow
    from movieclaw_matcher.smart_memory import DEFAULT_UNDERSTOOD, LANGUAGE_LABELS

    memory = await load_memory(session)
    if payload.revision != memory.revision:
        raise conflict()
    if payload.language is not None:
        key = payload.language.casefold()
        if key == DEFAULT_UNDERSTOOD:
            raise BadRequestException(message_key="errors.subscription.chineseRequired")
        if key not in LANGUAGE_LABELS:
            raise BadRequestException(message_key="errors.subscription.languageUnsupported")
        current = next((a for a in memory.languages if a.key == key), None)
        updated = memory.with_language(
            key,
            bool(payload.understood),
            source_title=current.source_title if current else None,
            at=utcnow(),
        )
    else:
        if not any(h.key == payload.remove_habit for h in memory.habits):
            raise NotFoundException(message_key="errors.subscription.habitMissing")
        updated = memory.without_habit(payload.remove_habit)
    await store_memory(session, updated, memory.revision)
    await apply_to_subscriptions(session)
    await session.commit()
    return ok(await _memory_view(session))


class SmartWaitPayload(BaseModel):
    version: int = Field(ge=0)
    extend_seconds: int = Field(default=0, ge=0, le=259200)
    candidate_key: str | None = Field(default=None, max_length=256)


@router.post(
    "/{subscription_id}/wanted/{wanted_id}/smart-wait",
    operation_id="subscriptions.update-smart-wait",
)
async def update_smart_wait(
    subscription_id: int,
    wanted_id: int,
    payload: SmartWaitPayload,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(require_subscribe_capability),
    session: AsyncSession = Depends(get_session),
):
    await _service(session).assert_can_manage(
        subscription_id, None if principal.is_admin else principal.member_id
    )
    row = await session.get(WantedItem, wanted_id)
    if row is None or row.subscription_id != subscription_id:
        raise NotFoundException(message_key="errors.subscription.episodeMissing")
    if bool(payload.extend_seconds) == bool(payload.candidate_key):
        raise BadRequestException(message_key="errors.subscription.waitActionRequired")
    from movieclaw_api.services.subscription.smart_selection import change_wait

    result = await change_wait(
        session,
        wanted_id,
        payload.version,
        extend_seconds=payload.extend_seconds,
        immediate_candidate=payload.candidate_key,
    )
    if payload.candidate_key:
        from movieclaw_api.services.subscription.smart_scheduler import evaluate_requested

        background_tasks.add_task(evaluate_requested, subscription_id)
    result["selection_state"] = selection_presentation(
        result["selection_state"], row.selection_messages
    )
    return ok(result)


# 权限分层（docs/design/member-management.md §2.2/§3.2）：
# - 读（列表/详情/时间线）：登录即可（路由器挂载时已注入 require_login）；
# - 写（发起/修改/追踪状态/退出/立即搜索）：路由级挂成员订阅能力开关；
# - 运维（投递预检/链路体检/下载明细/手动选种）：暴露落盘路径、种子与
#   下载器细节，路由级挂 require_admin。


# 媒体库文件删除后的回收站保留天数：机制值在 library.recycle 里，接口只是
# 把它如实告诉用户（"7 天内可恢复"），不另立第二个真相
RECYCLE_RETENTION_DAYS = int(DEFAULT_RETENTION.total_seconds() // 86400)


def _service(session: AsyncSession) -> SubscriptionService:
    library = MediaLibraryService(session, get_tmdb_client())
    return SubscriptionService(session, library)


def _job_origin(client_name: object) -> str:
    """从统一客户端头识别 Web/CLI；直接调用路由的测试对象安全退回 Web。"""
    if isinstance(client_name, str) and client_name.lower() in {"web", "cli", "agent", "plugin"}:
        return client_name.lower()
    return "web"


async def _detail_view(
    session: AsyncSession,
    sub: Subscription,
    item: MediaItem,
    wanted: list[WantedItem],
    resource_timings: dict[tuple[int, int], dict[str, object]],
    rule_spec: object | None = None,
    *,
    can_manage: bool = True,
) -> SubscriptionDetailView:
    """组装订阅详情，并标注预测是否还在后台刷新。

    订阅创建/调整/恢复后预测刷新挪到了后台（见 release_forecast.refresh_release_forecasts_soon），
    这几秒里返回的预测可能是旧值或空值；带上 forecast_pending，调用方就知道该稍后重取。
    ``can_manage`` 只有读详情与创建两处需要算（可能是只关注的成员）；调整类接口
    已经过发起人校验，走到组装这一步必然可管理。
    """
    files = (await local_media_files(session, [item.id])).get(item.id or -1)
    view = SubscriptionDetailView.from_detail(
        sub, item, wanted, resource_timings, rule_spec, media_files=files
    )
    view.forecast_pending = forecast_refresh_pending(view.media.media_item_id)
    view.can_manage = can_manage
    if sub.kind == MediaKind.TV.value and item.id is not None:
        # 集数下限与提示（issue #640）：编辑器要看每季 TMDB 录了几集，
        # 占位集（超出 TMDB 的）在追踪明细里如实标出
        known_max = await season_episode_max(session, item.id)
        floors = floors_of(sub)
        caps = caps_of(sub)

        def _season_view(season: int) -> EpisodeSeasonView:
            window = caps.get(season)
            return EpisodeSeasonView(
                season_number=season,
                tmdb_count=known_max.get(season, 0),
                floor=floors.get(season),
                window=None
                if window is None
                else EpisodeCapSpec(start=window.start, end=window.end),
            )

        view.episode_seasons = [
            _season_view(season)
            for season in sorted(set(known_max) | set(floors))
            if season != 0 and tracks_season(sub, season)
        ]
        aired = (
            (await MediaItemRepository(session).aired_counts_by_season_many([item.id])).get(
                item.id, {}
            )
            if sub.episode_caps
            else {}
        )
        view.episode_windows = _window_views(sub, known_max, airing_season(item.status, aired))
        view.episode_hints = [
            EpisodeHintView(
                season_number=hint.season_number,
                tmdb_count=hint.known_count,
                floor=hint.floor,
                suggested=hint.suggested,
                site_episode=hint.site_episode,
                site_title=hint.site_title,
                douban_count=hint.douban_count,
            )
            for hint in pending_hints(sub, known_max)
        ]
        for row in view.wanted:
            row.provisional = row.episode_number > known_max.get(row.season_number, 0)
    if sub.selection_mode == "smart":
        from movieclaw_api.services.subscription.smart_profiles import read_policy

        policy = read_policy(sub)
        view.smart_status = "invalid_policy" if policy is None else "active"
        if policy is None:
            view.smart_policy = None
        else:
            from movieclaw_api.services.subscription.smart_memory import resolve_subscription

            solved = await resolve_subscription(session, sub)
            if solved is not None:
                resolved, _policy = solved
                rendered = smart_presentation(resolved)
                view.smart_quality_note = rendered["quality_note"]
                if resolved.subtitle_language and resolved.subtitle_line:
                    view.smart_subtitle = SmartSubtitleView(
                        language=resolved.subtitle_language,
                        language_label=language_name(resolved.subtitle_language),
                        line=rendered["subtitle_line"],
                        understood=not resolved.watchable_languages,
                    )
    return view


def _cap_windows(
    payload_caps: dict[int, EpisodeCapSpec] | None,
) -> dict[int, EpisodeCap] | None:
    """接口载荷的窗口 {季号: EpisodeCapSpec} 转成服务层的 {季号: EpisodeCap}。

    None 原样返回（=「不传，不变」），``{}`` 原样返回（=「清除」）。
    """
    if payload_caps is None:
        return None
    return {season: EpisodeCap(spec.start, spec.end) for season, spec in payload_caps.items()}


def _window_views(
    sub: Subscription, known_max: dict[int, int], airing: int | None
) -> list[EpisodeWindowView] | None:
    """被订阅上限截断的季；没有被截断的季返回 None（与「没设上限」同一形态）。

    ``airing`` 是在播的那一季（``airing_season``），标在窗口上供客户端选读法。
    """
    windows = windows_of(sub, known_max)
    return [
        EpisodeWindowView(
            season_number=w.season_number,
            start=w.start,
            end=w.end,
            total=w.total,
            airing=w.season_number == airing,
        )
        for w in windows
    ] or None


def _can_manage(principal: Principal, sub: Subscription) -> bool:
    """与 ``SubscriptionService.assert_can_manage`` 同一口径：超管侧主体或发起人。

    下发给前端只为隐藏点了也会被拒的按钮（member-permissions-v2.md §3.7），
    授权判定仍以各写接口的服务端校验为准。
    """
    return principal.is_admin or sub.created_by_member_id == principal.member_id


async def _prepare_resolved_target(
    *,
    kind: MediaKind,
    tmdb_id: int,
    douban_id: str | None,
    service: SubscriptionService,
    session: AsyncSession,
    suggested_season: int | None = None,
    is_admin: bool = False,
) -> PrepareView:
    """把已消歧的目标投影成订阅表单需要的季集、库存与现有订阅状态。"""
    item, seasons, existing = await service.prepare(kind, tmdb_id, douban_id=douban_id)

    assert item.id is not None
    douban_episodes = (
        await _douban_episodes(session, item.id, douban_id, seasons, suggested_season)
        if douban_id is not None and kind is MediaKind.TV
        else None
    )
    owned = await LibraryFileRepository(session).owned_units(item.id)
    aired_units = await MediaItemRepository(session).aired_units_many(
        [item.id], include_specials=True
    )
    aired_by_season: dict[int, int] = {}
    for season_number, _episode in aired_units.get(item.id, set()):
        aired_by_season[season_number] = aired_by_season.get(season_number, 0) + 1
    return PrepareView(
        status="ready",
        smart=await _smart_plan_view(session, item, is_admin=is_admin),
        media=MediaBrief.from_model(
            item, (await local_media_files(session, [item.id])).get(item.id)
        ),
        seasons=[
            SeasonOverview.from_row(
                row,
                aired_count=aired_by_season.get(row.season_number, 0),
                owned_count=sum(1 for season, _episode in owned if season == row.season_number),
            )
            for row in seasons
        ],
        existing_subscription_id=existing.id if existing else None,
        movie_owned=kind == MediaKind.MOVIE and (0, 0) in owned,
        # 只有确实存在于台账的季才提交给前端预勾选，避免收敛结果与季表不同步时
        # 弹层勾中一个渲染不出来的季
        suggested_seasons=(
            [suggested_season]
            if suggested_season is not None
            and any(row.season_number == suggested_season for row in seasons)
            else []
        ),
        douban_episodes=douban_episodes,
    )


def _douban_season(seasons: list, suggested_season: int | None) -> int | None:
    """豆瓣条目对应的 TMDB 季：收敛给出的季，或单季剧的唯一正季；多季剧对不上就不比。"""
    numbers = {row.season_number for row in seasons}
    if suggested_season is not None and suggested_season in numbers:
        return suggested_season
    regular = [n for n in numbers if n != 0]
    return regular[0] if len(regular) == 1 else None


async def _douban_episodes(
    session: AsyncSession,
    media_item_id: int,
    douban_id: str,
    seasons: list,
    suggested_season: int | None,
) -> DoubanEpisodesView | None:
    """豆瓣集数多于 TMDB 已录集数时的弹层提示（豆瓣详情刚在收敛时拉过，走缓存）。"""
    season = _douban_season(seasons, suggested_season)
    if season is None:
        return None
    from movieclaw_api.services.media_discover import get_douban_media_service

    try:
        count = await get_douban_media_service().episode_count(douban_id)
    except Exception:  # noqa: BLE001 -- 提示是锦上添花，豆瓣不可用照常订阅
        logger.warning("订阅弹层取豆瓣集数失败：%s", douban_id, exc_info=True)
        return None
    known = (await season_episode_max(session, media_item_id)).get(season, 0)
    if count is None or count <= known:
        return None
    return DoubanEpisodesView(season_number=season, douban_count=count, tmdb_count=known)


async def _preview_title_ref(
    title_ref: str,
    *,
    service: SubscriptionService,
    session: AsyncSession,
    is_admin: bool = False,
) -> PrepareView:
    """解析 Discover 引用并完成订阅目标预览，不把来源组合规则泄漏给调用方。"""
    try:
        provider, kind, external_id = parse_title_ref(title_ref)
        if provider is MediaSource.TMDB:
            assert kind is not None
            return await _prepare_resolved_target(
                kind=kind,
                tmdb_id=int(external_id),
                douban_id=None,
                service=service,
                session=session,
                is_admin=is_admin,
            )

        details = await get_title_discovery_service().get_title_details(title_ref)
        kind = details.title.media_type
        if kind is None:
            raise BadRequestException(message_key="errors.subscription.doubanKindMissing")
        library = MediaLibraryService(session, get_tmdb_client())
        # 别名与首播日期是收敛证据：豆瓣把剧集按季拆条目，只有靠它们才能把
        # 「中餐厅 第十季」对上 TMDB 的《中餐厅》S10。详情本来就已拉回，不额外请求
        resolution, item = await library.resolve_douban(
            kind,
            details.title.title,
            year=details.title.release_year,
            douban_id=external_id,
            aliases=details.metadata.aliases,
            released=details.metadata.released,
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    except (TmdbError, DoubanError) as exc:
        raise UpstreamServiceException(str(exc)) from exc

    if resolution.status is ResolveStatus.NOT_FOUND:
        return PrepareView(status="not_found")
    if resolution.status is ResolveStatus.AMBIGUOUS:
        return PrepareView(
            status="ambiguous",
            candidates=[
                ResolveCandidateView.from_model(candidate, kind=kind)
                for candidate in resolution.candidates
            ],
        )
    assert item is not None
    return await _prepare_resolved_target(
        kind=kind,
        tmdb_id=item.tmdb_id,
        douban_id=external_id,
        suggested_season=resolution.suggested_season,
        service=service,
        session=session,
        is_admin=is_admin,
    )


@router.post(
    "/title-preview",
    response_model=ApiResponse[PrepareView],
    summary="预览订阅目标的季集、库存和现有订阅状态",
    operation_id="ui.subscriptions.preview-title",
    openapi_extra={"x-cli-hidden": True},
)
async def preview_subscription_title(
    payload: SubscriptionTargetPreviewPayload,
    principal: Principal = Depends(require_subscribe_capability),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[PrepareView]:
    """Web 表单内部能力；公开 CLI 直接使用一体化的 ``subscriptions create``。"""
    service = _service(session)
    return ok(
        await _preview_title_ref(
            payload.title_ref, service=service, session=session, is_admin=principal.is_admin
        )
    )


@router.post(
    "",
    response_model=ApiResponse[SubscriptionCreateView],
    summary="从 Discover 影视条目创建订阅并生成初始追踪工单",
    operation_id="subscriptions.create",
)
async def create_subscription(
    payload: SubscriptionCreatePayload,
    principal: Principal = Depends(require_subscribe_capability),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SubscriptionCreateView]:
    """消费 Discover ``title_ref`` 完成来源解析、建档、路由预检与订阅创建。

    同一条目已有订阅时不会重复创建工单，成员会加入现有共享订阅。管理员可
    指定过滤规则与目标媒体库；成员调用时这两项由系统默认路由决定。

    剧集必须给出 ``selected_seasons``（或开启 ``follow_future`` 只追以后播出的
    新集），两者都缺时订阅不会期望任何内容，接口直接 400。
    """
    service = _service(session)
    prepared = await _preview_title_ref(payload.title_ref, service=service, session=session)
    if prepared.status == "not_found":
        raise NotFoundException(message_key="errors.subscription.tmdbMissing")
    if prepared.status == "ambiguous":
        raise AppException(
            status_code=409,
            code="SUBSCRIPTION_TARGET_AMBIGUOUS",
            details=[candidate.model_dump(mode="json") for candidate in prepared.candidates],
            message_key="errors.subscription.tmdbAmbiguous",
        )
    assert prepared.media is not None
    kind = prepared.media.kind
    douban_id = prepared.media.douban_id
    if payload.source_title_ref:
        try:
            source_provider, _source_kind, source_id = parse_title_ref(payload.source_title_ref)
        except ValueError as exc:
            raise BadRequestException(str(exc)) from exc
        if source_provider is not MediaSource.DOUBAN:
            raise BadRequestException(message_key="errors.subscription.sourceRefRequired")
        douban_id = source_id

    is_member = not principal.is_admin
    download_routing = None
    if principal.is_admin:
        from movieclaw_api.services.subscription import preview_dispatch_route

        download_routing = DispatchPreviewView(
            **await preview_dispatch_route(
                session,
                kind=kind.value,
                library_id=payload.library_id,
                tmdb_id=prepared.media.tmdb_id,
            )
        )
    subscription = await service.create(
        kind,
        prepared.media.tmdb_id,
        selected_seasons=payload.selected_seasons,
        follow_future=payload.follow_future,
        rule_set_id=None if is_member else payload.rule_set_id,
        library_id=None if is_member else payload.library_id,
        douban_id=douban_id,
        member_id=principal.member_id if is_member else None,
        selection_mode=payload.selection_mode,
        smart_profile_revision=payload.smart_profile_revision,
        episode_floors=payload.episode_floors,
        episode_caps=_cap_windows(payload.episode_caps),
        smart_choice=SmartChoice(
            language_answer=payload.smart_language_answer,
            resolution=payload.smart_resolution,
            source=payload.smart_source,
            scope=payload.smart_scope,
            memory_revision=payload.smart_memory_revision,
        )
        if payload.selection_mode == "smart"
        else None,
    )
    assert subscription.id is not None
    if kind is MediaKind.TV:
        # 豆瓣按季拆条目，豆瓣 ID 对应 TMDB 哪一季只有此刻知道：记下来，
        # 之后元数据刷新才能拿豆瓣集数对照（issue #640）
        douban_season = _douban_season(prepared.seasons, (prepared.suggested_seasons or [None])[0])
        if (
            douban_id
            and douban_season is not None
            and not (subscription.episode_evidence or {}).get("douban_ref")
        ):
            set_douban_ref(subscription, douban_id, douban_season)
            session.add(subscription)
            await session.commit()
        refresh_douban_evidence_soon(subscription.id)
    sub, item, wanted = await service.detail(subscription.id)
    resource_timings = await service.resource_timings(subscription.id)
    return ok(
        SubscriptionCreateView(
            subscription=await _detail_view(
                session,
                sub,
                item,
                wanted,
                resource_timings,
                can_manage=_can_manage(principal, sub),
            ),
            download_routing=download_routing,
        ),
        message=t("subscription.operations.created"),
    )


@router.get(
    "/download-routing-preview",
    response_model=ApiResponse[DispatchPreviewView],
    summary="预览订阅资源的下载目标与自动入库路径",
    operation_id="subscriptions.preview-download-routing",
    dependencies=[Depends(require_admin)],
)
async def dispatch_preview(
    kind: str = Query(description="movie / tv"),
    library_id: int | None = Query(default=None, description="目标库；缺省走收藏范围路由"),
    tmdb_id: int | None = Query(
        default=None, description="TMDB 条目 ID；缺省库时据此按收藏范围路由选库"
    ),
    title: str | None = Query(
        default=None, description="条目标题；仅用于渲染条目目录预览（entry_dir）"
    ),
    year: int | None = Query(default=None, description="条目年份；仅用于条目目录预览"),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DispatchPreviewView]:
    """按真实下载规则预演目标下载器、保存路径和最终媒体库，不产生任务。"""
    from movieclaw_api.services.subscription import preview_dispatch_route

    preview = await preview_dispatch_route(
        session, kind=kind, library_id=library_id, tmdb_id=tmdb_id, title=title, year=year
    )
    return ok(DispatchPreviewView(**preview))


@router.get(
    "/automation-readiness",
    response_model=ApiResponse[PipelineHealthView],
    summary="检查订阅自动搜索、下载、转移与入库链路是否就绪",
    operation_id="subscriptions.check-automation-readiness",
    dependencies=[Depends(require_admin)],
)
async def pipeline_health_check(
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[PipelineHealthView]:
    """订阅设定页与订阅列表警示横幅的数据源。判定与真实投递/搬运同一批
    原语（兜底顺序、映射覆盖、同盘检测），不存在体检与执行的口径漂移。"""
    from movieclaw_api.services.subscription import pipeline_health

    return ok(PipelineHealthView(**await pipeline_health(session)))


@router.get(
    "",
    response_model=ApiResponse[list[SubscriptionView]],
    summary="列出当前账号可见的电影和剧集订阅",
    operation_id="subscriptions.list",
)
async def list_subscriptions(
    kind: str | None = Query(default=None, description="movie / tv，缺省全部"),
    media_item_id: int | None = Query(
        default=None, description="只看这个媒体条目的订阅（如删除事件里的 media.id）"
    ),
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[list[SubscriptionView]]:
    """超管看全部；成员只看"自己发起的 + 自己关注的"（§3.5）。"""
    service = _service(session)
    rows = await service.list_with_progress(
        kind=kind,
        member_id=None if principal.is_admin else principal.member_id,
    )
    if media_item_id is not None:
        rows = [row for row in rows if row[1].id == media_item_id]
    # 收录信息必须以元数据季骨架 + 媒体库实际在位文件为准，不能复用工单进度：
    # 创建订阅前已经在库的集不会生成工单，用工单数会把真实库存漏掉。
    tv_item_ids = list(
        {item.id for _sub, item, _counts in rows if item.kind == "tv" and item.id is not None}
    )
    media_repo = MediaItemRepository(session)
    # 只要每季的集数：数据库里分组计数，不把每一集读成元组再逐季数一遍
    seasons_by_item = await media_repo.list_seasons_many(tv_item_ids)
    aired_by_item = await media_repo.aired_counts_by_season_many(tv_item_ids, include_specials=True)
    owned_by_item = await LibraryFileRepository(session).owned_counts_by_season_many(tv_item_ids)

    files_by_item = await local_media_files(session, [item.id for _sub, item, _counts in rows])
    views: list[SubscriptionView] = []
    for sub, item, counts in rows:
        item_id = item.id or -1
        aired = aired_by_item.get(item_id, {})
        owned = owned_by_item.get(item_id, {})
        collection = [
            SeasonOverview.from_row(
                season,
                aired_count=aired.get(season.season_number, 0),
                owned_count=owned.get(season.season_number, 0),
            )
            for season in seasons_by_item.get(item_id, [])
        ]
        views.append(
            SubscriptionView.from_model(
                sub, item, counts, collection, media_files=files_by_item.get(item_id)
            )
        )
    # 「洗版中」批量派生（与详情页同口径）：海报墙据此给完结剧亮青点
    from movieclaw_api.services.subscription import upgrading_counts

    upgrading = await upgrading_counts(
        session, [sub.id for sub, _item, _counts in rows if sub.id is not None]
    )
    for view in views:
        view.progress.upgrading = upgrading.get(view.id, 0)
    # 订阅上限截断的季：只有设了上限的订阅才查，没设的（绝大多数）零开销
    capped = [(sub, item) for sub, item, _counts in rows if sub.episode_caps]
    if capped:
        known_max_by_item = await season_episode_max_many(
            session, [item.id for _sub, item in capped if item.id is not None]
        )
        windows_by_sub = {
            sub.id: _window_views(
                sub,
                known_max_by_item.get(item.id or -1, {}),
                airing_season(item.status, aired_by_item.get(item.id or -1, {})),
            )
            for sub, item in capped
        }
        for view in views:
            view.episode_windows = windows_by_sub.get(view.id)
    # 稳定排序：缺口优先于纯洗版；同组保留仓储的最近活动时间 / id 顺序。
    views.sort(key=lambda view: view.list_priority)
    return ok(views)


@router.get(
    "/today-arrivals",
    response_model=ApiResponse[list[TodayArrivalView]],
    summary="列出最近一次可能入库的订阅内容",
    operation_id="subscriptions.list-today-arrivals",
)
async def list_today_arrivals(
    window: Literal["focus", "week"] = Query(
        default="focus",
        description=(
            "focus=只回最近有安排的那一天（网页首页的「今日可能入库」）；"
            "week=整周按日期原样返回（App 订阅首页的「日程」日期条）"
        ),
    ),
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[list[TodayArrivalView]]:
    """首页专用聚合：成员沿用“自己发起 + 自己关注”的订阅可见边界。

    默认（focus）今天没有安排时自动回退到一周内最近的那一天（``days_ahead`` > 0），
    因此返回空数组只意味着一周内确实无事可预告。
    """
    candidates = await _service(session).today_arrivals(
        member_id=None if principal.is_admin else principal.member_id,
        whole_week=window == "week",
    )
    return ok(
        [
            TodayArrivalView.from_models(
                candidate.subscription,
                candidate.media,
                candidate.wanted,
                next_probe_at=candidate.next_probe_at,
                release_to_import_minutes=candidate.release_to_import_minutes,
                download_to_import_minutes=candidate.download_to_import_minutes,
                expected_day=candidate.expected_day,
                days_ahead=candidate.days_ahead,
            )
            for candidate in candidates
        ]
    )


@router.get(
    "/recent-arrivals",
    response_model=ApiResponse[list[RecentArrivalView]],
    summary="列出最近入库、当前账号还没看完的订阅内容",
    operation_id="subscriptions.list-recent-arrivals",
    # 与「接下来继续」同类：App 订阅首页的展示聚合，命令行不单独出命令
    openapi_extra={"x-cli-hidden": True},
)
async def list_recent_arrivals(
    days: int = Query(default=7, ge=1, le=30, description="回看最近多少天的入库"),
    limit: int = Query(default=12, ge=1, le=50, description="最多返回几张卡（一部作品一张）"),
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[list[RecentArrivalView]]:
    """订阅首页「刚刚入库」：订阅可见边界同 today-arrivals，文件可见性同「接下来继续」。

    每张卡指向这一批里第一个没看完、文件在位的单元；整批看完的作品不返回。
    """
    visible = await _service(session).list_with_progress(
        member_id=None if principal.is_admin else principal.member_id
    )
    arrivals = await recent_arrivals(
        session,
        subscriptions=[(sub, item) for sub, item, _counts in visible],
        member_id=principal.member_id if principal.member_id is not None else 0,
        visible_library_ids=await visible_library_ids(session, principal),
        days=days,
        limit=limit,
    )
    arrival_files = await local_media_files(session, [arrival.media.id for arrival in arrivals])
    return ok(
        [
            RecentArrivalView(
                subscription_id=arrival.subscription.id,  # type: ignore[arg-type]
                media=MediaBrief.from_model(
                    arrival.media, arrival_files.get(arrival.media.id or -1)
                ),
                season_number=arrival.display[0],
                episode_number=arrival.display[1],
                episode_name=arrival.episode_name,
                still_url=arrival.still_url,
                units=[
                    RecentArrivalUnitView(season_number=season, episode_number=episode)
                    for season, episode in arrival.units
                ],
                progress_percent=arrival.progress_percent,
                imported_at=arrival.imported_at,
            )
            for arrival in arrivals
        ]
    )


@router.get(
    "/{subscription_id}",
    response_model=ApiResponse[SubscriptionDetailView],
    summary="获取一条订阅的设置、进度和缺失资源明细",
    operation_id="subscriptions.get",
)
async def get_subscription(
    subscription_id: int,
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SubscriptionDetailView]:
    service = _service(session)
    await service.assert_can_view(
        subscription_id, None if principal.is_admin else principal.member_id
    )
    sub, item, wanted = await service.detail(subscription_id)
    resource_timings = await service.resource_timings(subscription_id)
    # 洗版派生状态需要规则组 spec（解析失败按未配置处理，不阻塞详情页）
    from movieclaw_db.models import RuleSet
    from movieclaw_matcher import RuleSetSpec

    rule_spec = None
    rule_set = await session.get(RuleSet, sub.rule_set_id) if sub.rule_set_id else None
    if rule_set is not None:
        try:
            rule_spec = RuleSetSpec.model_validate(rule_set.spec or {})
        except ValueError:
            rule_spec = None
    if sub.selection_mode == "smart":
        from movieclaw_api.services.subscription.smart_profiles import read_policy

        rule_spec = read_policy(sub)
    return ok(
        await _detail_view(
            session,
            sub,
            item,
            wanted,
            resource_timings,
            rule_spec,
            can_manage=_can_manage(principal, sub),
        )
    )


@router.get(
    "/{subscription_id}/active-downloads",
    response_model=ApiResponse[list[SubscriptionDownloadView]],
    summary="列出一条订阅当前正在进行的下载及实时进度",
    operation_id="subscriptions.list-active-downloads",
)
async def list_subscription_downloads(
    subscription_id: int,
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[list[SubscriptionDownloadView]]:
    """纯读快照：逐个到可用下载器查询在途种子的当前状态，不落库不改工单。
    只在详情页打开且存在在途工单时被轮询（约 5 秒一次），单订阅种子数很少，
    对下载器的压力可忽略。

    成员也能看自己发起或关注的订阅「下到哪了」（member-permissions-v2.md §3.2，
    读是基线），但只给进度、速度与剩余时间：种子名、下载器名与下载器报错
    （常带保存路径）属于管理员视角，对成员一律置空。"""
    from movieclaw_api.services.download_progress import subscription_download_snapshot

    # 订阅不存在或成员无权查看时给 404 而不是空列表；可见性校验顺带做了存在性检查，
    # 没必要为此把整份工单明细（service.detail）拉出来
    member_id = None if principal.is_admin else principal.member_id
    await _service(session).assert_can_view(subscription_id, member_id)
    rows = await subscription_download_snapshot(session, subscription_id)
    views = [SubscriptionDownloadView(**row) for row in rows]
    if member_id is not None:
        views = [
            view.model_copy(update={"name": None, "downloader_name": None, "error_message": None})
            for view in views
        ]
    return ok(views)


@router.get(
    "/{subscription_id}/activities",
    response_model=ApiResponse[list[ActivityView]],
    summary="按时间倒序列出一条订阅的活动记录",
    operation_id="subscriptions.list-activities",
)
async def list_subscription_activities(
    subscription_id: int,
    limit: int = Query(default=100, ge=1, le=500, description="返回条数上限（时间倒序）"),
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[list[ActivityView]]:
    service = _service(session)
    await service.assert_can_view(
        subscription_id, None if principal.is_admin else principal.member_id
    )
    rows = await service.activities(subscription_id, limit=limit)
    return ok([ActivityView.from_model(r) for r in rows])


@router.patch(
    "/{subscription_id}",
    response_model=ApiResponse[SubscriptionDetailView],
    summary="修改订阅的选季、自动续订、过滤规则或目标媒体库",
    operation_id="subscriptions.update",
)
async def update_subscription(
    subscription_id: int,
    payload: SubscriptionUpdatePayload,
    principal: Principal = Depends(require_subscribe_capability),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SubscriptionDetailView]:
    service = _service(session)
    await service.assert_can_manage(
        subscription_id, None if principal.is_admin else principal.member_id
    )
    # 成员只能调季与自动续订：规则组与目标库是管理员的配置，与创建时同一口径
    # 剥离（member-permissions-v2.md §2.1 S3）——前端成员界面不提供这两项，
    # 这里是绕过前端也拦得住的服务端强制
    admin = principal.is_admin
    await service.update(
        subscription_id,
        selected_seasons=payload.selected_seasons,
        follow_future=payload.follow_future,
        rule_set_id=payload.rule_set_id if admin else None,
        # library_id 要区分「未传=不变」与「显式 null=清除指定、回默认库路由」，
        # 用 model_fields_set 判断调用方是否真的带了这个字段
        library_id=(
            payload.library_id if admin and "library_id" in payload.model_fields_set else ...
        ),
        episode_floors=payload.episode_floors,
        episode_caps=_cap_windows(payload.episode_caps),
    )
    sub, item, wanted = await service.detail(subscription_id)
    resource_timings = await service.resource_timings(subscription_id)
    return ok(
        await _detail_view(session, sub, item, wanted, resource_timings),
        message=t("subscription.operations.updated"),
    )


@router.post(
    "/{subscription_id}/upgrade-runs",
    response_model=ApiResponse[UpgradeRunView],
    summary="触发一轮洗版：逐集体检并把可洗单元排入立即搜索",
    operation_id="subscriptions.upgrade-run",
)
async def run_subscription_upgrade(
    subscription_id: int,
    payload: UpgradeRunPayload,
    principal: Principal = Depends(require_subscribe_capability),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[UpgradeRunView]:
    """「一轮洗版」（quality-upgrade.md §13.2）：可选换组 → 物化存量单元 →
    补快照 → 逐集体检 → 可洗单元立即排期 → 踢搜索。同步返回体检报告。"""
    from movieclaw_api.services.subscription import run_upgrade_round

    service = _service(session)
    await service.assert_can_manage(
        subscription_id, None if principal.is_admin else principal.member_id
    )
    # 成员洗版沿用订阅当前的规则组，不能借洗版换组（换组是管理员的配置）
    rule_set_id = payload.rule_set_id if principal.is_admin else None
    report = await run_upgrade_round(session, subscription_id, rule_set_id=rule_set_id)
    # 与订阅详情相同：仅在响应层把智能模式的空外键转为旧客户端可解码的整数。
    if report["rule_set_id"] is None:
        report["rule_set_id"] = 0
    return ok(UpgradeRunView.model_validate(report), message=report["summary"])


@router.post(
    "/{subscription_id}/missing-resource-searches",
    response_model=ApiResponse[SearchNowView],
    summary="立即为一条订阅搜索目前缺失且已经可搜索的资源",
    operation_id="subscriptions.search-missing-resources",
)
async def search_subscription_now(
    subscription_id: int,
    principal: Principal = Depends(require_subscribe_capability),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SearchNowView]:
    """剧集只重置"本来就能搜"的缺口（未定档/待播出/在途的不碰）；电影是
    用户强制——未上映/未定档也搜，搜完自动恢复上映档期调度。订阅暂停中、
    或没有可搜缺口时给可读中文错误。"""
    service = _service(session)
    await service.assert_can_manage(
        subscription_id, None if principal.is_admin else principal.member_id
    )
    reset = await service.search_now(subscription_id)
    return ok(
        SearchNowView(reset_count=reset),
        message=t("subscription.operations.gapsRequeued", count=reset),
    )


@router.post(
    "/{subscription_id}/selected-torrent-downloads",
    response_model=ApiResponse[GrabResultView],
    summary="下载为一条订阅人工选中的种子搜索结果",
    operation_id="subscriptions.download-selected-torrent",
    dependencies=[Depends(require_subscribe_capability)],
)
async def grab_subscription_torrent(
    subscription_id: int,
    payload: GrabPayload,
    principal: Principal = Depends(require_direct_download_capability),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[GrabResultView]:
    """身份匹配不跳过：种子必须确认属于本条目且覆盖至少一个缺口。
    投递复用自动管线的 dispatch（三级兜底/救援巡检/活动记录全部继承）。

    成员手动选种（member-permissions-v2.md §3.3）：与一键下载同属「绕过规则组
    直接落盘」，所以要订阅与一键下载两项能力，且只能投给自己发起的订阅（与
    立即搜索同一条归属校验）。落盘位置仍由订阅的自动路由决定，成员碰不到路径。"""
    from movieclaw_api.services.library.access import visible_library_ids
    from movieclaw_api.services.site_visibility import (
        assert_download_url_on_site,
        assert_site_usable,
    )
    from movieclaw_api.services.subscription.manual_grab import (
        grab_manual,
        resolve_replace_target,
    )

    member_id = None if principal.is_admin else principal.member_id
    target_sub_id = subscription_id
    if payload.replace_file_id is not None:
        visible = await visible_library_ids(session, principal)
        resolved_sub, _ = await resolve_replace_target(
            session,
            subscription_id,
            payload.replace_file_id,
            visible_libraries=set(visible),
            member_id=member_id,
        )
        assert resolved_sub.id is not None
        target_sub_id = resolved_sub.id
    else:
        await _service(session).assert_can_manage(subscription_id, member_id)
    await assert_site_usable(session, principal, payload.site_id)
    await assert_download_url_on_site(principal, payload.site_id, payload.download_url)

    covered = await grab_manual(
        session,
        target_sub_id,
        site_id=payload.site_id,
        torrent_id=payload.torrent_id,
        title=payload.title,
        subtitle=payload.subtitle,
        category=payload.category,
        attrs=payload.attrs,
        download_url=payload.download_url,
        size_bytes=payload.size_bytes,
        seeders=payload.seeders,
        is_free=payload.is_free,
        hit_and_run=payload.hit_and_run,
        imdb_id=payload.imdb_id,
        douban_id=payload.douban_id,
        publish_time=payload.publish_time,
        actor_member_id=principal.owner_id,
        replace_file_id=payload.replace_file_id,
    )
    units = [
        DownloadUnitView(season_number=w.season_number, episode_number=w.episode_number)
        for w in covered
    ]
    return ok(
        GrabResultView(units=units),
        message=t("subscription.operations.dispatched", count=len(units)),
    )


async def _set_tracking_state(
    subscription_id: int,
    *,
    state: SubscriptionTrackingState,
    principal: Principal,
    session: AsyncSession,
) -> ApiResponse[SubscriptionDetailView]:
    """追踪状态变更的唯一实现。"""
    service = _service(session)
    await service.assert_can_manage(
        subscription_id, None if principal.is_admin else principal.member_id
    )
    paused = state is SubscriptionTrackingState.PAUSED
    await service.set_paused(subscription_id, paused)
    sub, item, wanted = await service.detail(subscription_id)
    resource_timings = await service.resource_timings(subscription_id)
    message = (
        t("subscription.operations.paused") if paused else t("subscription.operations.resumed")
    )
    return ok(
        await _detail_view(session, sub, item, wanted, resource_timings),
        message=message,
    )


@router.patch(
    "/{subscription_id}/tracking-state",
    response_model=ApiResponse[SubscriptionDetailView],
    summary="把一条订阅的追踪状态明确设置为 active 或 paused",
    operation_id="subscriptions.set-tracking-state",
)
async def set_subscription_tracking_state(
    subscription_id: int,
    payload: SubscriptionTrackingStatePayload,
    principal: Principal = Depends(require_subscribe_capability),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SubscriptionDetailView]:
    return await _set_tracking_state(
        subscription_id,
        state=payload.state,
        principal=principal,
        session=session,
    )


@router.post(
    "/{subscription_id}/episode-hints/dismiss",
    response_model=ApiResponse[SubscriptionDetailView],
    summary="忽略一条剧集订阅的集数提示，继续以 TMDB 集数为准",
    operation_id="subscriptions.dismiss-episode-hint",
)
async def dismiss_subscription_episode_hint(
    subscription_id: int,
    payload: EpisodeHintDismissPayload,
    principal: Principal = Depends(require_subscribe_capability),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SubscriptionDetailView]:
    """站点或豆瓣的集数证据判断错了（如动画绝对集号）时用；更大的新证据仍会再提示。"""
    service = _service(session)
    await service.assert_can_manage(
        subscription_id, None if principal.is_admin else principal.member_id
    )
    await service.dismiss_episode_hint(subscription_id, payload.season_number)
    sub, item, wanted = await service.detail(subscription_id)
    resource_timings = await service.resource_timings(subscription_id)
    return ok(
        await _detail_view(session, sub, item, wanted, resource_timings),
        message=t("subscription.operations.episodeHintDismissed"),
    )


@router.patch(
    "/{subscription_id}/follow-future",
    response_model=ApiResponse[SubscriptionDetailView],
    summary="开启或关闭一条剧集订阅的自动续订",
    operation_id="subscriptions.set-follow-future",
)
async def set_subscription_follow_future(
    subscription_id: int,
    payload: SubscriptionFollowFuturePayload,
    principal: Principal = Depends(require_subscribe_capability),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SubscriptionDetailView]:
    """详情页直接操作入口；电影订阅没有自动续订语义。"""
    service = _service(session)
    await service.assert_can_manage(
        subscription_id, None if principal.is_admin else principal.member_id
    )
    await service.set_follow_future(subscription_id, payload.enabled)
    sub, item, wanted = await service.detail(subscription_id)
    resource_timings = await service.resource_timings(subscription_id)
    message = (
        t("subscription.operations.autoRenewEnabled")
        if payload.enabled
        else t("subscription.operations.autoRenewDisabled")
    )
    return ok(
        await _detail_view(session, sub, item, wanted, resource_timings),
        message=message,
    )


@router.delete(
    "/{subscription_id}/following",
    response_model=ApiResponse[dict],
    summary="成员停止关注一条订阅而不影响其他正在追踪的成员",
    operation_id="subscriptions.unsubscribe",
    openapi_extra={"x-cli-dangerous": "confirm"},
)
async def unsubscribe_from_subscription(
    subscription_id: int,
    principal: Principal = Depends(require_subscribe_capability),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[dict]:
    if principal.is_admin or principal.member_id is None:
        raise ForbiddenException(message_key="errors.subscription.adminNoFollow")
    message = await _service(session).unsubscribe(
        subscription_id,
        member_id=principal.member_id,
    )
    return ok({}, message=message)


@router.get(
    "/{subscription_id}/removal-preview",
    response_model=ApiResponse[SubscriptionRemovalPreviewView],
    summary="取消订阅前预览可一并清理的种子与媒体库文件",
    operation_id="subscriptions.preview-removal",
    dependencies=[Depends(require_admin)],
)
async def preview_subscription_removal(
    subscription_id: int,
    seasons: list[int] | None = Query(
        default=None,
        description="只预览这几季（减季后的按季清理）；不传=整条退订的范围",
    ),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SubscriptionRemovalPreviewView]:
    """纯读预览：确认弹窗据此告诉用户"一起删"到底会删掉什么、有多少。"""
    plan = await _service(session).removal_preview(subscription_id, seasons=seasons)
    return ok(
        SubscriptionRemovalPreviewView(
            torrent_count=len(plan.torrents),
            torrent_titles=[t.title for t in plan.torrents[:5]],
            hit_and_run_count=plan.hit_and_run_count,
            library_file_count=len(plan.files),
            library_bytes=plan.library_bytes,
            recycle_retention_days=RECYCLE_RETENTION_DAYS,
            retained_cross_season=[
                RetainedTorrentView(title=t.title, seasons=list(t.seasons)) for t in plan.retained
            ],
        )
    )


@router.post(
    "/{subscription_id}/season-cleanup",
    response_model=ApiResponse[SubscriptionDeleteView],
    summary="清理已移出订阅范围的那几季的种子与媒体库文件",
    operation_id="subscriptions.cleanup-seasons",
    dependencies=[Depends(require_admin)],
    openapi_extra={"x-cli-dangerous": "confirm"},
)
async def cleanup_subscription_seasons(
    subscription_id: int,
    payload: SeasonCleanupPayload,
    client_name: str | None = Header(default=None, alias="X-MovieClaw-Client"),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SubscriptionDeleteView]:
    """减季之后的可选收尾：订阅继续追别的季，只清掉退出那几季的内容。

    仍在订阅范围内的季会被拒绝——这个接口不是"绕过减季直接删内容"的后门。
    两个开关同样默认关闭，实际的删种子与回收文件照旧交给后台任务。
    """
    outcome = await _service(session).cleanup_seasons(
        subscription_id,
        payload.seasons,
        delete_torrents=payload.delete_torrents,
        delete_library_files=payload.delete_library_files,
        origin=_job_origin(client_name),
    )
    return ok(
        SubscriptionDeleteView(cleanup_job_id=outcome.cleanup_job_id),
        message=outcome.message,
    )


@router.delete(
    "/{subscription_id}",
    response_model=ApiResponse[SubscriptionDeleteView],
    summary="管理员永久删除一条订阅及其追踪工单（默认不删除已下载内容）",
    operation_id="subscriptions.delete",
    dependencies=[Depends(require_admin)],
    openapi_extra={"x-cli-dangerous": "confirm"},
)
async def delete_subscription(
    subscription_id: int,
    delete_torrents: bool = Query(
        default=False,
        description="同时从下载器删除该订阅投递过的种子任务及其数据文件（不可恢复）",
    ),
    delete_library_files: bool = Query(
        default=False,
        description="同时把该条目在媒体库里的文件移入回收站（保留期内可恢复）",
    ),
    client_name: str | None = Header(default=None, alias="X-MovieClaw-Client"),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SubscriptionDeleteView]:
    """管理员永久删除共享订阅；成员必须使用语义明确的取消关注接口。

    两个清理开关默认关闭——取消订阅的本义只是"不再追了"。勾选时删除仍然
    立刻返回，实际的删种子与回收文件交给后台任务（任务中心可见进度）。
    """
    outcome = await _service(session).delete_permanently(
        subscription_id,
        delete_torrents=delete_torrents,
        delete_library_files=delete_library_files,
        origin=_job_origin(client_name),
    )
    return ok(
        SubscriptionDeleteView(cleanup_job_id=outcome.cleanup_job_id),
        message=outcome.message,
    )
