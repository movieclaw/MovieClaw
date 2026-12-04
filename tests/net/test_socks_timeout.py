"""SOCKS5 代理握手超时、连接清理与端到端恢复测试。

覆盖线上真实故障：局域网 SOCKS5 代理 TCP 建连秒通，但在 SOCKS5 认证或
CONNECT 握手阶段卡住不回包。原生 httpcore 1.0.x 的 ``_init_socks5_connection``
未传 timeout，导致请求协程永久挂死并拖死定时任务；且失败/取消时未关闭底层
stream、未置 ``_connect_failed``。
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import struct
import time

import httpx
import pytest

from movieclaw_net import (
    CircuitOpenError,
    EgressConfig,
    ProxyMode,
    apply_egress_config,
    build_sync_http_transport,
    egress_transport,
    get_breaker,
    reset_all_breakers,
)
from movieclaw_tracker.http import HttpClient
from movieclaw_tracker.ratelimit import reset_limiters


@pytest.fixture(autouse=True)
def _clean_state():
    apply_egress_config(EgressConfig())
    reset_all_breakers()
    reset_limiters()
    yield
    apply_egress_config(EgressConfig())
    reset_all_breakers()
    reset_limiters()


async def _start_proxy_server(handler):
    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port


async def _read_socks5_connect_target(reader: asyncio.StreamReader) -> tuple[str, int]:
    header = await reader.readexactly(4)
    ver, cmd, _rsv, atyp = header
    assert ver == 5 and cmd == 1
    if atyp == 1:  # IPv4
        host = socket.inet_ntoa(await reader.readexactly(4))
    elif atyp == 3:  # Domain
        length = (await reader.readexactly(1))[0]
        host = (await reader.readexactly(length)).decode("ascii")
    elif atyp == 4:  # IPv6
        host = socket.inet_ntop(socket.AF_INET6, await reader.readexactly(16))
    else:
        raise AssertionError(f"unsupported atyp: {atyp}")
    (port,) = struct.unpack("!H", await reader.readexactly(2))
    return host, port


# ---------------------------------------------------------------------------
# 单元测试：各握手阶段卡死、异常、取消与同步客户端
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("hang_stage", ["auth_greeting", "connect_reply"])
async def test_async_socks5_handshake_timeout_and_socket_cleanup(hang_stage: str):
    """SOCKS5 认证或 CONNECT 阶段挂起时必须在 connect 超时内失败、关掉 socket 且计入熔断。"""
    client_closed = asyncio.Event()

    async def hanging_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            greeting = await reader.readexactly(3)
            assert greeting[:2] == b"\x05\x01"
            if hang_stage == "connect_reply":
                writer.write(b"\x05\x00")  # NO_AUTH
                await writer.drain()
                await _read_socks5_connect_target(reader)
            # 故意不回包，等待客户端超时主动断连
            data = await reader.read(16)
            if data == b"":
                client_closed.set()
        finally:
            writer.close()
            await writer.wait_closed()

    server, port = await _start_proxy_server(hanging_proxy)
    try:
        apply_egress_config(
            EgressConfig(
                proxy_mode=ProxyMode.MANUAL,
                proxy_url=f"socks5://127.0.0.1:{port}",
                proxy_services=frozenset({"site:mteam"}),
            )
        )
        transport = egress_transport("site:mteam")
        async with httpx.AsyncClient(
            transport=transport, timeout=httpx.Timeout(2.0, connect=0.15)
        ) as client:
            start = time.monotonic()
            with pytest.raises(httpx.ConnectTimeout):
                await client.get("http://example.invalid/api")
            elapsed = time.monotonic() - start
            assert elapsed < 1.0, (
                f"SOCKS5 handshake should time out near 0.15s, took {elapsed:.2f}s"
            )

            # 客户端必须主动关掉底层 TCP 连接，不能留下泄漏的 ESTABLISHED socket
            await asyncio.wait_for(client_closed.wait(), timeout=1.0)
            # 连接池中不能留下非 closed 的僵尸 CONNECTING 连接
            pool = transport._inner._pool
            assert all(c.is_closed() for c in pool.connections)
            # 超时已计入熔断器（默认阈值 3，再失败 2 次即打开）
            assert get_breaker("site:mteam")._consecutive_failures == 1
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_async_socks5_auth_timeout_and_reject():
    """带账号密码的 SOCKS5 代理：密码认证阶段卡死超时，认证拒绝抛 ProxyError。"""
    mode = "hang"

    async def auth_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            greeting = await reader.readexactly(3)
            assert greeting == b"\x05\x01\x02"  # USERNAME/PASSWORD
            writer.write(b"\x05\x02")
            await writer.drain()
            # 读 RFC 1929 subnegotiation: ver(1) ulen(1) user plen(1) pass
            hdr = await reader.readexactly(2)
            assert hdr[0] == 1
            await reader.readexactly(hdr[1])
            plen = (await reader.readexactly(1))[0]
            await reader.readexactly(plen)
            if mode == "hang":
                await reader.read(16)
            else:
                writer.write(b"\x01\x01")  # auth failed
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server, port = await _start_proxy_server(auth_proxy)
    try:
        apply_egress_config(
            EgressConfig(
                proxy_mode=ProxyMode.MANUAL,
                proxy_url=f"socks5://alice:secret@127.0.0.1:{port}",
                proxy_services=frozenset({"tmdb"}),
            )
        )
        async with httpx.AsyncClient(
            transport=egress_transport("tmdb"), timeout=httpx.Timeout(2.0, connect=0.15)
        ) as client:
            with pytest.raises(httpx.ConnectTimeout):
                await client.get("http://example.invalid/3/configuration")

            mode = "reject"
            with pytest.raises(httpx.ProxyError):
                await client.get("http://example.invalid/3/configuration")
            assert get_breaker("tmdb")._consecutive_failures == 2
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [b"", b"HTTP/1.1 400 Bad Request\r\n\r\n"])
async def test_async_socks5_eof_or_garbage_raises_proxy_error(payload: bytes):
    """代理握手时直接断连或返回非 SOCKS5 垃圾字节（如错配 HTTP 端口）应转 ProxyError。"""

    async def bad_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            await reader.read(16)
            if payload:
                writer.write(payload)
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server, port = await _start_proxy_server(bad_proxy)
    try:
        apply_egress_config(
            EgressConfig(
                proxy_mode=ProxyMode.MANUAL,
                proxy_url=f"socks5://127.0.0.1:{port}",
                proxy_services=frozenset({"tmdb"}),
            )
        )
        async with httpx.AsyncClient(
            transport=egress_transport("tmdb"), timeout=httpx.Timeout(2.0, connect=0.5)
        ) as client:
            with pytest.raises(httpx.ProxyError):
                await client.get("http://example.invalid/test")
            assert get_breaker("tmdb")._consecutive_failures == 1
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_async_socks5_cancellation_closes_socket_and_marks_failed():
    """握手期间任务被取消：必须关闭底层 socket 且不得在连接池残留僵尸 CONNECTING 连接。"""
    entered = asyncio.Event()
    client_closed = asyncio.Event()

    async def slow_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            await reader.readexactly(3)
            entered.set()
            data = await reader.read(16)
            if data == b"":
                client_closed.set()
        finally:
            writer.close()
            await writer.wait_closed()

    server, port = await _start_proxy_server(slow_proxy)
    try:
        apply_egress_config(
            EgressConfig(
                proxy_mode=ProxyMode.MANUAL,
                proxy_url=f"socks5://127.0.0.1:{port}",
                proxy_services=frozenset({"site:chdbits"}),
            )
        )
        transport = egress_transport("site:chdbits")
        async with httpx.AsyncClient(
            transport=transport, timeout=httpx.Timeout(10.0, connect=10.0)
        ) as client:
            task = asyncio.create_task(client.get("http://example.invalid/torrents.php"))
            await asyncio.wait_for(entered.wait(), timeout=2.0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

            await asyncio.wait_for(client_closed.wait(), timeout=1.0)
            pool = transport._inner._pool
            assert all(c.is_closed() for c in pool.connections)
    finally:
        server.close()
        await server.wait_closed()


def test_sync_socks5_handshake_timeout_and_cleanup():
    """同步 httpx.Client（app_update 模型/版本下载路径）走 SOCKS5 握手卡死时同样按时超时。"""
    import threading

    closed = threading.Event()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def _serve():
        try:
            conn, _ = srv.accept()
            try:
                conn.recv(16)
                # 卡住不回，等客户端超时关闭
                if conn.recv(16) == b"":
                    closed.set()
            finally:
                conn.close()
        finally:
            srv.close()

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()

    start = time.monotonic()
    with (
        httpx.Client(
            transport=build_sync_http_transport(
                proxy=f"socks5://127.0.0.1:{port}", trust_env=False
            ),
            trust_env=False,
            timeout=httpx.Timeout(2.0, connect=0.15),
        ) as client,
        pytest.raises(httpx.ConnectTimeout),
    ):
        client.get("http://example.invalid/release.tar.gz")
    elapsed = time.monotonic() - start
    assert elapsed < 1.0, f"Sync SOCKS5 handshake should time out near 0.15s, took {elapsed:.2f}s"
    assert closed.wait(timeout=1.0)
    thread.join(timeout=1.0)


# ---------------------------------------------------------------------------
# 端到端测试：真实本地 SOCKS5 代理 + 真实上游 HTTP 服务 + HttpClient 熔断与自愈
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("scheme", ["socks5", "socks5h"])
async def test_e2e_tracker_http_client_recovers_after_socks5_proxy_stall(scheme: str):
    """端到端复现 NAS 场景：
    1. PT 站点客户端（movieclaw_tracker.HttpClient）走 SOCKS5 代理；
    2. 代理先在 CONNECT 阶段静默卡死 → 请求按 connect 超时快速失败，连续 3 次触发熔断；
    3. 代理恢复转发且熔断器重置后，同一个客户端透明通过 SOCKS5 隧道拿到真实上游 200 响应。
    """
    proxy_healthy = False
    open_proxy_conns = 0
    upstream_hits = 0

    async def upstream_http(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        nonlocal upstream_hits
        try:
            await reader.readuntil(b"\r\n\r\n")
            upstream_hits += 1
            body = b'{"ok":true,"items":["S01E11","S01E12"]}'
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json\r\n"
                b"Connection: close\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode()
                + body
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter):
        try:
            while chunk := await src.read(4096):
                dst.write(chunk)
                await dst.drain()
        except Exception:
            pass
        finally:
            with contextlib.suppress(Exception):
                dst.write_eof()

    async def socks5_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        nonlocal open_proxy_conns
        open_proxy_conns += 1
        up_writer = None
        try:
            greeting = await reader.readexactly(3)
            assert greeting[:2] == b"\x05\x01"
            writer.write(b"\x05\x00")
            await writer.drain()
            target_host, target_port = await _read_socks5_connect_target(reader)

            if not proxy_healthy:
                # 复现故障：收到 CONNECT 后静默挂起，等待客户端超时关闭
                await reader.read(16)
                return

            up_reader, up_writer = await asyncio.open_connection(target_host, target_port)
            writer.write(b"\x05\x00\x00\x01" + socket.inet_aton("127.0.0.1") + struct.pack("!H", 0))
            await writer.drain()
            await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))
        finally:
            open_proxy_conns -= 1
            if up_writer is not None:
                up_writer.close()
                await up_writer.wait_closed()
            writer.close()
            await writer.wait_closed()

    upstream_server = await asyncio.start_server(upstream_http, "127.0.0.1", 0)
    upstream_port = upstream_server.sockets[0].getsockname()[1]
    proxy_server, proxy_port = await _start_proxy_server(socks5_proxy)

    try:
        apply_egress_config(
            EgressConfig(
                proxy_mode=ProxyMode.MANUAL,
                proxy_url=f"{scheme}://127.0.0.1:{proxy_port}",
                proxy_services=frozenset({"site:mteam"}),
            )
        )
        async with HttpClient(
            site_id="mteam",
            timeout=0.2,
            max_retries=1,
            min_request_interval=0.001,
        ) as client:
            url = f"http://127.0.0.1:{upstream_port}/api/torrent/search"

            # 阶段 1：代理卡死，3 次均在超时内返回并触发熔断（绝不永久挂起）
            for _ in range(3):
                with pytest.raises(httpx.ConnectTimeout):
                    await client.get(url)
            assert get_breaker("site:mteam").is_open

            # 第 4 次被熔断器毫秒级拦截
            start = time.monotonic()
            with pytest.raises(CircuitOpenError):
                await client.get(url)
            assert time.monotonic() - start < 0.05
            assert upstream_hits == 0

            # 等代理侧感知到客户端全部断开：零连接泄漏
            for _ in range(40):
                if open_proxy_conns == 0:
                    break
                await asyncio.sleep(0.025)
            assert open_proxy_conns == 0

            # 阶段 2：代理恢复且熔断器复位，同一客户端恢复正常拉取种子
            proxy_healthy = True
            get_breaker("site:mteam").reset()
            resp = await client.get(url)
            assert resp.status_code == 200
            assert resp.json() == {"ok": True, "items": ["S01E11", "S01E12"]}
            assert upstream_hits == 1
    finally:
        proxy_server.close()
        await proxy_server.wait_closed()
        upstream_server.close()
        await upstream_server.wait_closed()
