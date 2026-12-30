"""「站点取种 → 提交下载器」的公共编排，手动下载与订阅自动投递共用。

流程固定四步：
1. 选定**默认且可用**的下载器（is_default + enabled + 连接测试通过）；
2. 确定保存目录并守门。目录三级取值：调用方给的 ``save_path``（媒体库推导的
   入库路径）> 下载器配置的默认目录 > 下载器自身默认目录。界面上配置的路径
   一律是 **movieclaw 视角**；下载器与 movieclaw 不在同一容器/主机时两边看到
   的路径不同，提交前按下载器配置的路径映射（``path_mappings``，最长前缀优先）
   翻译成下载器视角。**守门**：配了映射但目录不被任何映射覆盖 → 拒绝提交
   （投出去会落进下载器容器内的"黑洞"路径，movieclaw 永远看不到完成的文件）；
3. 通过站点访问管理器拿到已认证的站点客户端，用 download_url 取回 .torrent 字节
   （PT 站点的种子必须带登录态才能下载，不能把 URL 直接丢给下载器）；
4. 提交。幂等：种子已存在时不报错，结果里以 already_exists 标记。

错误统一抛 AppException 子类，消息为可读中文——API 路由直接透传给前端展示，
订阅投递路径捕获后进活动台账，两边都不需要再翻译。
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import httpx
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from movieclaw_api import hooks
from movieclaw_api.exceptions import BadRequestException, UpstreamServiceException, exception_fields
from movieclaw_api.i18n.stored import exception_reference, keyed_error
from movieclaw_api.services.site_access import SiteUnavailableError, get_site_access
from movieclaw_db.models import (
    DownloaderClient,
    DownloadHint,
    ManualDownloadIntent,
    SiteTorrent,
    utcnow,
)
from movieclaw_db.models.manual_download_intent import MANUAL_DOWNLOAD_INTENT_TTL
from movieclaw_db.models.site_credential import ConfigStatus
from movieclaw_db.repositories.downloader_repo import DownloaderRepository
from movieclaw_downloader.exceptions import TorrentParseError
from movieclaw_downloader.factory import create_downloader
from movieclaw_downloader.models import DownloaderConfig, DownloadRequest, SubmitResult
from movieclaw_downloader.torrent import compute_info_hash, parse_magnet_info_hash
from movieclaw_enrich import enrich
from movieclaw_matcher.seasons import SeasonMapping
from movieclaw_media.models import MediaKind
from movieclaw_net import (
    ProxyMode,
    browser_tls_context,
    build_async_http_transport,
    env_proxy_url,
    get_egress_config,
)

if TYPE_CHECKING:
    from movieclaw_api.services.library.resolve import ResolveCandidate

logger = logging.getLogger("movieclaw_api.torrent_submit")

# 身份锚的兜底存活窗口：正常下载远短于此；超窗仍未被入库消费的锚基本是
# 任务已从下载器删除的孤儿行，锚定新下载时顺带清理，避免无限累积
_INTENT_STALE_AFTER = MANUAL_DOWNLOAD_INTENT_TTL

# 直投公开 .torrent URL 的安全护栏（与 image_proxy 同口径防 SSRF）
_DIRECT_STANDARD_PORTS = {"http": 80, "https": 443}
_DIRECT_TORRENT_MAX_BYTES = 10 * 1024 * 1024
_DIRECT_TORRENT_MAX_REDIRECTS = 3
_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
_DIRECT_USER_AGENT = "MovieClaw/1.0"

# 408（请求超时）与 429（限流）属瞬态上游故障，不应归类为下载链接失效
_TRANSIENT_CLIENT_STATUSES = frozenset({408, 429})
_SENSITIVE_QUERY_RE = re.compile(r"([?&](?:passkey|sign)=)[^&\s'\"]+", re.IGNORECASE)


class TorrentFetchClientError(UpstreamServiceException):
    """站点取种返回 4xx（非 408/429）且刷新链接重试后仍失败。

    作为 ``UpstreamServiceException`` 子类，对 HTTP API 调用方保持既有 502 契约；
    同时通过 ``upstream_status_code`` 保留站点返回的 4xx 状态码，供订阅投递恢复层
    区分「链接失效/种子不存在」与瞬态网络/下载器故障。
    """

    def __init__(self, *args, upstream_status_code: int, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.upstream_status_code = upstream_status_code


def _http_status_code(exc: BaseException) -> int | None:
    cur: BaseException | None = exc
    for _ in range(5):
        if isinstance(cur, httpx.HTTPStatusError) and cur.response is not None:
            return cur.response.status_code
        cur = cur.__cause__
        if cur is None:
            break
    return None


def _is_link_invalid_error(exc: BaseException) -> bool:
    status = _http_status_code(exc)
    return status is not None and 400 <= status < 500 and status not in _TRANSIENT_CLIENT_STATUSES


def _extract_torrent_id_from_url(url: str) -> str | None:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    ids = parse_qs(parsed.query).get("id")
    if ids and ids[0]:
        return ids[0]
    return None


def _redact_fetch_error(exc: BaseException) -> str:
    return _SENSITIVE_QUERY_RE.sub(r"\1***", str(exc))


async def _find_site_torrent(
    session: AsyncSession,
    *,
    site_id: str,
    torrent_id: str | None,
    download_url: str,
) -> SiteTorrent | None:
    if torrent_id:
        row = (
            await session.execute(
                select(SiteTorrent).where(
                    SiteTorrent.site_id == site_id,
                    SiteTorrent.torrent_id == torrent_id,
                )
            )
        ).scalar_one_or_none()
        if row is not None:
            return row
    return (
        await session.execute(
            select(SiteTorrent).where(
                SiteTorrent.site_id == site_id,
                SiteTorrent.download_url == download_url,
            )
        )
    ).scalar_one_or_none()


async def _fetch_site_torrent_bytes(
    session: AsyncSession,
    *,
    site,
    site_id: str,
    download_url: str,
    torrent_id: str | None = None,
    detail_url: str | None = None,
    torrent_title: str | None = None,
    on_url_refreshed: Callable[[str], None] | None = None,
) -> bytes:
    """从站点取回 .torrent 字节；遇 4xx 链接失效时自动刷新链接并重试一次。

    刷新顺序按站点请求代价从低到高：
    1. 本地快照（``SiteTorrent.download_url`` 可能已被近期同步/搜索刷新，零请求）；
    2. 详情页（``site.get_torrent_detail``，NexusPHP 详情页常提供长期 passkey 链接）；
    3. 站点重搜兜底（``site.search``，按标题找回同 ``torrent_id`` 的新链接）。
    """
    last_exc: Exception
    try:
        return await site.download_torrent(download_url)
    except Exception as initial_exc:
        if not _is_link_invalid_error(initial_exc):
            raise UpstreamServiceException(
                message_key="errors.torrent.fetchFailed",
                params={"id": site_id, "error": _redact_fetch_error(initial_exc)},
            ) from initial_exc
        initial_status = _http_status_code(initial_exc) or 404
        last_exc = initial_exc

    resolved_tid = torrent_id or _extract_torrent_id_from_url(download_url)
    snapshot = await _find_site_torrent(
        session, site_id=site_id, torrent_id=resolved_tid, download_url=download_url
    )
    if resolved_tid is None and snapshot is not None:
        resolved_tid = snapshot.torrent_id

    tried_urls: set[str] = {download_url}
    saw_transient = False

    async def _try_fresh_url(fresh_url: str, source_label: str) -> bytes | None:
        nonlocal last_exc, saw_transient
        if not fresh_url or fresh_url in tried_urls:
            return None
        tried_urls.add(fresh_url)
        try:
            data = await site.download_torrent(fresh_url)
        except Exception as retry_exc:
            last_exc = retry_exc
            if not _is_link_invalid_error(retry_exc):
                saw_transient = True
            return None
        if snapshot is not None and snapshot.download_url != fresh_url:
            snapshot.download_url = fresh_url
            snapshot.updated_at = utcnow()
            session.add(snapshot)
            await session.commit()
        if on_url_refreshed is not None:
            on_url_refreshed(fresh_url)
        logger.info(
            "站点 %s 种子 %s 原下载链接返回 HTTP %s，已刷新链接并取种成功（来源=%s）",
            site_id,
            resolved_tid or "unknown",
            initial_status,
            source_label,
        )
        return data

    # 1. 本地快照可能已被同步/搜索刷新
    if snapshot is not None and snapshot.download_url:
        data = await _try_fresh_url(snapshot.download_url, "snapshot")
        if data is not None:
            return data

    from movieclaw_tracker.exceptions import TrackerAuthError, TrackerParseError

    # 2. 详情页刷新（优先长期 passkey 链接）
    get_detail = getattr(site, "get_torrent_detail", None)
    detail_target = (
        detail_url or (snapshot.detail_url if snapshot is not None else None) or resolved_tid
    )
    if callable(get_detail) and detail_target:
        detail = None
        try:
            detail = await get_detail(detail_target)
        except NotImplementedError:
            detail = None
        except Exception as detail_exc:
            if not _is_link_invalid_error(detail_exc) and not isinstance(
                detail_exc, (TrackerAuthError, TrackerParseError)
            ):
                saw_transient = True
            logger.warning(
                "站点 %s 种子 %s 下载链接失效（HTTP %s），拉取详情页刷新失败：%s",
                site_id,
                resolved_tid or "unknown",
                initial_status,
                _redact_fetch_error(detail_exc),
            )
        if detail is not None and detail.download_url:
            data = await _try_fresh_url(detail.download_url, "detail")
            if data is not None:
                return data

    # 3. 站点重搜兜底
    search_fn = getattr(site, "search", None)
    keyword = (torrent_title or (snapshot.title if snapshot is not None else "") or "").strip()
    if callable(search_fn) and resolved_tid and keyword:
        from movieclaw_tracker.models import SearchQuery

        search_res = None
        try:
            search_res = await search_fn(SearchQuery(keyword=keyword, page=1))
        except Exception as search_exc:
            if not _is_link_invalid_error(search_exc) and not isinstance(
                search_exc, (TrackerAuthError, TrackerParseError)
            ):
                saw_transient = True
            logger.warning(
                "站点 %s 种子 %s 下载链接失效（HTTP %s），重新搜索刷新失败：%s",
                site_id,
                resolved_tid,
                initial_status,
                _redact_fetch_error(search_exc),
            )
        if search_res is not None:
            for item in getattr(search_res, "items", None) or ():
                if item.torrent_id == resolved_tid and item.download_url:
                    data = await _try_fresh_url(item.download_url, "search")
                    if data is not None:
                        return data
                    break

    if saw_transient:
        raise UpstreamServiceException(
            message_key="errors.torrent.fetchFailed",
            params={"id": site_id, "error": _redact_fetch_error(last_exc)},
        ) from last_exc
    final_status = _http_status_code(last_exc) or initial_status
    raise TorrentFetchClientError(
        upstream_status_code=final_status,
        message_key="errors.torrent.fetchFailed",
        params={"id": site_id, "error": _redact_fetch_error(last_exc)},
    ) from last_exc


async def _resolve_direct_host_ips(host: str) -> list[str]:
    """解析主机名对应的全部 IP；抽成独立函数便于测试注入。"""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _resolve_direct_proxy_url() -> str | None:
    """解析直投 .torrent 拉取的出口代理地址，遵循已配置的 egress 代理策略。

    直投面向任意公开种子域名，不归属固定内置服务标签；原先使用
    ``egress_transport("default")`` / ``resolve_proxy_url("default")`` 时，
    由于 ``"default"`` 不在 ``proxy_services`` 内，会始终返回 ``None`` 并绕过代理。
    此处按 ``get_egress_config()`` 的全局模式决策：``OFF`` 强制直连、``MANUAL``
    走配置的 ``proxy_url``、``ENV`` 读取环境代理，保证传输层与 SSRF 校验口径一致。
    """
    cfg = get_egress_config()
    if cfg.proxy_mode is ProxyMode.OFF:
        return None
    if cfg.proxy_mode is ProxyMode.MANUAL:
        return cfg.proxy_url.strip() or None
    return env_proxy_url()


_UNSET = object()


def _build_direct_http_client(*, proxy_url: str | None | object = _UNSET) -> httpx.AsyncClient:
    """构造直投 .torrent 拉取客户端（禁用自动重定向，逐跳重验，遵循 egress 代理策略）。"""
    effective_proxy = _resolve_direct_proxy_url() if proxy_url is _UNSET else proxy_url
    assert effective_proxy is None or isinstance(effective_proxy, str)
    return httpx.AsyncClient(
        timeout=20.0,
        follow_redirects=False,
        trust_env=False,
        transport=build_async_http_transport(
            proxy=effective_proxy,
            verify=browser_tls_context(),
            trust_env=False,
        ),
    )


async def _validate_direct_torrent_url(url: str, *, proxy_url: str | None | object = _UNSET) -> str:
    """校验单个公开 .torrent URL（含重定向每一跳）：仅公网 http/https 标准端口，禁 IP 与内网。"""
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise BadRequestException(message_key="errors.torrent.directUrlInvalid") from exc
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme not in _DIRECT_STANDARD_PORTS
        or not host
        or parsed.username
        or parsed.password
    ):
        raise BadRequestException(message_key="errors.torrent.directUrlInvalid")
    try:
        port = parsed.port
    except ValueError as exc:
        raise BadRequestException(message_key="errors.torrent.directPortInvalid") from exc
    if port not in (None, _DIRECT_STANDARD_PORTS[parsed.scheme]):
        raise BadRequestException(message_key="errors.torrent.directPortInvalid")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise BadRequestException(message_key="errors.torrent.directIpForbidden")
    effective_proxy = _resolve_direct_proxy_url() if proxy_url is _UNSET else proxy_url
    if effective_proxy is not None:
        return host
    try:
        addresses = await _resolve_direct_host_ips(host)
    except (socket.gaierror, OSError) as exc:
        raise UpstreamServiceException(
            message_key="errors.torrent.directDnsFailed", params={"host": host}
        ) from exc
    if not addresses:
        raise UpstreamServiceException(
            message_key="errors.torrent.directDnsFailed", params={"host": host}
        )
    for address in addresses:
        addr = ipaddress.ip_address(address)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        if addr in _FAKE_IP_NET:
            continue
        if not addr.is_global:
            logger.warning("拒绝直投解析到内网地址的种子域名：%s -> %s", host, address)
            raise BadRequestException(message_key="errors.torrent.directPrivateAddress")
    return host


def _format_direct_fetch_error(exc: httpx.HTTPError) -> str:
    """把 httpx 异常整理为非空可读说明，避免 TimeoutException 等空 str(exc) 造成空白提示。"""
    if isinstance(exc, httpx.HTTPStatusError):
        reason = (exc.response.reason_phrase or "").strip()
        code = exc.response.status_code
        return f"HTTP {code} {reason}" if reason else f"HTTP {code}"
    detail = str(exc).strip()
    if detail:
        return detail
    cause = str(exc.__cause__).strip() if exc.__cause__ else ""
    if cause:
        return f"{type(exc).__name__}: {cause}"
    return type(exc).__name__


async def _fetch_direct_torrent_bytes(url: str) -> bytes:
    """服务端安全拉取公开 .torrent 文件，逐跳防 SSRF、限 10 MiB 并校验 bencode。"""
    current = url
    proxy_url = _resolve_direct_proxy_url()
    await _validate_direct_torrent_url(current, proxy_url=proxy_url)
    async with _build_direct_http_client(proxy_url=proxy_url) as client:
        try:
            for hop in range(_DIRECT_TORRENT_MAX_REDIRECTS + 1):
                if hop > 0:
                    await _validate_direct_torrent_url(current, proxy_url=proxy_url)
                async with client.stream(
                    "GET",
                    current,
                    headers={"User-Agent": _DIRECT_USER_AGENT},
                ) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise BadRequestException(message_key="errors.torrent.directUrlInvalid")
                        try:
                            current = str(httpx.URL(current).join(location))
                        except httpx.InvalidURL as exc:
                            raise BadRequestException(
                                message_key="errors.torrent.directUrlInvalid"
                            ) from exc
                        continue
                    response.raise_for_status()
                    declared = response.headers.get("content-length")
                    if (
                        declared
                        and declared.isdigit()
                        and int(declared) > _DIRECT_TORRENT_MAX_BYTES
                    ):
                        raise BadRequestException(message_key="errors.torrent.directSizeLimit")
                    chunks: list[bytes] = []
                    size = 0
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > _DIRECT_TORRENT_MAX_BYTES:
                            raise BadRequestException(message_key="errors.torrent.directSizeLimit")
                        chunks.append(chunk)
                    data = b"".join(chunks)
                    try:
                        compute_info_hash(data)
                    except TorrentParseError as exc:
                        raise BadRequestException(
                            message_key="errors.torrent.directInvalidTorrent"
                        ) from exc
                    return data
            raise BadRequestException(message_key="errors.torrent.directTooManyRedirects")
        except (BadRequestException, UpstreamServiceException):
            raise
        except httpx.HTTPError as exc:
            raise UpstreamServiceException(
                message_key="errors.torrent.directFetchFailed",
                params={"error": _format_direct_fetch_error(exc)},
            ) from exc


@dataclass(frozen=True)
class ManualTargetResolution:
    """手动种子识别的只读结论。

    预检只负责把搜索结果的标题收敛为 TMDB 身份，不创建媒体条目也不提前
    选择目录。真正提交时会按该 TMDB 锚再次路由并建档，避免前端预检结果
    过期或被篡改后错误投递。
    """

    tmdb_id: int | None
    candidates: list[ResolveCandidate]


async def resolve_manual_target(
    *, kind: str, title: str, year: int, subtitle: str | None = None
) -> ManualTargetResolution:
    """收敛手动搜索结果的身份，副标题中的中文名仅作失败后的备选查询词。"""
    from movieclaw_api.services.library.resolve import LocalEvidence, resolve_with_candidates
    from movieclaw_api.services.media_discover import get_tmdb_client

    subtitle_attrs = enrich(subtitle or "") if subtitle else None
    alt_title = subtitle_attrs.titles_zh[0] if subtitle_attrs and subtitle_attrs.titles_zh else None
    outcome = await resolve_with_candidates(
        get_tmdb_client(),
        MediaKind(kind),
        LocalEvidence(title=title, year=year, alt_title=alt_title),
    )
    return ManualTargetResolution(tmdb_id=outcome.tmdb_id, candidates=outcome.candidates)


@dataclass(frozen=True)
class HintCandidate:
    """按搜索词检索到的一个 TMDB 候选（电影/剧集混排，自带类型与海报）。"""

    tmdb_id: int
    kind: str
    title: str
    year: int | None
    poster_url: str | None


# 搜索词候选的展示上限：给用户点选的是「这是哪部」，几条足以覆盖同名/续作，
# 再多就成了让人翻列表
_HINT_CANDIDATES_MAX = 6


async def search_hint_candidates(hint: str) -> list[HintCandidate]:
    """用搜索词检索 TMDB（multi 搜索，电影剧集混排），作为自动识别失败时的候选。

    种子命名乱码/拼音时种子标题靠不住，但用户是搜了这个词才看到这条结果的，
    搜索词本身就是最好的线索。这里**只给候选、不下结论**——关键词可能宽泛
    （「流浪地球」同时召回一、二两部），必须由用户点选确认。

    复用发现页搜索（十分钟缓存）：用户点选后预检会带同一搜索词重求候选做
    校验，缓存让第二次几乎零成本。检索失败不影响弹窗其余功能，返回空列表。
    """
    from movieclaw_api.services.media_discover import get_media_service

    try:
        items = await get_media_service().search(hint)
    except Exception:  # noqa: BLE001 -- 候选只是辅助，TMDB 不可用时退化为手选目录
        logger.warning("按搜索词「%s」检索 TMDB 候选失败，将只提供手选目录", hint, exc_info=True)
        return []
    return [
        HintCandidate(
            tmdb_id=int(item.id),
            kind=item.type.value,
            title=item.title,
            year=item.year,
            poster_url=item.poster_url or None,
        )
        for item in items
        if item.type is not None and item.id.isdigit()
    ][:_HINT_CANDIDATES_MAX]


def _best_match(
    path: str, mappings: list[dict[str, str]], *, source_key: str, target_key: str
) -> tuple[str, str] | None:
    """在映射表里找 path 的最长前缀命中，返回（命中前缀, 对端前缀）。

    前缀必须落在路径分隔符边界上（``/data/downloads`` 不会误配
    ``/data/downloads2``）；无命中返回 None。source_key/target_key
    决定翻译方向（local→remote 或 remote→local）。
    """
    best: tuple[str, str] | None = None
    for mapping in mappings:
        source = (mapping.get(source_key) or "").rstrip("/")
        target = (mapping.get(target_key) or "").rstrip("/")
        if not source or not target:
            continue
        if (path == source or path.startswith(source + "/")) and (
            best is None or len(source) > len(best[0])
        ):
            best = (source, target)
    return best


def translate_save_path(path: str | None, mappings: list[dict[str, str]] | None) -> str | None:
    """把 movieclaw 视角的保存目录翻译成下载器视角（最长前缀匹配）。

    映射形如 ``[{"local": "/data/downloads", "remote": "/downloads"}]``。
    未命中任何映射时原样返回——视角一致的部署（映射为空）零影响；
    配了映射却未覆盖的路径由 ``mapping_covers`` 在提交前拦截。
    """
    if not path or not mappings:
        return path
    best = _best_match(path, mappings, source_key="local", target_key="remote")
    if best is None:
        return path
    local, remote = best
    return remote + path[len(local) :]


def translate_to_local(path: str | None, mappings: list[dict[str, str]] | None) -> str | None:
    """反向翻译：把下载器上报的路径翻译回 movieclaw 视角（最长前缀匹配）。

    救援巡检核验落点用。未命中原样返回（视角一致部署）。
    """
    if not path or not mappings:
        return path
    best = _best_match(path, mappings, source_key="remote", target_key="local")
    if best is None:
        return path
    remote, local = best
    return local + path[len(remote) :]


def mapping_covers(path: str, mappings: list[dict[str, str]]) -> bool:
    """movieclaw 视角的路径是否被某条映射的 local 前缀覆盖。"""
    return _best_match(path, mappings, source_key="local", target_key="remote") is not None


def _resolve_save_path_for_downloader(
    row: DownloaderClient, save_path: str | None
) -> tuple[str | None, str | None]:
    """路径映射守门与翻译，返回 (movieclaw 视角目录, 下载器视角目录)。"""
    effective_save_path = save_path or row.save_path
    if (
        effective_save_path
        and row.path_mappings
        and not mapping_covers(effective_save_path, row.path_mappings)
    ):
        raise BadRequestException(
            message_key="errors.torrent.pathUnmapped",
            params={"path": effective_save_path, "name": row.name},
        )
    submit_save_path = translate_save_path(effective_save_path, row.path_mappings)
    return effective_save_path, submit_save_path


async def _resolve_downloader(
    session: AsyncSession,
    *,
    downloader_id: int | None,
    route_hint: hooks.DownloaderQuery | None,
) -> DownloaderClient:
    """选定可用下载器：显式指定时直接校验，缺省走 pick_downloader。"""
    if downloader_id is not None:
        row = await session.get(DownloaderClient, downloader_id)
        if row is None:
            raise BadRequestException(
                message_key="errors.torrent.downloaderMissing", params={"id": downloader_id}
            )
        if not row.enabled or row.status != ConfigStatus.ACTIVE:
            raise BadRequestException(
                message_key="errors.torrent.downloaderUnavailable", params={"name": row.name}
            )
    else:
        row = await pick_downloader(session, route_hint)
    if row is None:
        raise BadRequestException(message_key="errors.torrent.defaultDownloaderMissing")
    return row


async def _dispatch_to_downloader(
    session: AsyncSession,
    row: DownloaderClient,
    *,
    request: DownloadRequest,
    submit_save_path: str | None,
    effective_save_path: str | None,
    save_path: str | None,
    subtitle: str | None,
    site_id: str | None,
    category: str,
    select_units: set[tuple[int, int]] | None = None,
    known_seasons: Collection[int] | None = None,
    season_mapping: SeasonMapping | None = None,
    before_submit=None,
    selection_owner: str | None = None,
    before_resume=None,
    strict_selection: bool = False,
) -> tuple[SubmitResult, DownloaderClient]:
    """公共提交内核：实例化下载器、幂等提交、失效入库概览缓存、刷流接管与落下载线索。"""
    repo = DownloaderRepository(session)
    config = DownloaderConfig(
        type=row.client_type,
        url=row.url,
        username=row.username,
        password=repo.decrypted_password(row),
    )
    downloader = create_downloader(config)
    try:
        if before_submit is not None:
            info_hash = (
                compute_info_hash(request.torrent_bytes)
                if request.torrent_bytes is not None
                else parse_magnet_info_hash(request.magnet or "")
            )
            await before_submit(info_hash, row.id)
        submit_result = await downloader.submit(request)
        # 下载器里多了一颗种子：入库用的下载器概览缓存作废，落盘后第一轮巡检就能认出它
        from movieclaw_api.services.acquisition_ingest import invalidate_downloader_briefs

        invalidate_downloader_briefs()
        if selection_owner and select_units and submit_result.info_hash and not strict_selection:
            submit_result = await apply_strict_file_selection(
                downloader,
                submit_result,
                select_units,
                known_seasons=known_seasons,
                season_mapping=season_mapping,
                owner=selection_owner,
                before_resume=before_resume,
            )
        elif (
            strict_selection
            and selection_owner
            and select_units
            and submit_result.info_hash
            and not submit_result.already_exists
        ):
            submit_result = await _apply_strict_to_new_task(
                downloader,
                submit_result,
                select_units,
                known_seasons=known_seasons,
                season_mapping=season_mapping,
                owner=selection_owner,
            )
        elif submit_result.already_exists and category != "movieclaw-boost":
            submit_result = await _reclaim_boost_task(
                session, downloader, submit_result, save_path=submit_save_path
            )
        elif not submit_result.already_exists and select_units and submit_result.info_hash:
            submit_result = await _apply_file_selection(
                downloader,
                submit_result,
                select_units,
                known_seasons=known_seasons,
                season_mapping=season_mapping,
            )
    except Exception as exc:
        from movieclaw_api.services.subscription.file_selection import UnsatisfiableSelection
        from movieclaw_api.services.subscription.smart_submission import SubmissionRejected

        if isinstance(exc, UnsatisfiableSelection | SubmissionRejected):
            raise
        raise UpstreamServiceException(
            message_key="errors.torrent.submitFailed",
            params={"name": row.name, "error": exception_reference(exc)},
        ) from exc
    finally:
        await downloader.close()

    if submit_save_path != effective_save_path:
        dir_text = f"{effective_save_path} →（映射）{submit_save_path}"  # i18n-ignore: log
    else:
        dir_text = effective_save_path or "（下载器默认）"  # i18n-ignore: log
    logger.info(
        "种子已提交到下载器「%s」：site=%s name=%s hash=%s 已存在=%s 目录=%s",
        row.name,
        site_id or "direct",
        submit_result.name,
        submit_result.info_hash,
        submit_result.already_exists,
        dir_text,
    )

    if save_path and subtitle and subtitle.strip():
        try:
            await _upsert_hint(
                session, save_path=save_path, subtitle=subtitle.strip(), site_id=site_id
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "下载线索写入失败（目录 %s），副标题识别信号将缺失", save_path, exc_info=True
            )
    return submit_result, row


async def submit_torrent(
    session: AsyncSession,
    *,
    site_id: str,
    download_url: str | None,
    tags: list[str],
    save_path: str | None = None,
    subtitle: str | None = None,
    downloader_id: int | None = None,
    category: str = "movieclaw",
    select_units: set[tuple[int, int]] | None = None,
    known_seasons: Collection[int] | None = None,
    season_mapping: SeasonMapping | None = None,
    before_submit=None,
    selection_owner: str | None = None,
    route_hint: hooks.DownloaderQuery | None = None,
    before_resume=None,
    strict_selection: bool = False,
    torrent_id: str | None = None,
    detail_url: str | None = None,
    torrent_title: str | None = None,
    on_url_refreshed: Callable[[str], None] | None = None,
) -> tuple[SubmitResult, DownloaderClient]:
    """从站点取回种子并提交到下载器，返回（提交结果, 所用下载器记录）。

    tags 用于区分来源（如手动 movieclaw-manual / 订阅 movieclaw-sub），
    方便用户在下载器里筛选。save_path 由调用方按媒体库推导（缺省回落
    下载器配置的默认目录）。subtitle 是种子副标题：与库推导的 save_path
    同时在场时落一条 download_hint，供扫描器识别时取用（副标题里的中文
    片名是拼音命名种子唯一可用的查询词）——调用方只在 save_path 为
    **条目级**目录时传入，锚到库主根会波及根下所有文件。
    downloader_id 指定投递目标（手动下载配了多台按需分流用）；缺省仍走
    默认下载器——订阅投递路径不传该参数，行为不变。
    category 是下载器分类：媒体下载固定 movieclaw；刷流传 movieclaw-boost
    与媒体任务隔离（不进监听导入的视野）。
    select_units 非空时启用**选择性下载**：种子以暂停态提交，按文件清单
    只保留覆盖这些 (季, 集) 单元的文件，其余标记不下载后恢复——整季包
    只补缺口集用。known_seasons 是条目真实存在的季号，借给规划器做季号
    守卫；season_mapping 是条目的站点季号映射（issue #1155），让站点 S02
    的文件能对上订阅在等的 (1, 13)。规划或写入失败默认回退全量下载，
    绝不影响投递本身。

    ``strict_selection``（需同时给 ``selection_owner`` 作任务标签）：带订阅上限的
    订阅用，整包可能是上千集，"多下几个 GB 只是浪费"的前提不再成立。全新任务的
    文件取舍走严格路径：规划不出结论、写入失败都**不回落全量**，抛错让投递退回
    队列重试，刚加进来的暂停任务一并移除。已存在的任务照旧不碰。
    """
    if not download_url:
        raise BadRequestException(message_key="errors.torrent.downloadUrlMissing")

    # 1. 选下载器（显式指定时不经过钩子，保持既有契约；先于取种避免白打站点请求）
    if downloader_id is not None:
        row = await session.get(DownloaderClient, downloader_id)
        if row is None:
            raise BadRequestException(
                message_key="errors.torrent.downloaderMissing", params={"id": downloader_id}
            )
        if not row.enabled or row.status != ConfigStatus.ACTIVE:
            raise BadRequestException(
                message_key="errors.torrent.downloaderUnavailable", params={"name": row.name}
            )
    else:
        row = await pick_downloader(session, route_hint)
    if row is None:
        raise BadRequestException(message_key="errors.torrent.defaultDownloaderMissing")

    # 2. 保存目录与路径映射守门
    effective_save_path, submit_save_path = _resolve_save_path_for_downloader(row, save_path)

    # 3. 站点取种：站点不可用（未配置/停用/未验证）是配置问题，站点请求失败是上游问题；
    # 遇 4xx 时效签名失效会自动从快照/详情页/搜索刷新链接并重试
    try:
        site = await get_site_access().get(site_id)
    except SiteUnavailableError as exc:
        raise BadRequestException(**exception_fields(exc)) from exc
    torrent_bytes = await _fetch_site_torrent_bytes(
        session,
        site=site,
        site_id=site_id,
        download_url=download_url,
        torrent_id=torrent_id,
        detail_url=detail_url,
        torrent_title=torrent_title,
        on_url_refreshed=on_url_refreshed,
    )

    # 4-5. 公共提交内核（幂等提交 + 刷流接管 + 可选选择性下载 + 落下载线索）
    request = DownloadRequest(
        torrent_bytes=torrent_bytes,
        save_path=submit_save_path,
        category=category,
        tags=tags + ([selection_owner] if selection_owner else []),
        paused=select_units is not None,
    )
    return await _dispatch_to_downloader(
        session,
        row,
        request=request,
        submit_save_path=submit_save_path,
        effective_save_path=effective_save_path,
        save_path=save_path,
        subtitle=subtitle,
        site_id=site_id,
        category=category,
        select_units=select_units,
        known_seasons=known_seasons,
        season_mapping=season_mapping,
        before_submit=before_submit,
        selection_owner=selection_owner,
        before_resume=before_resume,
        strict_selection=strict_selection,
    )


@dataclass(frozen=True)
class DirectDownloadSource:
    """已通过协议/SSRF/bencode 校验的直投来源（magnet 或已拉回的 .torrent 字节）。"""

    magnet: str | None = None
    torrent_bytes: bytes | None = None


async def prepare_direct_download(url: str) -> DirectDownloadSource:
    """校验直投 URL（磁力 BTIH 或公网 http(s) .torrent），必要时安全拉回字节并验 bencode。

    纯校验与外网拉取，不触碰数据库——调用方应在任何建档/落库写入前先完成此步骤，
    确保被 SSRF、协议、体积或 bencode 校验拒绝的请求不会留下部分 DB 写入。
    """
    cleaned = (url or "").strip()
    lowered = cleaned.lower()
    is_magnet = lowered.startswith("magnet:")
    is_http = lowered.startswith(("http://", "https://"))
    if not is_magnet and not is_http:
        raise BadRequestException(message_key="errors.torrent.directUrlScheme")

    if is_magnet:
        if parse_magnet_info_hash(cleaned) is None:
            raise BadRequestException(message_key="errors.torrent.directMagnetInvalid")
        return DirectDownloadSource(magnet=cleaned)

    torrent_bytes = await _fetch_direct_torrent_bytes(cleaned)
    return DirectDownloadSource(torrent_bytes=torrent_bytes)


async def submit_direct_download(
    session: AsyncSession,
    *,
    url: str,
    tags: list[str],
    save_path: str | None = None,
    subtitle: str | None = None,
    downloader_id: int | None = None,
    category: str = "movieclaw",
    route_hint: hooks.DownloaderQuery | None = None,
    prepared: DirectDownloadSource | None = None,
) -> tuple[SubmitResult, DownloaderClient]:
    """直投磁力链或公网 .torrent URL 到下载器（不依赖站点适配器）。

    安全边界：
    - 仅接受 ``magnet:?xt=urn:btih:...``（须解析出合法 v1 BTIH）或 ``http(s)://`` 公网种子链接；
    - ``http(s)://`` 由服务端先按防 SSRF 口径拉回字节、校验 10 MiB 上限与合法 bencode，
      再以 ``torrent_bytes`` 交给下载器，避免下载器代理打内网；
    - 复用同一套下载器选择、路径映射守门、幂等去重（``already_exists``）与刷流接管内核。
    """
    if prepared is None:
        cleaned = (url or "").strip()
        lowered = cleaned.lower()
        is_magnet = lowered.startswith("magnet:")
        is_http = lowered.startswith(("http://", "https://"))
        if not is_magnet and not is_http:
            raise BadRequestException(message_key="errors.torrent.directUrlScheme")

        if is_magnet:
            if parse_magnet_info_hash(cleaned) is None:
                raise BadRequestException(message_key="errors.torrent.directMagnetInvalid")
        else:
            # 先过首跳 SSRF 校验：协议/端口/IP 字面量/内网域名立即返回 400
            await _validate_direct_torrent_url(cleaned)

    row = await _resolve_downloader(
        session,
        downloader_id=downloader_id,
        route_hint=route_hint,
    )
    effective_save_path, submit_save_path = _resolve_save_path_for_downloader(row, save_path)

    if prepared is not None:
        request = DownloadRequest(
            magnet=prepared.magnet,
            torrent_bytes=prepared.torrent_bytes,
            save_path=submit_save_path,
            category=category,
            tags=list(tags),
        )
    elif is_magnet:
        request = DownloadRequest(
            magnet=cleaned,
            save_path=submit_save_path,
            category=category,
            tags=list(tags),
        )
    else:
        torrent_bytes = await _fetch_direct_torrent_bytes(cleaned)
        request = DownloadRequest(
            torrent_bytes=torrent_bytes,
            save_path=submit_save_path,
            category=category,
            tags=list(tags),
        )

    return await _dispatch_to_downloader(
        session,
        row,
        request=request,
        submit_save_path=submit_save_path,
        effective_save_path=effective_save_path,
        save_path=save_path,
        subtitle=subtitle,
        site_id=None,
        category=category,
    )


async def apply_strict_file_selection(
    downloader,
    submit_result: SubmitResult,
    needed_units: set[tuple[int, int]],
    *,
    known_seasons: Collection[int] | None,
    season_mapping: SeasonMapping | None = None,
    owner: str,
    before_resume=None,
) -> SubmitResult:
    """暂停态选择并回读验证；任何异常都不恢复，重试仅操作原意图的任务。"""
    from movieclaw_api.services.subscription.file_selection import plan_strict_file_selection

    info_hash = submit_result.info_hash
    status = await downloader.get_torrent(info_hash, include_files=True)
    # 添加后下载器可能先校验恢复数据；等暂停状态可观察后才改文件。
    for _ in range(10):
        if status is None or status.state != "checking":
            break
        await asyncio.sleep(0.2)
        status = await downloader.get_torrent(info_hash, include_files=True)
    if status is None or owner not in status.tags:
        raise keyed_error(ValueError, "errors.torrent.selectionOwnerUnconfirmed")
    plan = plan_strict_file_selection(
        [f.path for f in status.files],
        needed_units,
        known_seasons=known_seasons,
        season_mapping=season_mapping,
    )
    expected = set(plan.keep_indices)
    actual = {i for i, f in enumerate(status.files) if f.selected}
    if actual != expected:
        if status.state != "paused":
            raise keyed_error(ValueError, "errors.torrent.selectionNotPaused")
        indices = [
            status.files[i].index if status.files[i].index is not None else i
            for i in plan.keep_indices
        ]
        await downloader.set_file_selection(info_hash, indices)
    verified = await downloader.get_torrent(info_hash, include_files=True)
    if (
        verified is None
        or owner not in verified.tags
        or [(f.index, f.path, f.size_bytes) for f in verified.files]
        != [(f.index, f.path, f.size_bytes) for f in status.files]
        or {i for i, f in enumerate(verified.files) if f.selected} != expected
    ):
        raise keyed_error(ValueError, "errors.torrent.selectionReadbackMismatch")
    if not verified.completed:
        if verified.state not in {"paused", "downloading", "queued", "stalled", "checking"}:
            raise keyed_error(ValueError, "errors.torrent.stateUnconfirmed")
        if before_resume is not None:
            await before_resume()
        # 校验恢复数据时也可能仍处于添加时的暂停态；恢复是幂等操作。
        await downloader.resume(info_hash)
    # 所有权标签证明这是超时后找回的同一投递，不是用户已有任务。
    return submit_result.model_copy(
        update={"already_exists": False, "skipped_file_count": len(plan.skip_indices)}
    )


async def _apply_strict_to_new_task(
    downloader,  # noqa: ANN001 -- BaseDownloader，避免顶层引入适配器依赖
    submit_result: SubmitResult,
    select_units: set[tuple[int, int]],
    *,
    known_seasons: Collection[int] | None,
    owner: str,
    season_mapping: SeasonMapping | None = None,
) -> SubmitResult:
    """严格版文件取舍（``strict_selection``）：任何一步失败都不恢复下载，并移除刚加的任务。

    移除是安全的：任务由本次提交刚创建、一直停在暂停态；``delete_files=False`` 连
    落点上可能预先存在的文件也不碰。不移除的话，下一轮重试会把它当成「已存在的
    任务」直接认领，工单就挂在一个什么都没选的任务上。
    """
    try:
        return await apply_strict_file_selection(
            downloader,
            submit_result,
            select_units,
            known_seasons=known_seasons,
            season_mapping=season_mapping,
            owner=owner,
        )
    except Exception as exc:
        from movieclaw_api.services.subscription.file_selection import UnsatisfiableSelection

        if (
            isinstance(exc, UnsatisfiableSelection)
            and exc.info_hash is None
            and submit_result.info_hash
        ):
            exc.info_hash = submit_result.info_hash.lower()
        try:
            await downloader.delete_torrent(submit_result.info_hash, delete_files=False)
            if isinstance(exc, UnsatisfiableSelection):
                exc.task_removed = True
        except Exception:  # noqa: BLE001 -- 清理失败只记录，原始错误才是要抛的
            if isinstance(exc, UnsatisfiableSelection):
                exc.task_removed = False
            logger.warning("严格取舍失败后移除新任务失败：hash=%s", submit_result.info_hash)
        raise


async def _apply_file_selection(
    downloader,  # noqa: ANN001 -- BaseDownloader，避免顶层引入适配器依赖
    submit_result: SubmitResult,
    select_units: set[tuple[int, int]],
    *,
    known_seasons: Collection[int] | None,
    season_mapping: SeasonMapping | None = None,
) -> SubmitResult:
    """在暂停态任务上应用"只下载缺口单元"的文件取舍，然后恢复下载。

    编排固定为 取清单 → 规划 → 写选中集合 → 恢复，且**任何一步失败都不
    影响投递结果**：规划器给不出结论或写入下载器异常时，兜底强制恢复，
    让种子全量下载。多下几个 GB 只是浪费，把认领单元的文件跳过则会让工
    单以 GRABBED 永久挂起（文件清单里"看得到"、磁盘上却没有，库存对账
    既不退回也不关单）——后者才是必须不惜代价避免的失败。
    """
    from movieclaw_api.services.subscription.file_selection import (
        UnsatisfiableSelection,
        plan_file_selection,
    )

    info_hash = submit_result.info_hash
    assert info_hash is not None  # 调用方已保证非空
    unsatisfiable = False
    try:
        status = await downloader.get_torrent(info_hash, include_files=True)
        plan = None
        if status is not None and status.files:
            plan = plan_file_selection(
                [f.path for f in status.files],
                select_units,
                file_sizes=[f.size_bytes for f in status.files],
                known_seasons=known_seasons,
                season_mapping=season_mapping,
            )
        if plan is not None and plan.skip_indices:
            await downloader.set_file_selection(info_hash, plan.keep_indices)
            logger.info(
                "选择性下载已生效：hash=%s 跳过 %d 个文件（约 %.1f GB），只下载缺口单元",
                info_hash,
                len(plan.skip_indices),
                plan.skip_bytes / 1e9,
            )
            return submit_result.model_copy(update={"skipped_file_count": len(plan.skip_indices)})
    except UnsatisfiableSelection as exc:
        unsatisfiable = True
        if exc.info_hash is None:
            exc.info_hash = info_hash.lower()
        try:
            await downloader.delete_torrent(info_hash, delete_files=False)
            exc.task_removed = True
        except Exception:  # noqa: BLE001 -- 清理失败只记录，原始不可满足结论仍要抛出
            exc.task_removed = False
            logger.warning("选择性下载确认缺集后移除暂停任务失败：hash=%s", info_hash)
        raise
    except Exception as exc:  # noqa: BLE001 -- 选择失败退回全量下载，不影响投递
        logger.warning("选择性下载规划失败，按全量下载继续（hash=%s）：%s", info_hash, exc)
    finally:
        if not unsatisfiable:
            # 暂停态任务必须恢复：成功路径恢复开始下载，失败路径恢复保证全量
            try:
                await downloader.resume(info_hash)
            except Exception:  # noqa: BLE001
                logger.warning("恢复下载任务失败，请在下载器里手动开始：%s", info_hash)
    return submit_result


async def _reclaim_boost_task(
    session: AsyncSession,
    downloader,  # noqa: ANN001 -- BaseDownloader，避免顶层引入适配器依赖
    submit_result: SubmitResult,
    *,
    save_path: str | None,
) -> SubmitResult:
    """已存在的任务若是刷流引擎抢下的，就地接管：迁目录 + 台账转出。

    这是「刷流先抢、订阅/手动后到」碰撞的正确收尾（docs/design/
    site-protection-ratio-boost.md 2.5）：数据迁到媒体的目标目录后，入库
    监听就能看见它——完整的种子往往已经下载完成，相当于零流量秒到。
    迁移成功返回带 ``reclaimed_from_boost=True`` 的新结果；不满足条件或
    迁移失败原样返回（刷流侧的认领转出仍会兜底所有权，不留双头管理）。
    """
    from movieclaw_db.models import BoostTaskState, RatioBoostTask

    if not submit_result.info_hash:
        return submit_result
    task = (
        await session.execute(
            select(RatioBoostTask).where(
                RatioBoostTask.info_hash == submit_result.info_hash.lower(),
                RatioBoostTask.state == BoostTaskState.ACTIVE,
            )
        )
    ).scalar_one_or_none()
    if task is None:
        return submit_result  # 已存在的任务不是刷流的（用户自己加的），不碰
    if save_path:
        try:
            await downloader.set_location(submit_result.info_hash, save_path)
        except Exception:  # noqa: BLE001 -- 迁移失败不连累提交，走既有兜底路径
            logger.warning(
                "刷流任务接管时迁移目录失败（hash=%s → %s），保留原目录",
                submit_result.info_hash,
                save_path,
                exc_info=True,
            )
            return submit_result
    task.state = BoostTaskState.MISSING
    task.evicted_at = utcnow()
    # i18n-ignore: ledger note (evict_reason), not rendered
    task.evict_reason = "已被订阅/手动下载接管，数据已迁至媒体目标目录"
    task.updated_at = utcnow()
    await session.commit()
    logger.info(
        "刷流任务已被接管：%s（hash=%s，目录迁至 %s）",
        task.title,
        submit_result.info_hash,
        save_path or "（下载器默认）",
    )
    return submit_result.model_copy(update={"reclaimed_from_boost": True})


async def pick_downloader(
    session: AsyncSession, route_hint: hooks.DownloaderQuery | None = None
) -> DownloaderClient | None:
    """没有显式指定下载器时用哪台：先问插件（dl.downloader.select），再取默认。

    插件选中的下载器必须启用且连接验证通过，否则当它没回答。投递与投递预览共用这一个函数，
    预检结论与实际投递不会分家。
    """
    if route_hint is not None and hooks.active(hooks.DOWNLOADER_SELECT):
        choice = await hooks.bail(hooks.DOWNLOADER_SELECT, route_hint)
        if choice is not None:
            row = await session.get(DownloaderClient, choice.downloader_id)
            if row is not None and row.enabled and row.status == ConfigStatus.ACTIVE:
                logger.info(
                    "插件把投递分到下载器「%s」%s",
                    row.name,
                    f"：{choice.reason}" if choice.reason else "",
                )
                return row
            logger.warning(
                "插件选的下载器 #%d 不存在或不可用，改用默认下载器", choice.downloader_id
            )
    result = await session.execute(
        select(DownloaderClient).where(
            DownloaderClient.is_default.is_(True),  # type: ignore[attr-defined]
            DownloaderClient.enabled.is_(True),  # type: ignore[attr-defined]
            DownloaderClient.status == ConfigStatus.ACTIVE,
        )
    )
    return result.scalars().first()


async def anchor_manual_download(
    session: AsyncSession,
    *,
    info_hash: str | None,
    media_item_id: int,
    library_id: int,
    site_id: str | None = None,
    torrent_id: str | None = None,
    downloader_id: int | None = None,
    download_name: str | None = None,
    save_path: str | None = None,
    owner: str = "manual",
) -> None:
    """按 infohash 保存手动下载的已确认身份，供监听导入完成后直接认领。

    ``owner``：谁发起的下载——``manual``（用户）或 ``plugin:<条目 id>``（插件经宿主操作投递）。

    下载器已存在同一任务时会返回同一个 hash。此时保留首次提交时确认的
    身份/库，不能让一次后来的重复点击覆盖原任务的入库归属。
    """
    if not info_hash:
        logger.warning("手动下载未返回 infohash，监听导入将无法复用已确认身份")
        return
    # 顺带清理超窗孤儿锚（任务下载中途被从下载器删除时，没有入库时刻来
    # 消费它）。跟随本次锚定同一事务提交，失败回滚也只是留到下次再清。
    await session.execute(
        delete(ManualDownloadIntent)
        .where(ManualDownloadIntent.created_at < utcnow() - _INTENT_STALE_AFTER)  # type: ignore[arg-type]
        .execution_options(synchronize_session=False)
    )
    normalized = info_hash.lower()
    existing = (
        await session.execute(
            select(ManualDownloadIntent).where(ManualDownloadIntent.info_hash == normalized)
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            ManualDownloadIntent(
                info_hash=normalized,
                media_item_id=media_item_id,
                library_id=library_id,
                downloader_id=downloader_id,
                download_name=download_name,
                save_path=save_path,
                site_id=site_id,
                torrent_id=torrent_id,
                owner=owner,
            )
        )
        try:
            await session.commit()
        except IntegrityError:
            # 下载器的重复提交已是幂等的；两次请求恰好同时经过上面的查询时，
            # 第二个写入也必须保持同样语义，不能把「任务已成功加入」报成 500。
            await session.rollback()
            existing = (
                await session.execute(
                    select(ManualDownloadIntent).where(ManualDownloadIntent.info_hash == normalized)
                )
            ).scalar_one_or_none()
            if existing is None:
                raise
        if existing is None:
            logger.info(
                "已锚定手动下载身份：hash=%s media_item=%s library=%s",
                normalized,
                media_item_id,
                library_id,
            )
            return
    # 同一 hash 即同一份内容：只补旧版本没有的物理任务锚与站点种子 ID，
    # 绝不改写首次确认的媒体/库归属。路径只有目标身份也一致时才可信——同一
    # hash 被后来点到另一部片时，不能把旧任务静默指向新目录。
    changed = False
    same_target = existing.media_item_id == media_item_id and existing.library_id == library_id
    if same_target:
        if existing.downloader_id is None and downloader_id is not None:
            existing.downloader_id = downloader_id
            changed = True
        if not existing.download_name and download_name:
            existing.download_name = download_name
            changed = True
        if not existing.save_path and save_path:
            existing.save_path = save_path
            changed = True
    if (
        torrent_id
        and not existing.torrent_id
        and (existing.site_id is None or existing.site_id == site_id)
    ):
        existing.site_id = site_id
        existing.torrent_id = torrent_id
        changed = True
    if changed:
        existing.updated_at = utcnow()
        await session.commit()
    if not same_target:
        logger.warning(
            "手动下载 hash=%s 已锚定到 media_item=%s/library=%s；"
            "忽略本次不同目标 media_item=%s/library=%s",
            normalized,
            existing.media_item_id,
            existing.library_id,
            media_item_id,
            library_id,
        )


async def _upsert_hint(
    session: AsyncSession, *, save_path: str, subtitle: str, site_id: str | None
) -> None:
    """按目录幂等落线索：同一条目重复提交（换版本重下）覆盖为最新副标题。"""
    result = await session.execute(select(DownloadHint).where(DownloadHint.save_path == save_path))
    existing = result.scalars().first()
    if existing is None:
        session.add(DownloadHint(save_path=save_path, subtitle=subtitle, site_id=site_id))
    else:
        existing.subtitle = subtitle
        existing.site_id = site_id
        existing.updated_at = utcnow()
    await session.commit()
