"""带超时与连接清理的 SOCKS5 transport 构造器。

背景
----
``httpcore`` 1.0.x 的 ``AsyncSocks5Connection`` / ``Socks5Connection`` 存在三个缺陷：

1. ``_init_socks5_connection()`` 调用 ``stream.write()`` / ``stream.read()`` 时完全不传
   ``timeout``（默认 ``None``），底层退化为 ``anyio.fail_after(None)`` 无限等待；
   局域网代理 TCP 建连秒通，但若代理在 SOCKS5 握手阶段卡住或半开未回包，请求协程会
   永久挂死，连带拖死 ``max_instances=1`` 的定时任务与互斥锁；
2. 建连异常捕获写的是 ``except Exception`` 而非 ``BaseException``，协程被取消时
   ``_connect_failed`` 仍是 ``False``，会在连接池留下永不回收的僵尸 ``CONNECTING`` 条目；
3. 握手失败或取消时未关闭已打开的底层 ``stream``，导致 TCP 连接泄漏。

本模块不全局 monkey-patch ``httpcore``，仅在构造 ``httpx.AsyncHTTPTransport`` /
``httpx.HTTPTransport`` 时，将 SOCKS5 连接池的 ``create_connection`` 替换为修复版连接类：
- 把 ``connect`` 超时作为总截止时间贯穿 TCP 建连、SOCKS5 认证/CONNECT 握手与 TLS 握手；
- SOCKS5 握手阶段的读写超时统一转为 ``httpcore.ConnectTimeout``（``httpx`` 映射为
  ``httpx.ConnectTimeout``，重试与熔断链路保持一致）；
- 对端提前断连或协议异常转为 ``httpcore.ProxyError``；
- 任意异常或取消均标记 ``_connect_failed = True`` 并关闭底层 ``stream``。
"""

from __future__ import annotations

import contextlib
import ssl
import time
from typing import Any

import anyio
import httpcore
import httpx
import socksio
import socksio.socks5
from httpcore._async.socks_proxy import (
    AUTH_METHODS,
    REPLY_CODES,
    AsyncSocks5Connection,
)
from httpcore._sync.socks_proxy import Socks5Connection


def _remaining(deadline: float | None) -> float | None:
    if deadline is None:
        return None
    left = deadline - time.monotonic()
    if left <= 0:
        raise httpcore.ConnectTimeout("SOCKS5 handshake timed out")
    return left


async def _read_socks5_async(
    stream: httpcore.AsyncNetworkStream,
    conn: socksio.socks5.SOCKS5Connection,
    deadline: float | None,
) -> Any:
    try:
        incoming = await stream.read(max_bytes=4096, timeout=_remaining(deadline))
    except (httpcore.ReadTimeout, httpcore.WriteTimeout) as exc:
        raise httpcore.ConnectTimeout("SOCKS5 handshake timed out") from exc
    if not incoming:
        raise httpcore.ProxyError("Proxy server closed connection during SOCKS5 handshake.")
    try:
        return conn.receive_data(incoming)
    except socksio.ProtocolError as exc:
        raise httpcore.ProxyError(f"Invalid SOCKS5 response from proxy server: {exc}") from exc


async def _write_socks5_async(
    stream: httpcore.AsyncNetworkStream,
    data: bytes,
    deadline: float | None,
) -> None:
    try:
        await stream.write(data, timeout=_remaining(deadline))
    except (httpcore.ReadTimeout, httpcore.WriteTimeout) as exc:
        raise httpcore.ConnectTimeout("SOCKS5 handshake timed out") from exc


async def _init_socks5_async(
    stream: httpcore.AsyncNetworkStream,
    *,
    host: bytes,
    port: int,
    auth: tuple[bytes, bytes] | None = None,
    deadline: float | None = None,
) -> None:
    conn = socksio.socks5.SOCKS5Connection()

    auth_method = (
        socksio.socks5.SOCKS5AuthMethod.NO_AUTH_REQUIRED
        if auth is None
        else socksio.socks5.SOCKS5AuthMethod.USERNAME_PASSWORD
    )
    conn.send(socksio.socks5.SOCKS5AuthMethodsRequest([auth_method]))
    await _write_socks5_async(stream, conn.data_to_send(), deadline)

    response = await _read_socks5_async(stream, conn, deadline)
    if not isinstance(response, socksio.socks5.SOCKS5AuthReply):
        raise httpcore.ProxyError("Unexpected SOCKS5 auth reply from proxy server.")
    if response.method != auth_method:
        requested = AUTH_METHODS.get(auth_method, "UNKNOWN")
        responded = AUTH_METHODS.get(response.method, "UNKNOWN")
        raise httpcore.ProxyError(
            f"Requested {requested} from proxy server, but got {responded}."
        )

    if response.method == socksio.socks5.SOCKS5AuthMethod.USERNAME_PASSWORD:
        assert auth is not None
        username, password = auth
        conn.send(socksio.socks5.SOCKS5UsernamePasswordRequest(username, password))
        await _write_socks5_async(stream, conn.data_to_send(), deadline)

        response = await _read_socks5_async(stream, conn, deadline)
        if not isinstance(response, socksio.socks5.SOCKS5UsernamePasswordReply):
            raise httpcore.ProxyError("Unexpected SOCKS5 username/password reply.")
        if not response.success:
            raise httpcore.ProxyError("Invalid username/password")

    conn.send(
        socksio.socks5.SOCKS5CommandRequest.from_address(
            socksio.socks5.SOCKS5Command.CONNECT, (host, port)
        )
    )
    await _write_socks5_async(stream, conn.data_to_send(), deadline)

    response = await _read_socks5_async(stream, conn, deadline)
    if not isinstance(response, socksio.socks5.SOCKS5Reply):
        raise httpcore.ProxyError("Unexpected SOCKS5 connect reply from proxy server.")
    if response.reply_code != socksio.socks5.SOCKS5ReplyCode.SUCCEEDED:
        reply_code = REPLY_CODES.get(response.reply_code, "UNKNOWN")
        raise httpcore.ProxyError(f"Proxy Server could not connect: {reply_code}.")


def _read_socks5_sync(
    stream: httpcore.NetworkStream,
    conn: socksio.socks5.SOCKS5Connection,
    deadline: float | None,
) -> Any:
    try:
        incoming = stream.read(max_bytes=4096, timeout=_remaining(deadline))
    except (httpcore.ReadTimeout, httpcore.WriteTimeout) as exc:
        raise httpcore.ConnectTimeout("SOCKS5 handshake timed out") from exc
    if not incoming:
        raise httpcore.ProxyError("Proxy server closed connection during SOCKS5 handshake.")
    try:
        return conn.receive_data(incoming)
    except socksio.ProtocolError as exc:
        raise httpcore.ProxyError(f"Invalid SOCKS5 response from proxy server: {exc}") from exc


def _write_socks5_sync(
    stream: httpcore.NetworkStream,
    data: bytes,
    deadline: float | None,
) -> None:
    try:
        stream.write(data, timeout=_remaining(deadline))
    except (httpcore.ReadTimeout, httpcore.WriteTimeout) as exc:
        raise httpcore.ConnectTimeout("SOCKS5 handshake timed out") from exc


def _init_socks5_sync(
    stream: httpcore.NetworkStream,
    *,
    host: bytes,
    port: int,
    auth: tuple[bytes, bytes] | None = None,
    deadline: float | None = None,
) -> None:
    conn = socksio.socks5.SOCKS5Connection()

    auth_method = (
        socksio.socks5.SOCKS5AuthMethod.NO_AUTH_REQUIRED
        if auth is None
        else socksio.socks5.SOCKS5AuthMethod.USERNAME_PASSWORD
    )
    conn.send(socksio.socks5.SOCKS5AuthMethodsRequest([auth_method]))
    _write_socks5_sync(stream, conn.data_to_send(), deadline)

    response = _read_socks5_sync(stream, conn, deadline)
    if not isinstance(response, socksio.socks5.SOCKS5AuthReply):
        raise httpcore.ProxyError("Unexpected SOCKS5 auth reply from proxy server.")
    if response.method != auth_method:
        requested = AUTH_METHODS.get(auth_method, "UNKNOWN")
        responded = AUTH_METHODS.get(response.method, "UNKNOWN")
        raise httpcore.ProxyError(
            f"Requested {requested} from proxy server, but got {responded}."
        )

    if response.method == socksio.socks5.SOCKS5AuthMethod.USERNAME_PASSWORD:
        assert auth is not None
        username, password = auth
        conn.send(socksio.socks5.SOCKS5UsernamePasswordRequest(username, password))
        _write_socks5_sync(stream, conn.data_to_send(), deadline)

        response = _read_socks5_sync(stream, conn, deadline)
        if not isinstance(response, socksio.socks5.SOCKS5UsernamePasswordReply):
            raise httpcore.ProxyError("Unexpected SOCKS5 username/password reply.")
        if not response.success:
            raise httpcore.ProxyError("Invalid username/password")

    conn.send(
        socksio.socks5.SOCKS5CommandRequest.from_address(
            socksio.socks5.SOCKS5Command.CONNECT, (host, port)
        )
    )
    _write_socks5_sync(stream, conn.data_to_send(), deadline)

    response = _read_socks5_sync(stream, conn, deadline)
    if not isinstance(response, socksio.socks5.SOCKS5Reply):
        raise httpcore.ProxyError("Unexpected SOCKS5 connect reply from proxy server.")
    if response.reply_code != socksio.socks5.SOCKS5ReplyCode.SUCCEEDED:
        reply_code = REPLY_CODES.get(response.reply_code, "UNKNOWN")
        raise httpcore.ProxyError(f"Proxy Server could not connect: {reply_code}.")


class _TimedAsyncSocks5Connection(AsyncSocks5Connection):
    """在 SOCKS5 握手全过程执行 connect 超时并在失败/取消时关闭底层 stream。"""

    async def handle_async_request(self, request: httpcore.Request) -> httpcore.Response:
        timeouts = request.extensions.get("timeout", {})
        sni_hostname = request.extensions.get("sni_hostname", None)
        timeout = timeouts.get("connect", None)
        deadline = None if timeout is None else time.monotonic() + timeout

        async with self._connect_lock:
            if self._connect_failed:
                raise httpcore.ConnectionNotAvailable()
            if self._connection is None:
                stream: httpcore.AsyncNetworkStream | None = None
                try:
                    stream = await self._network_backend.connect_tcp(
                        host=self._proxy_origin.host.decode("ascii"),
                        port=self._proxy_origin.port,
                        timeout=_remaining(deadline),
                    )
                    await _init_socks5_async(
                        stream=stream,
                        host=self._remote_origin.host,
                        port=self._remote_origin.port,
                        auth=self._proxy_auth,
                        deadline=deadline,
                    )
                    if self._remote_origin.scheme == b"https":
                        ssl_context = (
                            httpcore.default_ssl_context()
                            if self._ssl_context is None
                            else self._ssl_context
                        )
                        alpn_protocols = ["http/1.1", "h2"] if self._http2 else ["http/1.1"]
                        ssl_context.set_alpn_protocols(alpn_protocols)
                        stream = await stream.start_tls(
                            ssl_context=ssl_context,
                            server_hostname=sni_hostname
                            or self._remote_origin.host.decode("ascii"),
                            timeout=_remaining(deadline),
                        )

                    ssl_object = stream.get_extra_info("ssl_object")
                    http2_negotiated = (
                        ssl_object is not None and ssl_object.selected_alpn_protocol() == "h2"
                    )
                    if http2_negotiated or (self._http2 and not self._http1):
                        self._connection = httpcore.AsyncHTTP2Connection(
                            origin=self._remote_origin,
                            stream=stream,
                            keepalive_expiry=self._keepalive_expiry,
                        )
                    else:
                        self._connection = httpcore.AsyncHTTP11Connection(
                            origin=self._remote_origin,
                            stream=stream,
                            keepalive_expiry=self._keepalive_expiry,
                        )
                except BaseException:
                    self._connect_failed = True
                    if stream is not None and self._connection is None:
                        with anyio.CancelScope(shield=True), contextlib.suppress(Exception):
                            await stream.aclose()
                    raise
            elif not self._connection.is_available():
                raise httpcore.ConnectionNotAvailable()

        return await self._connection.handle_async_request(request)


class _TimedSocks5Connection(Socks5Connection):
    """同步版：在 SOCKS5 握手全过程执行 connect 超时并在失败时关闭底层 stream。"""

    def handle_request(self, request: httpcore.Request) -> httpcore.Response:
        timeouts = request.extensions.get("timeout", {})
        sni_hostname = request.extensions.get("sni_hostname", None)
        timeout = timeouts.get("connect", None)
        deadline = None if timeout is None else time.monotonic() + timeout

        with self._connect_lock:
            if self._connect_failed:
                raise httpcore.ConnectionNotAvailable()
            if self._connection is None:
                stream: httpcore.NetworkStream | None = None
                try:
                    stream = self._network_backend.connect_tcp(
                        host=self._proxy_origin.host.decode("ascii"),
                        port=self._proxy_origin.port,
                        timeout=_remaining(deadline),
                    )
                    _init_socks5_sync(
                        stream=stream,
                        host=self._remote_origin.host,
                        port=self._remote_origin.port,
                        auth=self._proxy_auth,
                        deadline=deadline,
                    )
                    if self._remote_origin.scheme == b"https":
                        ssl_context = (
                            httpcore.default_ssl_context()
                            if self._ssl_context is None
                            else self._ssl_context
                        )
                        alpn_protocols = ["http/1.1", "h2"] if self._http2 else ["http/1.1"]
                        ssl_context.set_alpn_protocols(alpn_protocols)
                        stream = stream.start_tls(
                            ssl_context=ssl_context,
                            server_hostname=sni_hostname
                            or self._remote_origin.host.decode("ascii"),
                            timeout=_remaining(deadline),
                        )

                    ssl_object = stream.get_extra_info("ssl_object")
                    http2_negotiated = (
                        ssl_object is not None and ssl_object.selected_alpn_protocol() == "h2"
                    )
                    if http2_negotiated or (self._http2 and not self._http1):
                        self._connection = httpcore.HTTP2Connection(
                            origin=self._remote_origin,
                            stream=stream,
                            keepalive_expiry=self._keepalive_expiry,
                        )
                    else:
                        self._connection = httpcore.HTTP11Connection(
                            origin=self._remote_origin,
                            stream=stream,
                            keepalive_expiry=self._keepalive_expiry,
                        )
                except BaseException:
                    self._connect_failed = True
                    if stream is not None and self._connection is None:
                        with contextlib.suppress(Exception):
                            stream.close()
                    raise
            elif not self._connection.is_available():
                raise httpcore.ConnectionNotAvailable()

        return self._connection.handle_request(request)


def _patch_async_socks_pool(pool: httpcore.AsyncSOCKSProxy) -> None:
    def create_connection(origin: httpcore.Origin) -> httpcore.AsyncConnectionInterface:
        return _TimedAsyncSocks5Connection(
            proxy_origin=pool._proxy_url.origin,
            remote_origin=origin,
            proxy_auth=pool._proxy_auth,
            ssl_context=pool._ssl_context,
            keepalive_expiry=pool._keepalive_expiry,
            http1=pool._http1,
            http2=pool._http2,
            network_backend=pool._network_backend,
        )

    pool.create_connection = create_connection  # type: ignore[method-assign]


def _patch_sync_socks_pool(pool: httpcore.SOCKSProxy) -> None:
    def create_connection(origin: httpcore.Origin) -> httpcore.ConnectionInterface:
        return _TimedSocks5Connection(
            proxy_origin=pool._proxy_url.origin,
            remote_origin=origin,
            proxy_auth=pool._proxy_auth,
            ssl_context=pool._ssl_context,
            keepalive_expiry=pool._keepalive_expiry,
            http1=pool._http1,
            http2=pool._http2,
            network_backend=pool._network_backend,
        )

    pool.create_connection = create_connection  # type: ignore[method-assign]


def build_async_http_transport(
    *,
    proxy: str | None = None,
    http2: bool = False,
    verify: ssl.SSLContext | str | bool = True,
    trust_env: bool = True,
) -> httpx.AsyncHTTPTransport:
    """构造带 SOCKS5 握手超时保护的 ``httpx.AsyncHTTPTransport``。"""
    transport = httpx.AsyncHTTPTransport(
        proxy=proxy, http2=http2, verify=verify, trust_env=trust_env
    )
    if isinstance(transport._pool, httpcore.AsyncSOCKSProxy):
        _patch_async_socks_pool(transport._pool)
    return transport


def build_sync_http_transport(
    *,
    proxy: str | None = None,
    http2: bool = False,
    verify: ssl.SSLContext | str | bool = True,
    trust_env: bool = True,
) -> httpx.HTTPTransport:
    """构造带 SOCKS5 握手超时保护的 ``httpx.HTTPTransport``（同步客户端用）。"""
    transport = httpx.HTTPTransport(
        proxy=proxy, http2=http2, verify=verify, trust_env=trust_env
    )
    if isinstance(transport._pool, httpcore.SOCKSProxy):
        _patch_sync_socks_pool(transport._pool)
    return transport
