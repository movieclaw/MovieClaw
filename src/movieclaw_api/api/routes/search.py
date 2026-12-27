from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from movieclaw_api.api.deps import (
    require_admin,
    require_login,
    require_search_capability,
    require_subscribe_capability,
)
from movieclaw_api.exceptions import BadRequestException, NotFoundException
from movieclaw_api.i18n import t
from movieclaw_api.i18n.stored import localize_fields, stored_fields, stored_message
from movieclaw_api.schemas.response import ApiResponse, ok
from movieclaw_api.schemas.search import (
    CategoryTabItem,
    PresetTabItem,
    SearchCategoryLabelKey,
    SearchHistoryItem,
    SearchHistoryResultsView,
    SearchPresetListView,
    SearchPresetUpdate,
    SearchResponse,
    SearchStreamDone,
    SearchStreamStart,
    SearchTabItem,
    SiteSearchStatus,
    SiteStreamResult,
    TitleSearchHistoryResultsView,
    TorrentHit,
    TorrentSearchHistoryResultsView,
)
from movieclaw_api.services.auth import Principal
from movieclaw_api.services.search_runs import SearchRunKey, get_search_run_registry
from movieclaw_api.services.site_catalog import SiteCatalogService
from movieclaw_api.services.site_search import (
    also_keywords_of,
    search_all_sites,
    stream_search_all_sites,
)
from movieclaw_api.services.site_visibility import usable_site_ids
from movieclaw_api.settings.schemas import (
    MAX_SEARCH_PRESETS,
    SearchCategoryTab,
    SearchPresetTab,
    SearchTab,
    get_search_tabs,
    save_search_tabs,
)
from movieclaw_db.engine import get_database, get_session
from movieclaw_db.repositories.search_history_repo import SearchHistoryRepository
from movieclaw_tracker.models import TorrentCategory

logger = logging.getLogger("movieclaw_api.search")

router = APIRouter(prefix="/search", tags=["search"])


def _history_owner(principal: Principal) -> int:
    """搜索历史的归属 id：成员用自己的 id，超管/PAT/Agent 共用哨兵 0。"""
    return principal.member_id if principal.member_id is not None else 0


@router.get(
    "/torrents",
    response_model=ApiResponse[SearchResponse],
    summary="跨站点并发搜索种子资源（关键词留空 = 按分类浏览各站种子列表）",
    operation_id="search.torrents",
)
async def search_torrents(
    keyword: str = Query(
        "",
        description="搜索关键词，支持 IMDb ID；留空 = 浏览模式，改拉各站种子列表页",
    ),
    also_keywords: list[str] | None = Query(
        None,
        description=(
            "同搜词（可多值，如片名的英文名/原名）：每站与 keyword 一起搜、按种子合并结果；"
            "去重后连同 keyword 至多 3 个，浏览模式忽略"
        ),
    ),
    categories: list[TorrentCategory] | None = Query(
        None, description="分类组合过滤（可多值：categories=movie&categories=tv）；不传表示不限分类"
    ),
    sites: list[str] | None = Query(None, description="站点子集（可多值）；不传表示全部可用站点"),
    label: str | None = Query(
        None,
        max_length=32,
        description="本次搜索的展示名（分类中文名/自定义分类名），仅用于历史与回显",
    ),
    no_history: bool = Query(False, description="无痕搜索：为 True 时本次搜索不写入搜索历史"),
    poster_mode: bool = Query(
        False,
        description="发起搜索时的图览模式偏好，仅随历史留存，用于点历史重搜/看快照时还原展示模式",
    ),
    page: int = Query(1, ge=1, description="页码（各站点独立分页）"),
    principal: Principal = Depends(require_search_capability),
    session: AsyncSession = Depends(get_session),
    label_key: SearchCategoryLabelKey | None = None,
) -> ApiResponse[SearchResponse]:
    """对「已启用且验证通过」的站点（可用 ``sites`` 圈定子集）并发发起搜索，合并结果后返回。

    单个站点失败（认证过期 / 网络异常等）不影响整体：其结果为空，并在
    ``data.sites[].error`` 里给出可读原因，供前端提示。
    成员的搜索面被其可用站点白名单进一步收窄（服务端强制，勾选绕不过）。

    ``keyword`` 留空即**浏览模式**：不搜索，改按分类拉各站种子列表页
    （站点自身的浏览页排序，通常是最新发布在前），响应结构与搜索完全一致。
    """
    keyword = keyword.strip()
    if label_key:
        label = stored_fields(label_key)["message"]
    also = also_keywords_of(keyword, also_keywords)
    result = await search_all_sites(
        keyword=keyword,
        also_keywords=also,
        categories=categories,
        site_ids=sites,
        label=label,
        page=page,
        allowed_site_ids=await usable_site_ids(session, principal),
    )
    # 浏览模式不写历史：没有关键词的"逛列表"不是一次可复现的搜索，
    # 记进历史只会挤占真正的搜索记录（点回去也无从重放）
    if not no_history and keyword:
        history_id = await _record_history(
            session,
            keyword,
            categories,
            sites,
            label,
            page,
            poster_mode,
            member_id=_history_owner(principal),
            also_keywords=also,
            label_key=label_key,
        )
        if history_id is not None:
            await _save_snapshot(history_id, result.items, result.sites, result.total)
    return ok(
        result.model_copy(
            update={
                "label": stored_message(label or "", label_key) if label_key else label,
                "label_key": label_key,
                "sites": [
                    SiteSearchStatus(**localize_fields(status.model_dump()))
                    for status in result.sites
                ],
            }
        )
    )


async def _record_history(
    session: AsyncSession,
    keyword: str,
    categories: list[TorrentCategory] | None,
    sites: list[str] | None,
    label: str | None,
    page: int,
    poster_mode: bool = False,
    member_id: int = 0,
    also_keywords: list[str] | None = None,
    label_key: str | None = None,
) -> int | None:
    """只在第 1 页记录搜索历史：翻页是同一次搜索的延续，不该重复计数。

    历史记录是辅助功能，写入失败只记日志，绝不影响搜索结果的返回。

    :return: 历史行 id，供搜索完成后回写结果快照；未记录/失败返回 None。
    """
    if page != 1:
        return None
    try:
        return await SearchHistoryRepository(session).record(
            keyword,
            label=label,
            label_key=label_key,
            categories=[c.value for c in categories] if categories else None,
            site_ids=sites,
            poster_mode=poster_mode,
            member_id=member_id,
            also_keywords=also_keywords,
        )
    except Exception:  # noqa: BLE001 —— 历史写入失败不能拖垮搜索本身
        logger.warning("搜索历史写入失败（不影响本次搜索结果）", exc_info=True)
        return None


async def _save_snapshot(
    history_id: int,
    items: list[TorrentHit],
    statuses: list[SiteSearchStatus],
    total: int,
    elapsed_ms: int | None = None,
) -> None:
    """把本次搜索的完整结果集回写到历史行，作为可回看的快照。

    用独立会话而非请求级 session：流式端点在响应开始后才拿到完整结果，
    彼时请求级 session 的生命周期已不可靠。快照是辅助功能，失败只记日志。
    """
    payload = json.dumps(
        {
            "total": total,
            "elapsed_ms": elapsed_ms,
            "items": [item.model_dump(mode="json") for item in items],
            "sites": [status.model_dump(mode="json") for status in statuses],
        },
        ensure_ascii=False,
    )
    try:
        async with get_database().session() as session:
            await SearchHistoryRepository(session).save_snapshot(history_id, payload)
    except Exception:  # noqa: BLE001 —— 快照写入失败不能影响搜索结果的送达
        logger.warning("搜索结果快照写入失败（不影响本次搜索）", exc_info=True)


async def _run_search(
    *,
    keyword: str,
    also: list[str],
    categories: list[TorrentCategory] | None,
    sites: list[str] | None,
    label: str | None,
    page: int,
    poster_mode: bool,
    allowed: set[str] | None,
    owner: int,
    record: bool,
    label_key: str | None = None,
) -> AsyncIterator[tuple[str, str]]:
    """一次后台搜索：记历史 → 逐事件产出（已序列化）→ 走完回写快照。

    在后台运行里执行，与任何请求的生命周期无关，所以历史与快照都用独立会话。
    没走完（停机取消/异常）不写快照——不完整的结果没有留存价值，保留上一份完整快照更有用。
    """
    history_id: int | None = None
    if record:
        async with get_database().session() as session:
            history_id = await _record_history(
                session,
                keyword,
                categories,
                sites,
                label,
                page,
                poster_mode,
                member_id=owner,
                also_keywords=also,
                label_key=label_key,
            )
    collected: list[TorrentHit] = []
    done: SearchStreamDone | None = None
    async for event, payload in stream_search_all_sites(
        keyword=keyword,
        also_keywords=also,
        categories=categories,
        site_ids=sites,
        label=label,
        page=page,
        allowed_site_ids=allowed,
    ):
        if isinstance(payload, SiteStreamResult):
            collected.extend(payload.items)
        elif isinstance(payload, SearchStreamDone):
            done = payload
        if isinstance(payload, SearchStreamStart):
            payload = payload.model_copy(update={"label_key": label_key})
        yield event, payload.model_dump_json()
    if history_id is not None and done is not None:
        await _save_snapshot(history_id, collected, done.sites, done.total, done.elapsed_ms)


_STREAM_HEARTBEAT_SECONDS = 15.0


@router.get(
    "/torrents/stream",
    summary="跨站点流式搜索（SSE）：站点开始/返回结果/失败逐事件实时推送",
    operation_id="workflow.search.torrents.stream",
    openapi_extra={
        "x-cli-hidden": True,
        "x-cli-covered-by": "search torrents",
        "x-cli-stream": {"terminal_events": ["done"]},
    },
)
async def search_torrents_stream(
    keyword: str = Query(
        "",
        description="搜索关键词，支持 IMDb ID；留空 = 浏览模式，改拉各站种子列表页",
    ),
    also_keywords: list[str] | None = Query(
        None,
        description=(
            "同搜词（可多值，如片名的英文名/原名）：每站与 keyword 一起搜、按种子合并结果；"
            "去重后连同 keyword 至多 3 个，浏览模式忽略"
        ),
    ),
    categories: list[TorrentCategory] | None = Query(
        None, description="分类组合过滤（可多值）；不传表示不限分类"
    ),
    sites: list[str] | None = Query(None, description="站点子集（可多值）；不传表示全部可用站点"),
    label: str | None = Query(
        None,
        max_length=32,
        description="本次搜索的展示名（分类中文名/自定义分类名），仅用于历史与回显",
    ),
    no_history: bool = Query(False, description="无痕搜索：为 True 时本次搜索不写入搜索历史"),
    poster_mode: bool = Query(
        False,
        description="发起搜索时的图览模式偏好，仅随历史留存，用于点历史重搜/看快照时还原展示模式",
    ),
    page: int = Query(1, ge=1, description="页码（各站点独立分页）"),
    fresh: bool = Query(
        False,
        description=(
            "要新结果：不复用刚跑完的同一个搜索（重新搜索、单站重试）；同一个搜索正在跑时照样接上"
        ),
    ),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    principal: Principal = Depends(require_search_capability),
    session: AsyncSession = Depends(get_session),
    label_key: SearchCategoryLabelKey | None = None,
) -> StreamingResponse:
    """``/search/torrents`` 的流式版本：以 SSE 逐事件推送搜索过程与结果。

    事件序列 ``start → site_start × N → (site_result | site_error) × N → done``，
    快的站点先出结果，前端边收边渲染，不再被最慢的站点拖住。载荷结构见
    schemas.search 的流式事件段；错误隔离口径与阻塞版一致（单站失败仅产生
    ``site_error`` 事件，不中断整个流）。

    ``keyword`` 留空即浏览模式（按分类拉各站种子列表页），语义与阻塞版一致。

    **搜索在后台跑**（#920）：连接断开不取消搜索，跑完照常回写历史快照。同一个
    搜索（同一用户、同样的词/分类/站点/页码）正在跑或 10 分钟内跑完过，就直接
    接上它、从头回放事件，不再重新打站——离开搜索页再回来、刷新都无缝接上。
    每个事件带 SSE ``id``（从 1 起的序号），断线重连带 ``Last-Event-ID`` 即从其后续传。
    """
    keyword = keyword.strip()
    if label_key:
        label = stored_fields(label_key)["message"]
    also = also_keywords_of(keyword, also_keywords)
    # 站点白名单在流开始前取：流式生成器运行时请求级 session 已不可用
    allowed = await usable_site_ids(session, principal)
    owner = _history_owner(principal)
    # 浏览模式不写历史，口径同阻塞版
    record = not no_history and bool(keyword)
    key = SearchRunKey(
        owner=owner,
        allowed=frozenset(allowed) if allowed is not None else None,
        keyword=keyword,
        also_keywords=tuple(also),
        categories=tuple(sorted(c.value for c in categories or [])),
        site_ids=tuple(sorted(set(sites or []))),
        label=label,
        label_key=label_key,
        page=page,
        record_history=record,
    )
    registry = get_search_run_registry()
    # find 与 start 之间不能有 await：并发的同一个搜索才不会各起一轮；
    # 带 Last-Event-ID 续传时始终优先接回原运行（即使原运行刚跑完且本次带了 fresh=true，
    # 也不应丢弃重打站）
    resume_id = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0
    run = registry.find(key, fresh=fresh and resume_id == 0)
    cursor = 0
    if run is None:
        run = registry.start(
            key,
            _run_search(
                keyword=keyword,
                also=also,
                categories=categories,
                sites=sites,
                label=label,
                label_key=label_key,
                page=page,
                poster_mode=poster_mode,
                allowed=allowed,
                owner=owner,
                record=record,
            ),
        )
    elif resume_id > 0 and resume_id <= len(run.events):
        # 断线续传：只补发客户端还没收到的。新起的运行事件从头编号，不按旧游标跳过
        cursor = resume_id

    async def event_source():
        position = cursor
        while True:
            batch, terminal = await registry.read(
                run, position, timeout_seconds=_STREAM_HEARTBEAT_SECONDS
            )
            for event, data in batch:
                position += 1
                if event in {"start", "site_error", "done"}:
                    data = json.dumps(localize_fields(json.loads(data)), ensure_ascii=False)
                yield f"id: {position}\nevent: {event}\ndata: {data}\n\n"
            if terminal:
                return
            if not batch:
                yield ": heartbeat\n\n"

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            # SSE 反缓冲三件套，缺一都会让事件被攒到连接结束才一次性吐出：
            # no-transform 阻止中间层 gzip（压缩器会攒块，Next 代理/CDN 均受影响）；
            # X-Accel-Buffering 关掉 Nginx 反代的响应缓冲；keep-alive 保持长连接。
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _preset_list_view(tabs: list[SearchTab]) -> SearchPresetListView:
    """把存储层的资源搜索标签转成公开预设视图（str id → 枚举）。"""
    items: list[SearchTabItem] = []
    for tab in tabs:
        if isinstance(tab, SearchCategoryTab):
            items.append(CategoryTabItem(id=TorrentCategory(tab.id), visible=tab.visible))
        else:
            items.append(
                PresetTabItem(
                    id=tab.id,
                    name=tab.name,
                    visible=tab.visible,
                    categories=[TorrentCategory(c) for c in tab.categories],
                    site_ids=tab.site_ids,
                    poster_mode=tab.poster_mode,
                    skip_history=tab.skip_history,
                )
            )
    return SearchPresetListView(presets=items)


def _validate_presets(payload: SearchPresetUpdate) -> None:
    """保存前的业务校验（结构校验已由 Pydantic 完成），全部中文报错。"""
    category_ids = [t.id for t in payload.presets if isinstance(t, CategoryTabItem)]
    if len(category_ids) != len(set(category_ids)):
        raise BadRequestException(message_key="errors.search.duplicateOrder")

    presets = [t for t in payload.presets if isinstance(t, PresetTabItem)]
    if len(presets) > MAX_SEARCH_PRESETS:
        raise BadRequestException(
            message_key="errors.search.presetLimit", params={"limit": MAX_SEARCH_PRESETS}
        )
    preset_ids = [p.id for p in presets]
    if len(preset_ids) != len(set(preset_ids)):
        raise BadRequestException(message_key="errors.search.duplicatePresetId")
    names = [p.name for p in presets]
    if len(names) != len(set(names)):
        dup = next(n for n in names if names.count(n) > 1)
        raise BadRequestException(
            message_key="errors.search.duplicatePresetName", params={"name": dup}
        )

    # 站点存在性：只认站点目录里的 site_id（目录是静态受支持集合）。
    # 站点是否「已配置/可用」不在此校验——预设允许先建后配，搜索时自动跳过不可用站点。
    known_sites = {cfg.site_id for cfg in SiteCatalogService().list_catalog()}
    for preset in presets:
        unknown = [s for s in preset.site_ids if s not in known_sites]
        if unknown:
            raise BadRequestException(
                message_key="errors.search.presetSitesMissing",
                params={
                    "name": preset.name,
                    "sites": {"message_list": unknown, "separator_key": "common.list.separator"},
                },
            )


@router.get(
    "/presets",
    response_model=ApiResponse[SearchPresetListView],
    summary="列出资源搜索的内置分类与自定义站点组合预设",
    operation_id="search.presets.list",
    dependencies=[Depends(require_search_capability)],
)
async def list_search_presets() -> ApiResponse[SearchPresetListView]:
    """返回全量标签的有序列表（含隐藏项）。

    搜索面板据此渲染分类栏（只取 visible=True 的），设置页则完整渲染
    供用户调整。偏好存服务端，跨设备一次保存处处生效。
    """
    return ok(_preset_list_view(await get_search_tabs()))


@router.put(
    "/presets",
    response_model=ApiResponse[SearchPresetListView],
    summary="整体保存资源搜索的分类与站点组合预设",
    operation_id="search.presets.update",
    # 标签栏是全局共享配置（唯一编辑入口在管理员的「资源站点」设置页），
    # 成员可读不可写——写开放给成员会互相覆盖
    dependencies=[Depends(require_admin)],
)
async def update_search_presets(
    payload: SearchPresetUpdate,
) -> ApiResponse[SearchPresetListView]:
    """整体覆盖式保存标签配置，返回保存后的完整列表。

    校验：未知分类/名称超长在请求解析阶段被拒（422）；重复项、超出预设数量
    上限、勾选了不存在的站点报 400；缺失的内置分类由后端按默认可见性自动
    补齐到末尾（前端版本落后时也不丢数据）。
    """
    _validate_presets(payload)
    tabs: list[SearchTab] = []
    for item in payload.presets:
        if isinstance(item, CategoryTabItem):
            tabs.append(SearchCategoryTab(id=item.id.value, visible=item.visible))
        else:
            tabs.append(
                SearchPresetTab(
                    id=item.id,
                    name=item.name,
                    visible=item.visible,
                    categories=[c.value for c in item.categories],
                    site_ids=item.site_ids,
                    poster_mode=item.poster_mode,
                    skip_history=item.skip_history,
                )
            )
    saved = await save_search_tabs(tabs)
    return ok(_preset_list_view(saved), message=t("search.presets.saved"))


@router.get(
    "/history",
    response_model=ApiResponse[list[SearchHistoryItem]],
    summary="获取最近的搜索历史",
    operation_id="search.history.list",
)
async def list_search_history(
    limit: int = Query(10, ge=1, le=50, description="返回关键词组数上限"),
    vertical: Literal["titles", "torrents"] | None = Query(
        None, description="搜索类型；指定后仅在该类型内获取最近关键词组"
    ),
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[list[SearchHistoryItem]]:
    """返回本人指定类型的最近关键词组；省略类型时兼容原有混合列表。"""
    rows = await SearchHistoryRepository(session).list_recent_groups(
        limit,
        member_id=_history_owner(principal),
        vertical={"titles": "media", "torrents": "torrent"}.get(vertical),
    )
    return ok([SearchHistoryItem.from_model(r) for r in rows])


@router.get(
    "/history/{history_id}/results",
    response_model=ApiResponse[SearchHistoryResultsView],
    summary="读取一条历史搜索保存的影视条目或种子结果",
    operation_id="search.history.get-results",
)
async def get_search_history_results(
    history_id: int,
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SearchHistoryResultsView]:
    """返回历史行最近一次完整结果；``vertical`` 决定结果结构。

    前端点历史记录先渲染快照（秒开、不打扰站点），页顶提示条告知快照年龄，
    需要新数据时再「重新搜索」。历史不存在或尚无快照均报 404，前端据此
    回退为直接发起实时搜索。
    """
    repo = SearchHistoryRepository(session)
    row = await repo.get_by_id(history_id)
    if row is None or row.member_id != _history_owner(principal):
        raise NotFoundException(message_key="errors.search.historyMissing")
    if not row.snapshot_json or row.snapshot_at is None:
        raise NotFoundException(message_key="errors.search.historySnapshotMissing")
    data = json.loads(row.snapshot_json)
    assert row.id is not None  # 从库里读出的记录必有主键
    if row.vertical == "torrent":
        # 资源搜索权限在回放历史时仍需检查，不能用历史快照绕过成员能力开关。
        await require_search_capability(principal)
        return ok(
            TorrentSearchHistoryResultsView(
                history_id=row.id,
                keyword=row.keyword,
                also_keywords=repo.parse_snapshot(row.also_keywords_json) or None,
                label=stored_message(row.label or "", row.label_key)
                if row.label_key
                else row.label,
                label_key=row.label_key,
                categories=repo.parse_snapshot(row.categories_json),
                site_ids=repo.parse_snapshot(row.site_ids_json),
                snapshot_at=row.snapshot_at,
                total=data["total"],
                elapsed_ms=data.get("elapsed_ms"),
                items=data["items"],
                sites=localize_fields(data["sites"]),
            )
        )
    if row.vertical == "media":
        await require_subscribe_capability(principal)
        return ok(
            TitleSearchHistoryResultsView(
                history_id=row.id,
                keyword=row.keyword,
                snapshot_at=row.snapshot_at,
                total=data["total"],
                items=data["items"],
            )
        )
    raise NotFoundException(message_key="errors.search.historyKindUnsupported")


@router.delete(
    "/history/{history_id}",
    response_model=ApiResponse[None],
    summary="删除单条搜索历史",
    operation_id="search.history.delete",
    openapi_extra={"x-cli-dangerous": "confirm"},
)
async def delete_search_history(
    history_id: int,
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[None]:
    deleted = await SearchHistoryRepository(session).delete_by_id(
        history_id, member_id=_history_owner(principal)
    )
    if not deleted:
        raise NotFoundException(message_key="errors.search.historyMissing")
    return ok(None, message=t("search.presets.deleted"))


@router.delete(
    "/history",
    response_model=ApiResponse[None],
    summary="清空搜索历史",
    operation_id="search.history.clear",
    openapi_extra={"x-cli-dangerous": "confirm"},
)
async def clear_search_history(
    vertical: Literal["titles", "torrents"] | None = Query(
        None, description="仅清空指定搜索类型；省略时清空本人全部搜索历史"
    ),
    principal: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[None]:
    count = await SearchHistoryRepository(session).clear(
        member_id=_history_owner(principal),
        vertical={"titles": "media", "torrents": "torrent"}.get(vertical),
    )
    return ok(None, message=t("search.history.cleared", count=count))
