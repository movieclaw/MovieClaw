from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Path, Query
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from movieclaw_api import hooks
from movieclaw_api.api.deps import require_login
from movieclaw_api.exceptions import BadRequestException, ForbiddenException
from movieclaw_api.i18n import t
from movieclaw_api.i18n.stored import render_value
from movieclaw_api.schemas.base import BaseModel
from movieclaw_api.schemas.downloader import (
    DirectDownloadSubmitPayload,
    DownloaderLimitsUpdate,
    DownloaderLimitsView,
    DownloaderPayload,
    DownloaderStatusUpdate,
    DownloaderView,
    DownloadSubmitPayload,
    DownloadSubmitView,
    DownloadTargetPrefView,
    DownloadTaskDeleteView,
    DownloadTaskListView,
    DownloadTaskReplaceView,
    DownloadTaskSourceView,
    DownloadTaskView,
    ManualDownloadCandidateView,
    ManualDownloadTargetPayload,
    ManualDownloadTargetView,
)
from movieclaw_api.schemas.response import ApiResponse, ok
from movieclaw_api.services.auth import Principal
from movieclaw_api.services.downloader_config import (
    DownloaderConfigService,
    verify_downloader,
)
from movieclaw_api.services.library.access import assert_library_visible
from movieclaw_api.services.library.config import LibraryConfigService
from movieclaw_api.services.site_visibility import (
    assert_download_url_on_site,
    assert_site_usable,
)
from movieclaw_api.services.torrent_submit import (
    ManualTargetResolution,
    anchor_manual_download,
    prepare_direct_download,
    resolve_manual_target,
    search_hint_candidates,
    submit_direct_download,
    submit_torrent,
    translate_save_path,
)
from movieclaw_db.engine import get_session
from movieclaw_db.repositories.download_target_pref_repo import DownloadTargetPrefRepository

logger = logging.getLogger("movieclaw_api.downloaders")

router = APIRouter(prefix="/downloaders", tags=["downloaders"])

# 一键下载单独一个路由器（docs/design/member-management.md §3.2）：配置面
# 整组保持管理员专属，仅 /submit 按 allow_direct_download 能力放行成员——
# 不为一条路由把整组配置面降级为逐路由防守。挂载见 api/router.py。
submit_router = APIRouter(prefix="/downloaders", tags=["downloaders"])


def _mappings_to_rows(payload: DownloaderPayload) -> list[dict[str, str]] | None:
    """把请求体里的路径映射转成落库的字典列表（校验已在 schema 完成）。"""
    if payload.path_mappings is None:
        return None
    return [m.model_dump() for m in payload.path_mappings]


@router.post(
    "/resolve-target",
    response_model=ApiResponse[ManualDownloadTargetView],
    summary="识别手动搜索结果并预演媒体库与监听导入投递目录",
    operation_id="dl.resolve-target",
)
async def resolve_download_target(
    payload: ManualDownloadTargetPayload,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[ManualDownloadTargetView]:
    """手动下载弹窗的只读预检。

    先用标题、年份与副标题收敛出唯一 TMDB 身份，再复用订阅链路的
    ``preview_dispatch_route``：媒体库收藏范围负责选择库，监听导入规则负责
    给出实际投递源目录。未收敛时明确返回候选或未找到，不把不确定的种子
    静默放进默认库。

    收敛失败（或种子根本没解析出身份）时，再按 ``hint``（用户的搜索词）检索
    TMDB 补充候选：用户点选确认后与自动识别走同一条路由预演，库仍由收藏范围
    自动分配——手动识别只负责「这是哪部」，不负责「放哪个库」。
    """
    resolution = (
        await resolve_manual_target(
            kind=payload.kind,  # type: ignore[arg-type]  # has_identity 已保证非空
            title=payload.title,  # type: ignore[arg-type]
            year=payload.year,  # type: ignore[arg-type]
            subtitle=payload.subtitle,
        )
        if payload.has_identity
        else ManualTargetResolution(tmdb_id=None, candidates=[])
    )
    candidates = [
        ManualDownloadCandidateView(
            tmdb_id=candidate.tmdb_id,
            kind=payload.kind,  # type: ignore[arg-type]  # 有自动候选必有身份
            title=candidate.title,
            year=candidate.year,
            episode_count=candidate.episode_count,
        )
        for candidate in resolution.candidates
    ]
    if resolution.tmdb_id is None and payload.hint:
        seen = {(c.kind, c.tmdb_id) for c in candidates}
        for hit in await search_hint_candidates(payload.hint):
            if (hit.kind, hit.tmdb_id) in seen:
                continue
            seen.add((hit.kind, hit.tmdb_id))
            candidates.append(
                ManualDownloadCandidateView(
                    tmdb_id=hit.tmdb_id,
                    kind=hit.kind,  # type: ignore[arg-type]  # 只收 movie/tv
                    title=hit.title,
                    year=hit.year,
                    poster_url=hit.poster_url,
                )
            )

    # 候选身份按（类型, ID）比对：电影与剧集的 TMDB ID 各自编号，会撞号
    if payload.selected_tmdb_id is not None:
        kind = payload.selected_kind or payload.kind
        tmdb_id: int | None = payload.selected_tmdb_id
        allowed = {(c.kind, c.tmdb_id) for c in candidates}
        if resolution.tmdb_id is not None:
            allowed.add((payload.kind, resolution.tmdb_id))
        if (kind, tmdb_id) not in allowed:
            raise BadRequestException(message_key="errors.downloaders.identificationChanged")
    else:
        kind, tmdb_id = payload.kind, resolution.tmdb_id
    if tmdb_id is None or kind is None:
        status = "ambiguous" if candidates else "not_found"
        message = (
            t("download.operations.identityNeedsConfirmation")
            if candidates
            else t("download.operations.identityNotFound")
        )
        return ok(ManualDownloadTargetView(status=status, candidates=candidates), message=message)

    # 与订阅预检/真实投递共享同一套「路由 → 监听规则 → 路径映射」判断，
    # 不能在此重算目录，否则多个入口会出现不同归宿。
    from movieclaw_api.services.subscription import preview_dispatch_route

    # 条目目录预览用识别到的 TMDB 标题，而不是种子标题——真实投递也是按
    # TMDB 身份建档后推导目录的，两边必须一致
    picked = next((c for c in candidates if c.kind == kind and c.tmdb_id == tmdb_id), None)
    preview = await preview_dispatch_route(
        session,
        kind=kind,
        library_id=None,
        tmdb_id=tmdb_id,
        downloader_id=payload.downloader_id,
        title=picked.title if picked else payload.title,
        year=picked.year if picked else payload.year,
    )
    # 回显给提交用的入口标题（提交时会进条目别名）：自动收敛时是种子解析出的
    # 标题（与 TMDB 标题不同写法时正好补一条别名），用户点选候选时种子标题
    # 多半是乱码，改用候选的 TMDB 标题
    entry = picked if payload.selected_tmdb_id is not None and picked else None
    return ok(
        ManualDownloadTargetView(
            status="ready",
            tmdb_id=tmdb_id,
            kind=kind,
            title=entry.title if entry else payload.title,
            year=entry.year if entry else payload.year,
            candidates=candidates,
            **preview,
        ),
        message=t("download.operations.targetPreviewed"),
    )


@submit_router.post(
    "/submit",
    response_model=ApiResponse[DownloadSubmitView],
    summary="把一条搜索结果种子提交到下载器（缺省默认下载器，可指定分流）",
    operation_id="dl.submit",
)
async def submit_download(
    payload: DownloadSubmitPayload,
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloadSubmitView]:
    """手动下载：带站点登录态取回 .torrent → 提交给默认下载器。

    保存目录取值：调用方手选的 save_path 最优先；否则与订阅同一决策——
    选了库且库有监听导入规则 → 规则源目录（完成后监听导入接管、规范命名
    进库）；选库无规则 → 库推导路径（主根/标题 (年份)，直接下载进库原地
    收纳——扫描的完整性检测保证半成品不入账）；未选库 → 下载器默认目录。
    提交幂等：种子已在下载器中不视为错误，data.already_exists=true。
    """
    from movieclaw_api.services.library.routing import resolve_save_path

    if not principal.is_admin:
        # 成员版强制自动路由（§2.2）：手选目录/指定下载器都是管理员的事——
        # 前端成员弹窗不提供这两项，这里是绕过前端也拦得住的服务端强制
        if payload.save_path is not None:
            raise ForbiddenException(message_key="errors.downloaders.memberSavePath")
        if payload.downloader_id is not None:
            raise ForbiddenException(message_key="errors.downloaders.memberDownloader")
        # 智能入库按收藏范围路由，可能选中成员不可见的库并回显库名/路由理由，
        # 与成员的库可见性隔离冲突；成员端也不提供该入口，服务端一并拦住
        if payload.auto_route:
            raise ForbiddenException(message_key="errors.downloaders.memberSmartImport")
        if payload.library_id is not None:
            await assert_library_visible(session, principal, payload.library_id)
        await assert_site_usable(session, principal, payload.site_id)
        await assert_download_url_on_site(principal, payload.site_id, payload.download_url)

    library = None
    derived_path = None
    entry_level = False  # 条目级目录才允许锚下载线索
    manual_item = None
    route_reason: str | None = None
    if payload.auto_route:
        # 预检结果只作展示；真正提交时必须服务端按 TMDB 锚重新建档和路由，
        # 避免前端参数被篡改/配置变化后仍投到过期目录。
        from movieclaw_api.services.library.routing import route_for_item
        from movieclaw_api.services.media_discover import get_tmdb_client
        from movieclaw_api.services.media_library import MediaLibraryService
        from movieclaw_api.services.scrape_config import assign_scrape_library
        from movieclaw_media.models import MediaKind

        if payload.media_kind is None or payload.tmdb_id is None or not payload.title:
            # schema 校验已保证；此处显式再守一道，避免校验演进后带残缺身份建档
            raise BadRequestException(message_key="errors.downloaders.smartIdentityRequired")
        manual_item = await MediaLibraryService(session, get_tmdb_client()).ensure_media_item(
            MediaKind(payload.media_kind), payload.tmdb_id, extra_aliases=[payload.title]
        )
        route = await route_for_item(session, payload.media_kind, manual_item)
        library = route.library
        route_reason = render_value(route.reason_message) if route.reason_message else route.reason
        if library is None:
            raise BadRequestException(message_key="errors.downloaders.noImportTarget")
        # 目标库要等条目建好才路由得出来，所以归属库在这里回填（设计文档 §14）
        if assign_scrape_library(manual_item, library):
            session.add(manual_item)
        decision = await resolve_save_path(
            session,
            library,
            kind=payload.media_kind,
            title=manual_item.title,
            year=manual_item.year,
            item=manual_item,
        )
        derived_path = decision.path
        entry_level = decision.entry_level
    elif payload.save_path is not None:
        # 用户在下载弹窗里手选了目录：完全尊重（映射守门仍在 submit_torrent）；
        # 手选目录不是条目级，不锚下载线索
        derived_path = payload.save_path
    elif payload.library_id is not None:
        # 三级兜底与订阅投递同一实现（library_routing.resolve_save_path）
        library = await LibraryConfigService(session).get(payload.library_id)
        decision = await resolve_save_path(
            session, library, kind=library.kind, title=payload.title, year=payload.year
        )
        derived_path = decision.path
        entry_level = decision.entry_level

    result, row = await submit_torrent(
        session,
        site_id=payload.site_id,
        download_url=payload.download_url,
        torrent_id=payload.torrent_id,
        torrent_title=payload.title,
        tags=["movieclaw-manual"],
        save_path=derived_path,
        # 线索只锚**条目级**目录；锚到库主根/监听目录会波及目录下所有文件
        subtitle=payload.subtitle if entry_level else None,
        downloader_id=payload.downloader_id,
        route_hint=hooks.DownloaderQuery(
            site_id=payload.site_id,
            title=payload.title,
            media_kind=payload.media_kind,
            category="movieclaw",
            tags=("movieclaw-manual",),
        ),
    )
    assert row.id is not None  # 落库记录必有主键
    if manual_item is not None:
        assert manual_item.id is not None and library is not None and library.id is not None
        await anchor_manual_download(
            session,
            info_hash=result.info_hash,
            media_item_id=manual_item.id,
            library_id=library.id,
            downloader_id=row.id,
            download_name=result.name or None,
            save_path=derived_path,
            site_id=payload.site_id,
            torrent_id=payload.torrent_id,
            owner=f"plugin:{principal.plugin.entry_id}" if principal.plugin else "manual",
        )
    if result.info_hash:
        # 入库时把「入库完成」推给点下载的人（docs/design/cloud-push.md §5）。
        # 每次手动下载都记，不管选库、智能入库还是选目录；超管、Agent 都算超管
        from movieclaw_api.services.push import downloads as push_downloads

        await push_downloads.remember(
            member_id=principal.owner_id,
            info_hash=result.info_hash,
            save_path=derived_path or row.save_path,
            download_name=result.name or None,
        )
    view = DownloadSubmitView(
        info_hash=result.info_hash,
        name=result.name,
        already_exists=result.already_exists,
        downloader_id=row.id,
        downloader_name=row.name,
        # 回显下载器视角的实际保存目录（有路径映射时与本地视角不同），
        # 跨容器部署配错映射能在提交结果里第一时间看出来。成员不暴露路径。
        save_path=(
            None
            if not principal.is_admin
            else translate_save_path(derived_path or row.save_path, row.path_mappings)
        ),
    )
    await _remember_target(session, principal, payload)
    if result.already_exists:
        message = t("download.operations.alreadyAdded")
    elif library is not None:
        message = t(
            "download.operations.submittedToLibrary", downloader=row.name, library=library.name
        )
        if route_reason:
            message = t("download.operations.routedLibrary", receipt=message, reason=route_reason)
    else:
        message = t("download.operations.submitted", name=row.name)
    return ok(view, message=message)


@router.post(
    "/submit-url",
    response_model=ApiResponse[DownloadSubmitView],
    summary="直接提交磁力链接或公开种子链接到下载器（免站点适配器，仅管理员与授权插件）",
    operation_id="dl.submit-url",
)
async def submit_direct_download_url(
    payload: DirectDownloadSubmitPayload,
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloadSubmitView]:
    """直投磁力（magnet:?xt=urn:btih:...）或公网 http(s):// .torrent 链接到下载器。

    与 ``/submit`` 共用下载器选择、路径映射守门、监听导入路由与 ``ManualDownloadIntent``
    身份锚定，但跳过 PT 站点取种——用于蜜柑追番插件、MCP 与管理员直投场景。
    挂在管理区 ``router``（``require_admin``），普通成员一律 403。
    """
    from movieclaw_api.services.library.routing import resolve_save_path

    library = None
    derived_path = None
    entry_level = False
    manual_item = None
    route_reason: str | None = None

    if payload.auto_route and (
        payload.media_kind is None or payload.tmdb_id is None or not payload.title
    ):
        raise BadRequestException(message_key="errors.downloaders.smartIdentityRequired")

    # 在任何建档/落库写入前先完成直投 URL 校验（磁力 BTIH 或 http(s) 全跳 SSRF + bencode），
    # 防止被拒绝的请求因 ensure_media_item 提前 commit 而留下部分写入。
    prepared = await prepare_direct_download(payload.url)

    if payload.auto_route:
        from movieclaw_api.services.library.routing import route_for_item
        from movieclaw_api.services.media_discover import get_tmdb_client
        from movieclaw_api.services.media_library import MediaLibraryService
        from movieclaw_api.services.scrape_config import assign_scrape_library
        from movieclaw_media.models import MediaKind

        assert payload.media_kind is not None and payload.tmdb_id is not None and payload.title
        manual_item = await MediaLibraryService(session, get_tmdb_client()).ensure_media_item(
            MediaKind(payload.media_kind), payload.tmdb_id, extra_aliases=[payload.title]
        )
        route = await route_for_item(session, payload.media_kind, manual_item)
        library = route.library
        route_reason = render_value(route.reason_message) if route.reason_message else route.reason
        if library is None:
            raise BadRequestException(message_key="errors.downloaders.noImportTarget")
        if assign_scrape_library(manual_item, library):
            session.add(manual_item)
        decision = await resolve_save_path(
            session,
            library,
            kind=payload.media_kind,
            title=manual_item.title,
            year=manual_item.year,
            item=manual_item,
        )
        derived_path = decision.path
        entry_level = decision.entry_level
    elif payload.library_id is not None:
        library = await LibraryConfigService(session).get(payload.library_id)
        if payload.tmdb_id is not None and payload.media_kind is not None:
            from movieclaw_api.services.media_discover import get_tmdb_client
            from movieclaw_api.services.media_library import MediaLibraryService
            from movieclaw_api.services.scrape_config import assign_scrape_library
            from movieclaw_media.models import MediaKind

            manual_item = await MediaLibraryService(session, get_tmdb_client()).ensure_media_item(
                MediaKind(payload.media_kind),
                payload.tmdb_id,
                extra_aliases=[payload.title] if payload.title else None,
            )
            if assign_scrape_library(manual_item, library):
                session.add(manual_item)
        if payload.save_path is not None:
            derived_path = payload.save_path
        else:
            decision = await resolve_save_path(
                session,
                library,
                kind=payload.media_kind or library.kind,
                title=manual_item.title if manual_item is not None else payload.title,
                year=manual_item.year if manual_item is not None else payload.year,
                item=manual_item,
            )
            derived_path = decision.path
            entry_level = decision.entry_level
    elif payload.save_path is not None:
        derived_path = payload.save_path

    # 插件经网关调用时始终以真实插件身份记归属，防止伪造其他插件的 owner
    if principal.plugin:
        owner = f"plugin:{principal.plugin.entry_id}"
    elif payload.owner:
        owner = payload.owner
    else:
        owner = "manual"

    tags: list[str] = ["movieclaw-direct"]
    if owner.startswith("plugin:") and owner not in tags:
        tags.append(owner)
    for extra in payload.tags:
        if extra not in tags:
            tags.append(extra)

    result, row = await submit_direct_download(
        session,
        url=payload.url,
        tags=tags,
        save_path=derived_path,
        subtitle=payload.subtitle if entry_level else None,
        downloader_id=payload.downloader_id,
        category=payload.category,
        route_hint=hooks.DownloaderQuery(
            site_id=None,
            title=manual_item.title if manual_item is not None else payload.title,
            media_kind=payload.media_kind,
            category=payload.category,
            tags=tuple(tags),
        ),
        prepared=prepared,
    )
    assert row.id is not None
    if manual_item is not None and library is not None:
        assert manual_item.id is not None and library.id is not None
        await anchor_manual_download(
            session,
            info_hash=result.info_hash,
            media_item_id=manual_item.id,
            library_id=library.id,
            downloader_id=row.id,
            download_name=result.name or None,
            save_path=derived_path,
            site_id=None,
            torrent_id=None,
            owner=owner,
        )
    if result.info_hash:
        from movieclaw_api.services.push import downloads as push_downloads

        await push_downloads.remember(
            member_id=principal.owner_id,
            info_hash=result.info_hash,
            save_path=derived_path or row.save_path,
            download_name=result.name or None,
        )
    view = DownloadSubmitView(
        info_hash=result.info_hash,
        name=result.name,
        already_exists=result.already_exists,
        downloader_id=row.id,
        downloader_name=row.name,
        save_path=translate_save_path(derived_path or row.save_path, row.path_mappings),
    )
    if result.already_exists:
        message = t("download.operations.alreadyAdded")
    elif library is not None:
        message = t(
            "download.operations.submittedToLibrary", downloader=row.name, library=library.name
        )
        if route_reason:
            message = t("download.operations.routedLibrary", receipt=message, reason=route_reason)
    else:
        message = t("download.operations.submitted", name=row.name)
    return ok(view, message=message)


def _member_scope(principal: Principal) -> int:
    """成员级数据的归属键：成员用自己的 id，超管用哨兵 0（超管不在 member 表）。"""
    return principal.member_id if principal.member_id is not None else 0


async def _remember_target(
    session: AsyncSession, principal: Principal, payload: DownloadSubmitPayload
) -> None:
    """提交成功后记住本次的保存位置选择（``docs/design/download-target-memory.md``）。

    只对**管理员**记：成员的一键下载被服务端强制自动路由，选不了目录也选不了
    下载器，给他们建记忆既无意义，又会让确认条把下载器信息透给本不该看到的人。

    不带 category 就不记，这也是"记不记"的唯一开关：搜索页的保存位置弹窗只在
    用户勾了「记住本次选择」时才带上分类（见 download-target-dialog.tsx），
    其他调用方——订阅投递、CLI——本来就不该产生用户级记忆，同样不带。
    "选了库但没开智能入库"这种组合三种 kind 都表达不了，也跳过：记不准不如不记。

    **记忆写失败绝不能让下载失败**：走到这里种子已经进下载器了，为一条偏好把
    整个请求变成 500，用户会以为没下上而重复提交。
    """
    if not principal.is_admin or not payload.category:
        return
    if payload.auto_route:
        kind, save_path = "smart", None
    elif payload.save_path is not None:
        kind, save_path = "dir", payload.save_path
    elif payload.library_id is not None:
        return
    else:
        kind, save_path = "default", None
    try:
        await DownloadTargetPrefRepository(session).upsert(
            _member_scope(principal),
            payload.category,
            kind=kind,
            save_path=save_path,
            downloader_id=payload.downloader_id,
        )
    except Exception:  # noqa: BLE001
        logger.warning(
            "记住保存位置失败（不影响本次下载）：分类=%s", payload.category, exc_info=True
        )


@submit_router.get(
    "/target-prefs",
    response_model=ApiResponse[list[DownloadTargetPrefView]],
    summary="我的保存位置记忆（搜索结果页据此决定弹确认条还是完整弹窗）",
    operation_id="dl.target-prefs.list",
)
async def list_target_prefs(
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[list[DownloadTargetPrefView]]:
    """返回当前登录者的全部记忆（最多一个分类一条，共 8 条封顶）。

    顺带把 downloader_id 解析成名称：确认条要在智能入库预检返回**之前**就显示
    「保存到哪台下载器」，前端为此再拉一次下载器列表不值得。指定的下载器已被
    删除时名称为 None，前端据此判定记忆失效、回落完整弹窗。
    """
    rows = await DownloadTargetPrefRepository(session).list_for_member(_member_scope(principal))
    names = {d.id: d.name for d in await DownloaderConfigService(session).list_all()}
    return ok(
        [
            DownloadTargetPrefView(
                category=row.category,
                kind=row.kind,  # type: ignore[arg-type]  # 落库前已约束为三种之一
                save_path=row.save_path,
                downloader_id=row.downloader_id,
                downloader_name=(
                    None if row.downloader_id is None else names.get(row.downloader_id)
                ),
                updated_at=row.updated_at,
            )
            for row in rows
        ]
    )


@submit_router.delete(
    "/target-prefs/{category}",
    response_model=ApiResponse[None],
    summary="不再记住某个分类的保存位置",
    operation_id="dl.target-prefs.forget",
    # 清掉的是一条偏好、不碰任何下载内容，confirm 即可（destructive 留给删数据）
    openapi_extra={"x-cli-dangerous": "confirm"},
)
async def forget_target_pref(
    category: str = Path(description="种子分类（TorrentCategory 值）"),
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[None]:
    """清除某分类的记忆（确认条上的「不再记住」）。

    幂等：本就没有记忆也返回成功——用户要的是"以后别再自动填这个了"，这个
    诉求在两种情况下都已经满足。
    """
    await DownloadTargetPrefRepository(session).delete(_member_scope(principal), category)
    return ok(None, message=t("settings.downloaders.locationMemoryCleared"))


class DownloaderTypeView(BaseModel):
    """一种可接入的下载器（由官方 / 第三方下载器插件登记，docs/design/downloader-adapters.md）。"""

    type: str = Field(description="配置下载器时填的类型值，如 qbittorrent")
    title: str = Field(description="名字，如 qBittorrent")
    connection: dict = Field(
        description="连接参数的界面描述（JSON Schema 子集，字段取自 url / username / password）"
    )
    url_label: str = Field(description="地址一栏的叫法（由 connection 推出，供旧客户端）")
    url_placeholder: str = Field(description="地址示例（由 connection 推出，供旧客户端）")
    needs_username: bool = Field(description="是否有用户名一栏（由 connection 推出，供旧客户端）")
    help: str = Field(description="补充说明")


@router.get(
    "/types",
    response_model=ApiResponse[list[DownloaderTypeView]],
    summary="能接入哪些下载器（由下载器插件登记；装了新的下载器插件这里就多一种）",
    operation_id="dl.types.list",
)
async def list_downloader_types() -> ApiResponse[list[DownloaderTypeView]]:
    from movieclaw_api.i18n.metadata import localized_schema
    from movieclaw_downloader.registry import adapters
    from movieclaw_sdk.config_schema import connection_schema

    views = []
    for a in adapters().values():
        schema = localized_schema(connection_schema(a))
        url = schema["properties"]["url"]
        views.append(
            DownloaderTypeView(
                type=a.type,
                title=a.title,
                connection=schema,
                url_label=url.get("title") or t("settings.downloaders.urlLabel"),
                url_placeholder=(url.get("examples") or [""])[0],
                needs_username="username" in schema["properties"],
                help=a.help or url.get("description") or "",
            )
        )
    return ok(views)


@router.get(
    "",
    response_model=ApiResponse[list[DownloaderView]],
    summary="列出已配置的下载器及连接状态",
    operation_id="dl.list",
)
async def list_downloaders(
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[list[DownloaderView]]:
    service = DownloaderConfigService(session)
    rows = await service.list_all()
    return ok([DownloaderView.from_model(r) for r in rows])


@router.get(
    "/tasks",
    response_model=ApiResponse[DownloadTaskListView],
    summary="列出所有下载器里正在跑的任务，以及它们对应哪部片、哪一集",
    operation_id="dl.tasks",
)
async def list_download_tasks(
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloadTaskListView]:
    """把接入的每台 qBittorrent / Transmission 里的任务汇总成一张表。

    每条给出种子名、来自哪个站点、下载进度与速度、剩余时间，以及最关键的
    一层——这个种子是为哪部电影 / 哪几集剧集下的、属于哪条订阅、下完之后有没有
    成功入库。回答「我的剧到底下到哪了」「为什么订阅了却一直没出现在库里」。

    与 dl.list 的区别：那条列的是**下载器本身**（接了几台、地址是什么），
    这条列的是**下载器里的任务**。

    某台下载器连不上时只把那台在 ``sources`` 里标成不可用，其余照常返回，
    不会让整次查询失败。
    """
    from movieclaw_api.services.download_tasks import download_task_snapshot

    snapshot = await download_task_snapshot(session)
    return ok(
        DownloadTaskListView(
            items=[DownloadTaskView(**item) for item in snapshot["items"]],
            sources=[DownloadTaskSourceView(**source) for source in snapshot["sources"]],
        )
    )


@router.get(
    "/{downloader_id}/limits",
    response_model=ApiResponse[DownloaderLimitsView],
    summary="读取下载器的全局限速与任务队列上限",
    operation_id="dl.limits",
)
async def get_downloader_limits(
    downloader_id: int,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloaderLimitsView]:
    """实时读自下载器（限速、备用限速档、队列上限），不在本地落库。

    队列上限（qB 的最大活动种子数 / Transmission 的下载与做种队列）决定
    同时活动的任务数——刷流做种多时任务会撞上上限进排队，从这里可核对。
    """
    from movieclaw_api.services.download_tasks import get_downloader_limits as read_limits

    limits = await read_limits(session, downloader_id)
    return ok(DownloaderLimitsView(**limits.model_dump()))


@router.put(
    "/{downloader_id}/limits",
    response_model=ApiResponse[DownloaderLimitsView],
    summary="设置下载器的全局限速与任务队列上限",
    operation_id="dl.limits.set",
)
async def update_downloader_limits(
    downloader_id: int,
    payload: DownloaderLimitsUpdate,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloaderLimitsView]:
    """写入后回读生效值返回（下载器可能钳制/忽略部分字段）。

    限速传 null 表示取消限速；队列相关字段传 null 表示保持现状。
    """
    from movieclaw_api.services.download_tasks import set_downloader_limits
    from movieclaw_downloader.models import DownloaderLimits

    applied = await set_downloader_limits(
        session, downloader_id, DownloaderLimits(**payload.model_dump())
    )
    return ok(
        DownloaderLimitsView(**applied.model_dump()), message=t("settings.downloaders.limitsSaved")
    )


@router.post(
    "/{downloader_id}/torrents/{info_hash}/replace",
    response_model=ApiResponse[DownloadTaskReplaceView],
    summary="给卡住不动的下载立刻换一个同品质的种子源",
    operation_id="dl.torrent.replace",
)
async def replace_stalled_subscription_download(
    background_tasks: BackgroundTasks,
    downloader_id: int,
    info_hash: str = Path(
        min_length=40,
        max_length=64,
        pattern=r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$",
        description="BT v1（40 位）或 v2（64 位）infohash",
    ),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloadTaskReplaceView]:
    """某个下载长时间没有任何进度（通常是没人做种）时，立刻换一份资源顶上。

    MovieClaw 会到各个站点重新找一份画质规格相同的资源。命令马上返回，真正的
    搜索在后台进行；旧任务会一直保留到新的源真的产生进度，所以不会出现
    「换了个更差的、旧的还删了」的情况。

    只对 MovieClaw 自己投递的订阅任务有意义——外部种子没有工单可以救援。
    """
    from movieclaw_api.services.subscription import request_replacement, run_replacement_search

    normalized_hash = info_hash.lower()
    attempt_id = await request_replacement(
        session,
        downloader_id=downloader_id,
        info_hash=normalized_hash,
    )
    background_tasks.add_task(run_replacement_search, attempt_id, force=True)
    return ok(
        DownloadTaskReplaceView(
            downloader_id=downloader_id,
            info_hash=normalized_hash,
            attempt_id=attempt_id,
        ),
        message=t("download.operations.replacementStarted"),
    )


@router.delete(
    "/{downloader_id}/torrents/{info_hash}",
    response_model=ApiResponse[DownloadTaskDeleteView],
    summary="从下载器里删掉一个种子任务，可选连同已下好的文件一起删",
    operation_id="dl.torrent.delete",
    openapi_extra={"x-cli-dangerous": "destructive"},
)
async def delete_download_task_from_downloader(
    downloader_id: int,
    info_hash: str = Path(
        min_length=40,
        max_length=64,
        pattern=r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$",
        description="BT v1（40 位）或 v2（64 位）infohash",
    ),
    delete_files: bool = Query(
        default=False,
        description="是否同时删除下载器任务对应的数据文件；默认仅移除任务",
    ),
    dry_run: Annotated[
        bool,
        Query(description="只演练：返回任务是否存在、会牵动哪些订阅季集，不删任何东西"),
    ] = False,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloadTaskDeleteView]:
    """把这个任务从下载器移除。

    默认**只删任务、保留已经下载的文件**；确实要连文件一起删才加
    ``delete_files``（删除后不可恢复）。

    如果这个种子是某条订阅投递的，删掉之后那几集会退回「缺资源」状态，
    订阅会重新去找新的资源。
    """
    from movieclaw_api.services.download_tasks import (
        delete_download_task,
        plan_delete_download_task,
    )

    normalized_hash = info_hash.lower()
    if dry_run:
        plan = await plan_delete_download_task(
            session, downloader_id=downloader_id, info_hash=normalized_hash
        )
        return ok(
            DownloadTaskDeleteView(
                downloader_id=downloader_id,
                info_hash=normalized_hash,
                delete_files=delete_files,
                dry_run=True,
                exists=plan.exists,
                title=plan.title,
                manual_intent=plan.manual_intent,
                requeued_units=[list(unit) for unit in plan.requeued_units],
                cancelled_attempts=plan.cancelled_attempts,
            ),
            message=t("download.operations.deletePreview", name=plan.downloader_name),
        )
    await delete_download_task(
        session,
        downloader_id=downloader_id,
        info_hash=normalized_hash,
        delete_files=delete_files,
    )
    return ok(
        DownloadTaskDeleteView(
            downloader_id=downloader_id,
            info_hash=normalized_hash,
            delete_files=delete_files,
        ),
        message=(
            t("download.operations.torrentAndFilesDeleted")
            if delete_files
            else t("download.operations.torrentDeleted")
        ),
    )


@router.get(
    "/{downloader_id}",
    response_model=ApiResponse[DownloaderView],
    summary="获取单个下载器详情",
    operation_id="dl.show",
)
async def get_downloader(
    downloader_id: int,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloaderView]:
    service = DownloaderConfigService(session)
    return ok(DownloaderView.from_model(await service.get(downloader_id)))


@router.post(
    "",
    response_model=ApiResponse[DownloaderView],
    summary="添加一个下载器（保存后异步测试连接）",
    operation_id="dl.add",
)
async def create_downloader_config(
    payload: DownloaderPayload,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloaderView]:
    """保存下载器连接信息，并在后台异步测试连通性。

    接口立即返回，调用方可轮询下载器详情（CLI：mclaw dl show <id>）观察 status 变化：
    verifying → active（可用）/ failed（见 last_error）。
    """
    service = DownloaderConfigService(session)
    row = await service.create(
        name=payload.name,
        client_type=payload.client_type,
        url=payload.url,
        username=payload.username,
        password=payload.password,
        save_path=payload.save_path,
        path_mappings=_mappings_to_rows(payload),
        enabled=payload.enabled,
    )
    assert row.id is not None and row.verification_token is not None
    background_tasks.add_task(verify_downloader, row.id, row.verification_token)
    return ok(DownloaderView.from_model(row), message=t("settings.downloaders.created"))


@router.put(
    "/{downloader_id}",
    response_model=ApiResponse[DownloaderView],
    summary="更新下载器配置（更新后重新测试连接）",
    operation_id="dl.update",
)
async def update_downloader_config(
    downloader_id: int,
    payload: DownloaderPayload,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloaderView]:
    service = DownloaderConfigService(session)
    row = await service.update(
        downloader_id,
        name=payload.name,
        client_type=payload.client_type,
        url=payload.url,
        username=payload.username,
        password=payload.password,
        save_path=payload.save_path,
        path_mappings=_mappings_to_rows(payload),
        enabled=payload.enabled,
    )
    assert row.verification_token is not None
    background_tasks.add_task(verify_downloader, downloader_id, row.verification_token)
    return ok(DownloaderView.from_model(row), message=t("settings.downloaders.updated"))


@router.patch(
    "/{downloader_id}/status",
    response_model=ApiResponse[DownloaderView],
    summary="启用 / 停用下载器",
    operation_id="dl.status.set",
)
async def set_downloader_status(
    downloader_id: int,
    payload: DownloaderStatusUpdate,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloaderView]:
    service = DownloaderConfigService(session)
    row = await service.set_enabled(downloader_id, payload.enabled)
    return ok(DownloaderView.from_model(row))


@router.post(
    "/{downloader_id}/default",
    response_model=ApiResponse[DownloaderView],
    summary="设为默认下载器",
    operation_id="dl.default.set",
)
async def set_default_downloader(
    downloader_id: int,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloaderView]:
    """把该下载器设为默认（一键下载不选目标时投给它），同时取消其他台的默认。

    注意：其他记录的 is_default 也会随之变化，调用方应重新读取列表。"""
    service = DownloaderConfigService(session)
    row = await service.set_default(downloader_id)
    return ok(DownloaderView.from_model(row), message=t("settings.downloaders.defaultSaved"))


@router.post(
    "/{downloader_id}/verify",
    response_model=ApiResponse[DownloaderView],
    summary="手动重新测试连接",
    operation_id="dl.verify",
)
async def reverify_downloader(
    downloader_id: int,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[DownloaderView]:
    """手动触发一次连接测试（如下载器重启后想确认恢复）。

    行为：不存在 → 404；已在测试中 → 409；否则同步占位为 VERIFYING
    并在后台重新测试。"""
    service = DownloaderConfigService(session)
    row = await service.start_verification(downloader_id)
    assert row.verification_token is not None
    background_tasks.add_task(verify_downloader, downloader_id, row.verification_token)
    return ok(DownloaderView.from_model(row), message=t("settings.downloaders.retested"))


@router.delete(
    "/{downloader_id}",
    response_model=ApiResponse[dict],
    summary="删除下载器配置",
    operation_id="dl.delete",
    openapi_extra={"x-cli-dangerous": "confirm"},
)
async def delete_downloader_config(
    downloader_id: int,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[dict]:
    """删除下载器配置。选它做刷流下载器的站点会一并关闭刷流（不删种），
    ``data.boost_disabled_sites`` 返回这些站点的 site_id。"""
    from movieclaw_api.services.ratio_boost import _site_display_name

    service = DownloaderConfigService(session)
    boost_disabled = await service.delete(downloader_id)
    message = t("settings.downloaders.deleted")
    if boost_disabled:
        names = t("common.list.separator").join(
            _site_display_name(site_id) for site_id in boost_disabled
        )
        message = t("settings.downloaders.deletedBoostDisabled", sites=names)
    return ok({"boost_disabled_sites": boost_disabled}, message=message)
