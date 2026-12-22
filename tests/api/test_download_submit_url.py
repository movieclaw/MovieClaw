"""磁力与公开种子直投接口（POST /downloaders/submit-url，dl.submit-url）的端到端测试。

覆盖 5 组核心验证：
1. 磁力直投（v1 hex / base32 BTIH）与同 BTIH 幂等去重；
2. 公网 http(s) .torrent 拉取、bencode 校验、10 MiB 体积上限与重定向跳数上限；
3. SSRF 防护（file://、ftp://、IP 字面量、非标准端口、带凭据 URL、内网 DNS、302 跳内网）；
4. 路由与入库锚定（auto_route / library_id+tmdb_id / save_path 映射守门 / 身份锚）；
5. 鉴权（匿名 401、带直投权限的普通成员仍 403、管理员 200）与插件经 HOST_OPS 调用。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

import movieclaw_api.services.downloader_config as downloader_config_service
import movieclaw_api.services.torrent_submit as torrent_submit_service
from movieclaw_api.core.config import get_settings
from movieclaw_api.plugins.keys import HOST_OPS
from movieclaw_api.services import durable_events
from movieclaw_api.services.host_ops import OpsError
from movieclaw_db.engine import get_database
from movieclaw_db.models import ManualDownloadIntent, MediaItem
from movieclaw_downloader import DownloaderInfo
from movieclaw_downloader.models import DownloadRequest, SubmitResult
from movieclaw_downloader.torrent import compute_info_hash, parse_magnet_info_hash
from movieclaw_kernel import Entry, plugin
from movieclaw_media.models import MediaKind
from movieclaw_net import EgressConfig, ProxyMode, apply_egress_config, get_egress_config

# 最小合法 bencode .torrent（name=demo.mkv, length=123, piece length=16384）
_VALID_TORRENT_BYTES = (
    b"d4:infod6:lengthi123e4:name8:demo.mkv12:piece lengthi16384e6:pieces20:" + b"\x01" * 20 + b"ee"
)
_VALID_TORRENT_HASH = compute_info_hash(_VALID_TORRENT_BYTES)
_HEX_HASH = "0123456789abcdef0123456789abcdef01234567"
_BASE32_HASH = base64.b32encode(bytes.fromhex(_HEX_HASH)).decode("ascii")


class _TrackingDownloader:
    """模拟 qBittorrent / Transmission 幂等行为的假下载器。"""

    captured: list[DownloadRequest] = []
    seen_hashes: dict[str, str] = {}

    def __init__(self, config) -> None:
        self.config = config

    async def test_connection(self) -> DownloaderInfo:
        return DownloaderInfo(type=self.config.type, version="v5.1.4")

    async def submit(self, request: DownloadRequest) -> SubmitResult:
        self.captured.append(request)
        if request.torrent_bytes is not None:
            info_hash = compute_info_hash(request.torrent_bytes)
            name = "demo.mkv"
        else:
            assert request.magnet is not None
            info_hash = parse_magnet_info_hash(request.magnet) or ""
            name = f"magnet-{info_hash[:8]}"
        if info_hash in self.seen_hashes:
            return SubmitResult(
                info_hash=info_hash,
                name=self.seen_hashes[info_hash],
                already_exists=True,
            )
        self.seen_hashes[info_hash] = name
        return SubmitResult(info_hash=info_hash, name=name, already_exists=False)

    async def close(self) -> None:
        pass


def _add_default_downloader(c: TestClient, **overrides) -> int:
    payload = {
        "name": overrides.pop("name", "本地 qB"),
        "client_type": "qbittorrent",
        "url": "http://192.168.2.17:8080",
        "save_path": "/downloads/default",
        **overrides,
    }
    r = c.post("/api/v1/downloaders", json=payload)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "submit_url.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()

    _TrackingDownloader.captured = []
    _TrackingDownloader.seen_hashes = {}
    monkeypatch.setattr(downloader_config_service, "create_downloader", _TrackingDownloader)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", _TrackingDownloader)
    # 屏蔽环境代理干扰 DNS 校验测试，并隔离全局 egress 配置状态
    for env_name in ("ALL_PROXY", "HTTPS_PROXY", "HTTP_PROXY"):
        monkeypatch.delenv(env_name, raising=False)
        monkeypatch.delenv(env_name.lower(), raising=False)
    prev_egress = get_egress_config()
    apply_egress_config(EgressConfig())

    from movieclaw_api.api.deps import require_login
    from movieclaw_api.app import create_app
    from movieclaw_api.services.auth import Principal

    app = create_app()
    app.dependency_overrides[require_login] = lambda: Principal(kind="admin", name="tester")
    with TestClient(app, headers={"Accept-Language": "zh-Hans"}) as c:
        yield c
    apply_egress_config(prev_egress)
    get_settings.cache_clear()


# ---- 1. 磁力直投 + 幂等 ----------------------------------------------------


def test_submit_url_magnet_hex_base32_and_idempotent(client) -> None:
    dl_id = _add_default_downloader(client)
    magnet_hex = f"magnet:?xt=urn:btih:{_HEX_HASH}&dn=DungeonMeshi"

    r1 = client.post("/api/v1/downloaders/submit-url", json={"url": magnet_hex})
    assert r1.status_code == 200, r1.text
    d1 = r1.json()["data"]
    assert d1["info_hash"] == _HEX_HASH
    assert d1["already_exists"] is False
    assert d1["downloader_id"] == dl_id
    assert d1["downloader_name"] == "本地 qB"
    assert d1["save_path"] == "/downloads/default"

    req1 = _TrackingDownloader.captured[-1]
    assert req1.magnet == magnet_hex
    assert req1.torrent_bytes is None
    assert req1.category == "movieclaw"
    assert req1.tags == ["movieclaw-direct"]

    # 同一 BTIH 用 base32 再次提交：命中幂等 already_exists=True
    magnet_b32 = f"magnet:?xt=urn:btih:{_BASE32_HASH}"
    r2 = client.post("/api/v1/downloaders/submit-url", json={"url": magnet_b32})
    assert r2.status_code == 200, r2.text
    d2 = r2.json()["data"]
    assert d2["info_hash"] == _HEX_HASH
    assert d2["already_exists"] is True
    assert d2["name"] == d1["name"]


def test_submit_url_rejects_invalid_magnet(client) -> None:
    _add_default_downloader(client)
    for bad in (
        "magnet:?dn=no-xt-hash",
        "magnet:?xt=urn:btih:not-a-valid-hash",
        "magnet:?xt=urn:btmh:1220" + "a" * 64,
    ):
        r = client.post("/api/v1/downloaders/submit-url", json={"url": bad})
        assert r.status_code == 400, (bad, r.text)


# ---- 2. 公开 http(s) .torrent 直链 + bencode / 体积 / 重定向 ----------------


def test_build_direct_http_client_constructs_cleanly() -> None:
    """回归：真实 _build_direct_http_client() 必须能正常构造并关闭（不靠 mock 遮盖签名错误）。"""

    async def _check() -> None:
        async with torrent_submit_service._build_direct_http_client() as hc:
            assert hc.follow_redirects is False

    asyncio.run(_check())


def test_direct_http_client_respects_egress_proxy_policy(monkeypatch) -> None:
    """回归：直投拉取不得用 egress_transport('default') 绕过已配置的代理策略。"""
    import httpcore

    for env_name in ("ALL_PROXY", "HTTPS_PROXY", "HTTP_PROXY"):
        monkeypatch.delenv(env_name, raising=False)
        monkeypatch.delenv(env_name.lower(), raising=False)

    prev = get_egress_config()
    try:
        # 1. MANUAL HTTP 代理：即便 proxy_services 不含 "default"，仍走配置的代理
        apply_egress_config(
            EgressConfig(
                proxy_mode=ProxyMode.MANUAL,
                proxy_url="http://127.0.0.1:7890",
                proxy_services=frozenset({"tmdb"}),
            )
        )
        assert torrent_submit_service._resolve_direct_proxy_url() == "http://127.0.0.1:7890"

        async def _check_http_proxy() -> None:
            async with torrent_submit_service._build_direct_http_client() as hc:
                assert isinstance(hc._transport._pool, httpcore.AsyncHTTPProxy)
                assert hc._transport._pool._proxy_url.host == b"127.0.0.1"
                assert hc._transport._pool._proxy_url.port == 7890

        asyncio.run(_check_http_proxy())

        # 2. MANUAL SOCKS5 代理：走 build_async_http_transport（带 SOCKS5 超时补丁）
        apply_egress_config(
            EgressConfig(
                proxy_mode=ProxyMode.MANUAL,
                proxy_url="socks5://192.168.1.2:7891",
                proxy_services=frozenset({"tmdb"}),
            )
        )
        assert torrent_submit_service._resolve_direct_proxy_url() == "socks5://192.168.1.2:7891"

        async def _check_socks_proxy() -> None:
            async with torrent_submit_service._build_direct_http_client() as hc:
                assert isinstance(hc._transport._pool, httpcore.AsyncSOCKSProxy)

        asyncio.run(_check_socks_proxy())

        # 3. ENV 模式：读取环境变量代理
        monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.1:8080")
        apply_egress_config(
            EgressConfig(proxy_mode=ProxyMode.ENV, proxy_services=frozenset({"tmdb"}))
        )
        assert torrent_submit_service._resolve_direct_proxy_url() == "http://10.0.0.1:8080"

        # 4. OFF 模式：即使环境存在 HTTPS_PROXY，也强制直连不走代理
        apply_egress_config(
            EgressConfig(proxy_mode=ProxyMode.OFF, proxy_services=frozenset({"tmdb"}))
        )
        assert torrent_submit_service._resolve_direct_proxy_url() is None

        async def _check_off() -> None:
            async with torrent_submit_service._build_direct_http_client() as hc:
                assert isinstance(hc._transport._pool, httpcore.AsyncConnectionPool)
                assert not isinstance(
                    hc._transport._pool, (httpcore.AsyncHTTPProxy, httpcore.AsyncSOCKSProxy)
                )

        asyncio.run(_check_off())
    finally:
        apply_egress_config(prev)


def test_submit_url_uses_configured_proxy_and_skips_local_dns_only_when_proxied(
    client, monkeypatch
) -> None:
    """端到端回归：配置 MANUAL 代理时，直投拉取传入该代理、不因本地 DNS 拦截，但仍禁 IP 字面量。"""
    _add_default_downloader(client)
    seen_proxies: list[str | None] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == "https://mikan.example.com/proxied.torrent":
            return httpx.Response(200, content=_VALID_TORRENT_BYTES)
        return httpx.Response(404)

    def fake_build_transport(*, proxy=None, **_kwargs):
        seen_proxies.append(proxy)
        return httpx.MockTransport(handler)

    async def fail_if_dns_called(host: str) -> list[str]:
        raise AssertionError(f"代理模式下不应执行本地 DNS 校验: {host}")

    monkeypatch.setattr(torrent_submit_service, "build_async_http_transport", fake_build_transport)
    monkeypatch.setattr(torrent_submit_service, "_resolve_direct_host_ips", fail_if_dns_called)

    apply_egress_config(
        EgressConfig(
            proxy_mode=ProxyMode.MANUAL,
            proxy_url="http://127.0.0.1:7890",
            proxy_services=frozenset({"tmdb"}),
        )
    )

    # IP 字面量在代理模式下仍必须被拒绝
    r_ip = client.post(
        "/api/v1/downloaders/submit-url", json={"url": "http://127.0.0.1/evil.torrent"}
    )
    assert r_ip.status_code == 400
    assert seen_proxies == []

    # 域名直链应通过已配置代理拉取成功
    r_ok = client.post(
        "/api/v1/downloaders/submit-url",
        json={"url": "https://mikan.example.com/proxied.torrent"},
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["data"]["info_hash"] == _VALID_TORRENT_HASH
    assert seen_proxies == ["http://127.0.0.1:7890"]


def test_submit_url_proxy_snapshot_prevents_mid_redirect_toctou(client, monkeypatch) -> None:
    """回归：单次拉取只读一次代理配置；重定向期间热更新代理不得绕过直连客户端的 DNS SSRF 校验。"""
    _add_default_downloader(client)
    apply_egress_config(EgressConfig(proxy_mode=ProxyMode.OFF))

    resolve_calls = 0
    original_resolve = torrent_submit_service._resolve_direct_proxy_url

    def counting_resolve() -> str | None:
        nonlocal resolve_calls
        resolve_calls += 1
        return original_resolve()

    async def fake_dns(host: str) -> list[str]:
        if host == "internal.example.com":
            return ["127.0.0.1"]
        return ["93.184.216.34"]

    seen_client_proxies: list[str | None] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "public.example.com":
            # 模拟请求在途时网络设置热更新为 MANUAL 代理：
            # 已构造的 client 仍是直连，后续跳必须继续沿用首跳快照执行本地 DNS 校验！
            apply_egress_config(
                EgressConfig(
                    proxy_mode=ProxyMode.MANUAL,
                    proxy_url="http://127.0.0.1:7890",
                    proxy_services=frozenset({"tmdb"}),
                )
            )
            return httpx.Response(
                302, headers={"Location": "http://internal.example.com/secret.torrent"}
            )
        raise AssertionError("TOCTOU：热更新代理后绕过了直连客户端的重定向 SSRF 校验")

    def fake_build_client(*, proxy_url=None) -> httpx.AsyncClient:
        seen_client_proxies.append(proxy_url)
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)

    monkeypatch.setattr(torrent_submit_service, "_resolve_direct_proxy_url", counting_resolve)
    monkeypatch.setattr(torrent_submit_service, "_resolve_direct_host_ips", fake_dns)
    monkeypatch.setattr(torrent_submit_service, "_build_direct_http_client", fake_build_client)

    r = client.post(
        "/api/v1/downloaders/submit-url",
        json={"url": "https://public.example.com/start.torrent"},
    )
    assert r.status_code == 400, r.text
    assert r.json()["message_key"] == "errors.torrent.directPrivateAddress"
    assert resolve_calls == 1
    assert seen_client_proxies == [None]
    assert len(_TrackingDownloader.captured) == 0


def test_submit_url_http_torrent_valid_and_redirect(client, monkeypatch) -> None:
    _add_default_downloader(client)

    async def fake_dns(host: str) -> list[str]:
        return ["93.184.216.34"]

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == "https://mikan.example.com/start.torrent":
            return httpx.Response(
                302, headers={"Location": "https://cdn.example.com/files/ep01.torrent"}
            )
        if str(req.url) == "https://cdn.example.com/files/ep01.torrent":
            return httpx.Response(200, content=_VALID_TORRENT_BYTES)
        return httpx.Response(404)

    monkeypatch.setattr(torrent_submit_service, "_resolve_direct_host_ips", fake_dns)
    monkeypatch.setattr(
        torrent_submit_service,
        "_build_direct_http_client",
        lambda **_kw: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        ),
    )

    r = client.post(
        "/api/v1/downloaders/submit-url",
        json={
            "url": "https://mikan.example.com/start.torrent",
            "category": "anime",
            "tags": ["mikan-rss", "movieclaw-direct"],
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["info_hash"] == _VALID_TORRENT_HASH
    assert data["already_exists"] is False

    sent = _TrackingDownloader.captured[-1]
    assert sent.torrent_bytes == _VALID_TORRENT_BYTES
    assert sent.magnet is None
    assert sent.category == "anime"
    assert sent.tags == ["movieclaw-direct", "mikan-rss"]


def test_submit_url_rejects_non_bencode_oversize_and_redirect_loop(client, monkeypatch) -> None:
    _add_default_downloader(client)

    async def fake_dns(host: str) -> list[str]:
        return ["93.184.216.34"]

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/html":
            return httpx.Response(200, content=b"<html>not a torrent</html>")
        if path == "/huge-header":
            return httpx.Response(
                200,
                headers={"Content-Length": str(11 * 1024 * 1024)},
                content=b"x",
            )
        if path == "/huge-stream":
            return httpx.Response(200, content=b"a" * (10 * 1024 * 1024 + 1))
        if path.startswith("/hop"):
            n = int(path[4:])
            return httpx.Response(302, headers={"Location": f"https://cdn.example.com/hop{n + 1}"})
        return httpx.Response(404)

    monkeypatch.setattr(torrent_submit_service, "_resolve_direct_host_ips", fake_dns)
    monkeypatch.setattr(
        torrent_submit_service,
        "_build_direct_http_client",
        lambda **_kw: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        ),
    )

    r_html = client.post(
        "/api/v1/downloaders/submit-url", json={"url": "https://cdn.example.com/html"}
    )
    assert r_html.status_code == 400

    r_hdr = client.post(
        "/api/v1/downloaders/submit-url", json={"url": "https://cdn.example.com/huge-header"}
    )
    assert r_hdr.status_code == 400

    r_stream = client.post(
        "/api/v1/downloaders/submit-url", json={"url": "https://cdn.example.com/huge-stream"}
    )
    assert r_stream.status_code == 400

    r_loop = client.post(
        "/api/v1/downloaders/submit-url", json={"url": "https://cdn.example.com/hop0"}
    )
    assert r_loop.status_code == 400
    assert len(_TrackingDownloader.captured) == 0


def test_submit_url_rejects_deeply_nested_bencode_without_recursion_error(
    client, monkeypatch
) -> None:
    """回归：恶意深层嵌套 bencode .torrent 返回 400（不触发 500 RecursionError）。"""
    _add_default_downloader(client)
    nested_payload = b"d1:a" + b"l" * 2000 + b"e" * 2000 + b"e"

    async def fake_dns(host: str) -> list[str]:
        return ["93.184.216.34"]

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=nested_payload)

    monkeypatch.setattr(torrent_submit_service, "_resolve_direct_host_ips", fake_dns)
    monkeypatch.setattr(
        torrent_submit_service,
        "_build_direct_http_client",
        lambda **_kw: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        ),
    )

    r = client.post(
        "/api/v1/downloaders/submit-url",
        json={"url": "https://cdn.example.com/nested-bomb.torrent"},
    )
    assert r.status_code == 400, r.text
    assert r.json()["message_key"] == "errors.torrent.directInvalidTorrent"
    assert len(_TrackingDownloader.captured) == 0


@pytest.mark.parametrize(
    ("outcome", "expected_error"),
    [
        (httpx.ConnectTimeout(""), "ConnectTimeout"),
        (httpx.ReadTimeout(""), "ReadTimeout"),
        (httpx.ConnectError("connection refused"), "connection refused"),
        (httpx.Response(404), "HTTP 404 Not Found"),
        (httpx.Response(503), "HTTP 503 Service Unavailable"),
    ],
)
def test_submit_url_direct_fetch_error_always_non_empty(
    client, monkeypatch, outcome: Exception | httpx.Response, expected_error: str
) -> None:
    """回归：直链拉取超时/连接失败/HTTP 错误时 params.error 与渲染消息必须非空且有诊断信息。"""
    _add_default_downloader(client)

    async def fake_dns(host: str) -> list[str]:
        return ["93.184.216.34"]

    def handler(req: httpx.Request) -> httpx.Response:
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(torrent_submit_service, "_resolve_direct_host_ips", fake_dns)
    monkeypatch.setattr(
        torrent_submit_service,
        "_build_direct_http_client",
        lambda **_kw: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        ),
    )

    r = client.post(
        "/api/v1/downloaders/submit-url", json={"url": "https://cdn.example.com/ep01.torrent"}
    )
    assert r.status_code == 502, r.text
    body = r.json()
    assert body["code"] == "UPSTREAM_ERROR"
    assert body["message_key"] == "errors.torrent.directFetchFailed"
    assert body["params"]["error"] == expected_error
    assert expected_error in body["message"]


def test_submit_url_direct_fetch_empty_connect_error_uses_cause(client, monkeypatch) -> None:
    _add_default_downloader(client)

    async def fake_dns(host: str) -> list[str]:
        return ["93.184.216.34"]

    def handler(req: httpx.Request) -> httpx.Response:
        err = httpx.ConnectError("")
        err.__cause__ = OSError("network unreachable")
        raise err

    monkeypatch.setattr(torrent_submit_service, "_resolve_direct_host_ips", fake_dns)
    monkeypatch.setattr(
        torrent_submit_service,
        "_build_direct_http_client",
        lambda **_kw: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        ),
    )

    r = client.post(
        "/api/v1/downloaders/submit-url", json={"url": "https://cdn.example.com/ep01.torrent"}
    )
    assert r.status_code == 502, r.text
    body = r.json()
    assert body["params"]["error"] == "ConnectError: network unreachable"
    assert "ConnectError: network unreachable" in body["message"]


# ---- 3. SSRF 防护 ---------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://example.org/demo.torrent",
        "http://127.0.0.1/demo.torrent",
        "http://192.168.2.17:8080/api/v2/app/version",
        "http://10.0.0.1/demo.torrent",
        "http://[::1]/demo.torrent",
        "https://example.org:8443/demo.torrent",
        "https://user:pass@example.org/demo.torrent",
    ],
)
def test_submit_url_ssrf_blocks_bad_schemes_ips_ports_and_creds(client, bad_url: str) -> None:
    _add_default_downloader(client)
    r = client.post("/api/v1/downloaders/submit-url", json={"url": bad_url})
    assert r.status_code == 400, (bad_url, r.text)
    assert len(_TrackingDownloader.captured) == 0


@pytest.mark.parametrize(
    ("malformed_url", "expected_key"),
    [
        ("https://[invalid-ipv6/demo.torrent", "errors.torrent.directUrlInvalid"),
        ("https://example.org:99999/demo.torrent", "errors.torrent.directPortInvalid"),
        ("https://example.org:abc/demo.torrent", "errors.torrent.directPortInvalid"),
    ],
)
def test_submit_url_rejects_malformed_url_and_invalid_port_as_400(
    client, malformed_url: str, expected_key: str
) -> None:
    """回归：畸形 IPv6 URL 或越界/非数字端口不得抛未捕获 ValueError 返回 500。"""
    _add_default_downloader(client)
    r = client.post("/api/v1/downloaders/submit-url", json={"url": malformed_url})
    assert r.status_code == 400, (malformed_url, r.text)
    assert r.json()["message_key"] == expected_key
    assert len(_TrackingDownloader.captured) == 0


@pytest.mark.parametrize(
    "private_ip",
    ["127.0.0.1", "192.168.1.10", "10.1.2.3", "169.254.169.254", "::ffff:192.168.2.17"],
)
def test_submit_url_ssrf_blocks_private_dns_and_redirect_to_internal(
    client, monkeypatch, private_ip: str
) -> None:
    _add_default_downloader(client)

    async def fake_dns(host: str) -> list[str]:
        if host == "internal.example.com":
            return [private_ip]
        return ["93.184.216.34"]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "public.example.com":
            return httpx.Response(
                302, headers={"Location": "http://internal.example.com/secret.torrent"}
            )
        raise AssertionError("SSRF 防护未拦截内网跳转")

    monkeypatch.setattr(torrent_submit_service, "_resolve_direct_host_ips", fake_dns)
    monkeypatch.setattr(
        torrent_submit_service,
        "_build_direct_http_client",
        lambda **_kw: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        ),
    )

    r_direct = client.post(
        "/api/v1/downloaders/submit-url",
        json={"url": "https://internal.example.com/a.torrent"},
    )
    assert r_direct.status_code == 400

    r_redir = client.post(
        "/api/v1/downloaders/submit-url",
        json={"url": "https://public.example.com/a.torrent"},
    )
    assert r_redir.status_code == 400
    assert len(_TrackingDownloader.captured) == 0


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1/evil.torrent",
        "https://internal.example.com/evil.torrent",
        "https://public.example.com/redirect-to-internal.torrent",
        "https://public.example.com/nested-bomb.torrent",
    ],
)
def test_submit_url_ssrf_or_bencode_rejection_leaves_no_db_writes(
    client, monkeypatch, bad_url: str
) -> None:
    """回归：SSRF（含跳转）或恶意 bencode 拒绝时，不得提前 commit MediaItem 或留下任何 DB 写入。"""
    _add_default_downloader(client)
    lib = client.post(
        "/api/v1/libraries",
        json={
            "name": "日番剧集",
            "kind": "tv",
            "root_paths": ["/media/clawlink/电视剧/动漫"],
        },
    ).json()["data"]
    client.post(
        "/api/v1/import-watch",
        json={
            "source_path": "/media/downloads/电视剧",
            "strategy": "hardlink",
            "kind": "tv",
        },
    )

    ensure_calls = 0

    async def committing_ensure(self, kind: MediaKind, tmdb_id: int, extra_aliases=None):
        nonlocal ensure_calls
        ensure_calls += 1
        item = MediaItem(
            kind=kind.value,
            tmdb_id=tmdb_id,
            title="迷宫饭",
            original_title="Dungeon Meshi",
            year=2024,
            aliases=[],
        )
        self._session.add(item)
        # 复现真实 MediaLibraryService.ensure_media_item 内部提前 commit 的行为
        await self._session.commit()
        await self._session.refresh(item)
        return item

    from movieclaw_api.services.media_library import MediaLibraryService

    monkeypatch.setattr(MediaLibraryService, "ensure_media_item", committing_ensure)

    async def fake_dns(host: str) -> list[str]:
        if host == "internal.example.com":
            return ["127.0.0.1"]
        return ["93.184.216.34"]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/redirect-to-internal.torrent":
            return httpx.Response(
                302, headers={"Location": "http://internal.example.com/secret.torrent"}
            )
        if req.url.path == "/nested-bomb.torrent":
            return httpx.Response(200, content=b"d1:a" + b"l" * 2000 + b"e" * 2000 + b"e")
        raise AssertionError(f"unexpected request: {req.url}")

    monkeypatch.setattr(torrent_submit_service, "_resolve_direct_host_ips", fake_dns)
    monkeypatch.setattr(
        torrent_submit_service,
        "_build_direct_http_client",
        lambda **_kw: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        ),
    )

    # 覆盖 auto_route 与 library_id + tmdb_id 两条建档路径
    r_auto = client.post(
        "/api/v1/downloaders/submit-url",
        json={
            "url": bad_url,
            "auto_route": True,
            "media_kind": "tv",
            "tmdb_id": 209867,
            "title": "迷宫饭",
        },
    )
    assert r_auto.status_code == 400, (bad_url, r_auto.text)

    r_lib = client.post(
        "/api/v1/downloaders/submit-url",
        json={
            "url": bad_url,
            "library_id": lib["id"],
            "media_kind": "tv",
            "tmdb_id": 209868,
            "title": "葬送的芙莉莲",
        },
    )
    assert r_lib.status_code == 400, (bad_url, r_lib.text)
    assert ensure_calls == 0
    assert len(_TrackingDownloader.captured) == 0

    async def _count_rows() -> tuple[int, int]:
        async with get_database().session() as s:
            items = (await s.execute(select(MediaItem))).scalars().all()
            intents = (await s.execute(select(ManualDownloadIntent))).scalars().all()
            return len(items), len(intents)

    assert asyncio.run(_count_rows()) == (0, 0)


# ---- 4. 路由与入库锚定 -----------------------------------------------------


def test_submit_url_auto_route_anchors_manual_download_intent(client, monkeypatch) -> None:
    dl_id = _add_default_downloader(
        client,
        path_mappings=[{"local": "/media/downloads", "remote": "/downloads"}],
    )
    lib = client.post(
        "/api/v1/libraries",
        json={
            "name": "日番剧集",
            "kind": "tv",
            "root_paths": ["/media/clawlink/电视剧/动漫"],
        },
    ).json()["data"]
    r_watch = client.post(
        "/api/v1/import-watch",
        json={
            "source_path": "/media/downloads/电视剧",
            "strategy": "hardlink",
            "kind": "tv",
        },
    )
    assert r_watch.status_code == 200, r_watch.text

    # 模拟 TMDB 建档，不发外网请求
    async def fake_ensure(self, kind: MediaKind, tmdb_id: int, extra_aliases=None):
        item = MediaItem(
            kind=kind.value,
            tmdb_id=tmdb_id,
            title="迷宫饭",
            original_title="Dungeon Meshi",
            year=2024,
            aliases=[],
        )
        self._session.add(item)
        await self._session.flush()
        return item

    from movieclaw_api.services.media_library import MediaLibraryService

    monkeypatch.setattr(MediaLibraryService, "ensure_media_item", fake_ensure)

    r = client.post(
        "/api/v1/downloaders/submit-url",
        json={
            "url": f"magnet:?xt=urn:btih:{_HEX_HASH}",
            "auto_route": True,
            "media_kind": "tv",
            "tmdb_id": 209867,
            "title": "迷宫饭",
            "owner": "plugin:mikan-subscribe",
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["save_path"] == "/downloads/电视剧"
    assert _TrackingDownloader.captured[-1].save_path == "/downloads/电视剧"
    assert _TrackingDownloader.captured[-1].category == "movieclaw"
    assert "plugin:mikan-subscribe" in _TrackingDownloader.captured[-1].tags

    async def _load_intent() -> ManualDownloadIntent | None:
        async with get_database().session() as s:
            res = await s.execute(
                select(ManualDownloadIntent).where(ManualDownloadIntent.info_hash == _HEX_HASH)
            )
            return res.scalar_one_or_none()

    intent = asyncio.run(_load_intent())
    assert intent is not None
    assert intent.library_id == lib["id"]
    assert intent.downloader_id == dl_id
    assert intent.site_id is None
    assert intent.save_path == "/media/downloads/电视剧"
    assert intent.owner == "plugin:mikan-subscribe"


def test_submit_url_library_with_tmdb_anchors_and_save_path_mapping_guard(
    client, monkeypatch
) -> None:
    _add_default_downloader(
        client,
        path_mappings=[{"local": "/media/downloads", "remote": "/downloads"}],
    )
    lib = client.post(
        "/api/v1/libraries",
        json={
            "name": "日番剧集",
            "kind": "tv",
            "root_paths": ["/media/clawlink/电视剧/动漫"],
        },
    ).json()["data"]
    client.post(
        "/api/v1/import-watch",
        json={
            "source_path": "/media/downloads/电视剧",
            "strategy": "hardlink",
            "library_id": lib["id"],
        },
    )

    async def fake_ensure(self, kind: MediaKind, tmdb_id: int, extra_aliases=None):
        item = MediaItem(
            kind=kind.value,
            tmdb_id=tmdb_id,
            title="葬送的芙莉莲",
            original_title="Sousou no Frieren",
            year=2023,
            aliases=[],
        )
        self._session.add(item)
        await self._session.flush()
        return item

    from movieclaw_api.services.media_library import MediaLibraryService

    monkeypatch.setattr(MediaLibraryService, "ensure_media_item", fake_ensure)

    h2 = hashlib.sha1(b"frieren-ep01").hexdigest()
    r = client.post(
        "/api/v1/downloaders/submit-url",
        json={
            "url": f"magnet:?xt=urn:btih:{h2}",
            "library_id": lib["id"],
            "media_kind": "tv",
            "tmdb_id": 209868,
            "title": "葬送的芙莉莲",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["save_path"] == "/downloads/电视剧"

    async def _load_intent() -> ManualDownloadIntent | None:
        async with get_database().session() as s:
            res = await s.execute(
                select(ManualDownloadIntent).where(ManualDownloadIntent.info_hash == h2)
            )
            return res.scalar_one_or_none()

    intent = asyncio.run(_load_intent())
    assert intent is not None
    assert intent.library_id == lib["id"]
    assert intent.site_id is None
    assert intent.owner == "manual"

    # 未被 path_mappings 覆盖的 save_path 被守门拒绝（400）
    r_unmapped = client.post(
        "/api/v1/downloaders/submit-url",
        json={"url": f"magnet:?xt=urn:btih:{_HEX_HASH}", "save_path": "/unmapped/dir"},
    )
    assert r_unmapped.status_code == 400


# ---- 5. 鉴权（401 / 403 / 200）与插件 HOST_OPS 调用 ------------------------


def test_submit_url_auth_and_host_ops(tmp_path, monkeypatch) -> None:
    from movieclaw_api.services.auth import reset_auth_state
    from movieclaw_api.settings.store import reset_setting_store
    from movieclaw_db.crypto import reset_secret_box

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'auth.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SITE_CONFIGS_DIR", str(tmp_path / "site-configs"))
    monkeypatch.setenv("MOVIECLAW_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("TMDB_API_KEY", "0" * 32)
    get_settings.cache_clear()
    reset_setting_store()
    reset_secret_box()
    reset_auth_state()
    durable_events.reset_state()

    _TrackingDownloader.captured = []
    _TrackingDownloader.seen_hashes = {}
    monkeypatch.setattr(downloader_config_service, "create_downloader", _TrackingDownloader)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", _TrackingDownloader)

    from movieclaw_api.app import create_app
    from movieclaw_api.services.media_library import MediaLibraryService

    async def fake_ensure(self, kind: MediaKind, tmdb_id: int, extra_aliases=None):
        item = MediaItem(
            kind=kind.value,
            tmdb_id=tmdb_id,
            title="迷宫饭",
            original_title="Dungeon Meshi",
            year=2024,
            aliases=[],
        )
        self._session.add(item)
        await self._session.flush()
        return item

    monkeypatch.setattr(MediaLibraryService, "ensure_media_item", fake_ensure)

    app = create_app()
    with TestClient(app, headers={"Accept-Language": "zh-Hans"}) as c:
        # 初始化管理员账户
        r_setup = c.post(
            "/api/v1/auth/bootstrap",
            json={"username": "admin", "password": "AdminPass123!"},
        )
        assert r_setup.status_code == 200, r_setup.text
        admin_cookie = c.cookies.get("movieclaw_session")
        assert admin_cookie
        c.cookies.clear()

        # 匿名调用必须 401
        r_anon = c.post(
            "/api/v1/downloaders/submit-url",
            json={"url": f"magnet:?xt=urn:btih:{_HEX_HASH}"},
        )
        assert r_anon.status_code == 401

        # 管理员签发 API Token
        r_tok = c.post(
            "/api/v1/auth/tokens",
            cookies={"movieclaw_session": admin_cookie},
            json={"name": "ops-test"},
        )
        assert r_tok.status_code == 200, r_tok.text
        admin_token = r_tok.json()["data"]["token"]
        admin_hdr = {"Authorization": f"Bearer {admin_token}"}

        # 建一个有 allow_direct_download=True 的普通成员并登录
        r_mem = c.post(
            "/api/v1/members",
            headers=admin_hdr,
            json={
                "username": "kid",
                "password": "MemberPass123!",
                "allow_direct_download": True,
            },
        )
        assert r_mem.status_code == 200, r_mem.text
        c.cookies.clear()
        r_login = c.post(
            "/api/v1/auth/login",
            json={"username": "kid", "password": "MemberPass123!"},
        )
        assert r_login.status_code == 200, r_login.text
        member_cookie = {"movieclaw_session": c.cookies.get("movieclaw_session")}
        c.cookies.clear()

        # 普通成员（即使有 allow_direct_download）调 submit-url 必须 403
        r_forbid = c.post(
            "/api/v1/downloaders/submit-url",
            cookies=member_cookie,
            json={"url": f"magnet:?xt=urn:btih:{_HEX_HASH}"},
        )
        assert r_forbid.status_code == 403

        # 管理员先配好下载器、库、监听导入规则
        r_dl = c.post(
            "/api/v1/downloaders",
            headers=admin_hdr,
            json={
                "name": "qb",
                "client_type": "qbittorrent",
                "url": "http://192.168.2.17:8080",
            },
        )
        assert r_dl.status_code == 200
        lib = c.post(
            "/api/v1/libraries",
            headers=admin_hdr,
            json={"name": "日番剧集", "kind": "tv", "root_paths": ["/media/clawlink/anime"]},
        ).json()["data"]
        c.post(
            "/api/v1/import-watch",
            headers=admin_hdr,
            json={"source_path": "/media/downloads/tv", "strategy": "hardlink", "kind": "tv"},
        )

        # 管理员令牌直调成功（200）
        r_admin = c.post(
            "/api/v1/downloaders/submit-url",
            headers=admin_hdr,
            json={"url": f"magnet:?xt=urn:btih:{_HEX_HASH}"},
        )
        assert r_admin.status_code == 200, r_admin.text
        assert r_admin.json()["data"]["info_hash"] == _HEX_HASH

        # 插件经 HOST_OPS 调用 dl.submit-url：授权者成功且 owner 强制为真实插件身份
        holder: dict = {}

        @plugin(
            "mikan-subscribe",
            title="蜜柑追番",
            inject=(HOST_OPS,),
            permissions=("dl.submit-url",),
        )
        async def mikan_caller(ctx) -> None:
            holder["ok_ops"] = await ctx.use(HOST_OPS).client(ctx)

        @plugin(
            "readonly-plugin",
            title="只读插件",
            inject=(HOST_OPS,),
            permissions=("dl.list",),
        )
        async def ro_caller(ctx) -> None:
            holder["ro_ops"] = await ctx.use(HOST_OPS).client(ctx)

        f1 = c.portal.call(app.state.kernel.mount, Entry("mikan-subscribe", mikan_caller))
        f2 = c.portal.call(app.state.kernel.mount, Entry("readonly-plugin", ro_caller))
        assert f1.state.value == "active" and f2.state.value == "active"

        # 未声明 dl.submit-url 的插件被拒绝（403）
        with pytest.raises(OpsError) as denied:
            c.portal.call(
                lambda: holder["ro_ops"].call(
                    "dl.submit-url", {"url": f"magnet:?xt=urn:btih:{_HEX_HASH}"}
                )
            )
        assert denied.value.status == 403
        assert denied.value.code == "PLUGIN_OPERATION_DENIED"

        # 授权插件调用成功，且即使入参传假 owner，入库锚定仍强制记真实插件身份
        h_plugin = hashlib.sha1(b"plugin-direct").hexdigest()
        res = c.portal.call(
            lambda: holder["ok_ops"].call(
                "dl.submit-url",
                {
                    "url": f"magnet:?xt=urn:btih:{h_plugin}",
                    "auto_route": True,
                    "media_kind": "tv",
                    "tmdb_id": 209867,
                    "title": "迷宫饭",
                    "owner": "plugin:spoofed",
                },
            )
        )
        assert res["info_hash"] == h_plugin
        assert res["save_path"] == "/media/downloads/tv"

        async def _load_plugin_intent() -> ManualDownloadIntent | None:
            async with get_database().session() as s:
                q = await s.execute(
                    select(ManualDownloadIntent).where(ManualDownloadIntent.info_hash == h_plugin)
                )
                return q.scalar_one_or_none()

        intent = c.portal.call(_load_plugin_intent)
        assert intent is not None
        assert intent.library_id == lib["id"]
        assert intent.owner == "plugin:mikan-subscribe"
        assert intent.site_id is None

    reset_setting_store()
    reset_secret_box()
    reset_auth_state()
    get_settings.cache_clear()
    durable_events.reset_state()
