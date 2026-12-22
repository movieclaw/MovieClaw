"""网盘中继的失败语义：503 + JSON + Retry-After，不裸 502、不带声明了却不发的长度。

2026-11-30 真机取证：拖进度条时中继打开 115 直链超时，服务端回裸 502；115 并发 403
被原样透传 Content-Length 却不发 body，uvicorn 抛 "Response content shorter than
Content-Length" 又变成 500 截断。这里把三种结局都钉住：

- 上游打不开（连不上 / 跳转超时）→ 503 + JSON 体 + ``Retry-After: 2``，且只重试一次；
- 上游 4xx → 状态照传，但 Content-Length / Content-Encoding 不透传（body 不转发）；
- 115 的 403 → 503（让播放器退避，别当永久拒绝）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import asynccontextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from movieclaw_playback import streaming
from movieclaw_playback.streaming import RemoteRelayResponse


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class _Origin:
    """只回一种状态码的小服务；``body`` 照给，用来验证长度对不上时不会 500。"""

    def __init__(self, status: int, body: bytes = b"", *, body_delay: float = 0) -> None:
        self.hits: list[str | None] = []
        origin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                origin.hits.append(self.headers.get("Range"))
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Set-Cookie", "relay_session=upstream; Path=/")
                self.end_headers()
                time.sleep(body_delay)
                with suppress(ConnectionError):
                    self.wfile.write(body)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.http.server_address[1]}"

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()


#: 本次要转发的上游地址（fixture 里的路由从这里读，不碰被测模块的命名空间）
_TARGET: dict[str, str] = {}


# 让服务端先在自己的循环里关池，再运行使用独立循环的测试。
@pytest.fixture
def server() -> Iterator[str]:
    """一个真 uvicorn：ASGI 消息层面的断言看不出 uvicorn 补的 Content-Length 检查。"""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            await streaming.aclose_relay_clients()

    app = FastAPI(lifespan=lifespan)

    @app.api_route("/relay", methods=["GET", "HEAD"])
    async def relay() -> RemoteRelayResponse:
        return RemoteRelayResponse(_TARGET["url"])

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    base = f"http://127.0.0.1:{sock.getsockname()[1]}"
    srv = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=srv.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not srv.started:
            assert thread.is_alive() and time.monotonic() < deadline
            time.sleep(0.01)
        yield base
    finally:
        srv.should_exit = True
        thread.join(timeout=5)
        sock.close()


def _fetch(base: str, upstream: str, *, range_header: str | None = None) -> httpx.Response:
    _TARGET["url"] = upstream
    headers = {"Range": range_header} if range_header else {}
    return httpx.get(f"{base}/relay", headers=headers, trust_env=False, timeout=30)


def test_unreachable_upstream_is_503_json_with_retry_after(server, caplog):
    started = time.monotonic()
    response = _fetch(server, f"http://127.0.0.1:{_free_port()}/video")
    elapsed = time.monotonic() - started
    assert response.status_code == 503
    assert response.headers["retry-after"] == "2"
    assert response.headers["content-type"].startswith("application/json")
    assert len(response.content) == int(response.headers["content-length"])
    payload = json.loads(response.content)
    assert payload["success"] is False and payload["code"] == "UPSTREAM_UNAVAILABLE"
    # 连不上是立刻失败的：重试一次不会把「连不上」拖成几十秒
    assert elapsed < 10
    assert "换一条新连接重试一次" in caplog.text


def test_4xx_passthrough_does_not_declare_a_length_it_never_sends(server):
    origin = _Origin(403, b"denied-by-upstream")
    try:
        response = _fetch(server, f"{origin.base}/video", range_header="bytes=0-1023")
        # 旧行为：透传 Content-Length: 19 却不发 body → uvicorn 报错再回 500 截断
        assert response.status_code == 403
        assert "content-length" not in response.headers
        assert response.content == b""
        assert len(origin.hits) == 1
        # 403 不是「上游一时打不开」，不该重试第二遍
    finally:
        origin.close()


def test_open_failure_retried_once_before_giving_up(server, monkeypatch):
    origin = _Origin(200, b"0123456789")
    calls: list[str] = []
    real = streaming.open_followed_stream

    async def flaky(client, url, headers, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            raise httpx.ConnectError("first connection refused")
        return await real(client, url, headers, **kwargs)

    monkeypatch.setattr(streaming, "open_followed_stream", flaky)
    try:
        response = _fetch(server, f"{origin.base}/video")
        assert response.status_code == 200 and response.content == b"0123456789"
        assert len(calls) == 2
    finally:
        origin.close()


def test_open_failure_gives_up_after_one_retry(server, monkeypatch):
    calls: list[str] = []

    async def always_down(client, url, headers, **kwargs):
        calls.append(url)
        raise httpx.ConnectTimeout("never connects")

    monkeypatch.setattr(streaming, "open_followed_stream", always_down)
    response = _fetch(server, "http://127.0.0.1:1/video")
    assert response.status_code == 503
    assert len(calls) == 2


def test_115_concurrent_403_becomes_503():
    for host in (
        "https://cdnfhnfile.115cdn.net/file/abc?sign=x",  # 2026-11-30 真机看到的最终地址
        "https://cdnfhnfilea.115.com/file/abc?sign=x",
    ):
        upstream = httpx.Response(
            403, headers={"content-length": "19"}, request=httpx.Request("GET", host)
        )
        assert streaming._mapped_status(upstream) == 503
    for host in ("example.com", "not115.com", "115.com.example.com"):
        other = httpx.Response(403, request=httpx.Request("GET", f"https://{host}/file/abc"))
        assert streaming._mapped_status(other) == 403
    # 只有 403 才算「一时」：404 是明确没有这条文件，原样给播放器
    missing = httpx.Response(
        404, request=httpx.Request("GET", "https://cdnfhnfile.115cdn.net/file/x")
    )
    assert streaming._mapped_status(missing) == 404


@pytest.mark.asyncio
async def test_relay_client_is_shared_per_loop_and_closed_on_shutdown():
    origin = _Origin(200)
    client = streaming.relay_client()
    try:
        assert client is streaming.relay_client()
        assert not client.is_closed
        response = await client.get(origin.base)
        assert response.headers["set-cookie"] == "relay_session=upstream; Path=/"
        assert len(client.cookies.jar) == 0
    finally:
        await streaming.aclose_relay_clients()
        await asyncio.to_thread(origin.close)
    assert client.is_closed


def test_relay_timeout_is_split_into_segments():
    from movieclaw_playback import credential_redirects

    timeout = credential_redirects.redirect_timeout()
    assert timeout.connect == 10.0
    assert timeout.read == 15.0

    assert credential_redirects._REDIRECT_TIMEOUT == 20.0


def test_asgi_level_503_shape():
    """不起 uvicorn 时也确认消息序列：start 带 503，body 的长度与声明一致。"""

    async def run() -> tuple[int, dict[str, str], bytes]:
        messages: list[dict] = []

        async def send(message: dict) -> None:
            messages.append(message)

        async def receive() -> dict:
            await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        try:
            await RemoteRelayResponse(f"http://127.0.0.1:{_free_port()}/v")(
                {"type": "http", "method": "GET"}, receive, send
            )
        finally:
            await streaming.aclose_relay_clients()
        start = messages[0]
        assert start["type"] == "http.response.start" and start["status"] == 503
        headers = {name.decode(): value.decode() for name, value in start["headers"]}
        body = b"".join(m.get("body") or b"" for m in messages[1:])
        return start["status"], headers, body

    status, headers, body = asyncio.run(run())
    assert status == 503
    assert headers["retry-after"] == "2"
    assert int(headers["content-length"]) == len(body) > 0


def test_head_115_403_returns_503_without_body_or_length(server, monkeypatch, caplog):
    async def forbidden(_request):
        return httpx.Response(403, content=b"denied")

    monkeypatch.setattr(
        streaming,
        "_make_relay_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(forbidden)),
    )
    caplog.set_level(logging.INFO, logger=streaming.logger.name)
    caplog.set_level(logging.INFO, logger="httpx")
    _TARGET["url"] = (
        "https://private-user:private-pass@cdn.115.com/video?sign=private-sign&k=abc&t=123"
    )
    response = httpx.head(f"{server}/relay", trust_env=False)
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "2"
    assert "content-length" not in response.headers
    assert response.content == b""
    assert "cdn.115.com" in caplog.text
    assert all(
        secret not in caplog.text
        for secret in ("private-user", "private-pass", "sign=", "k=abc", "t=123")
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnect_on_attempt", [0, 1, 2])
async def test_disconnected_relay_does_not_open_or_send_again(monkeypatch, disconnect_on_attempt):
    disconnected = asyncio.Event()
    if disconnect_on_attempt == 0:
        disconnected.set()
    messages = []
    calls = 0

    async def fail(_client, _url, _headers, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == disconnect_on_attempt:
            disconnected.set()
            await asyncio.sleep(0)
        raise httpx.ConnectError("upstream error")

    async def receive():
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        messages.append(message)

    monkeypatch.setattr(streaming, "open_followed_stream", fail)
    try:
        await RemoteRelayResponse("http://127.0.0.1/video")(
            {"type": "http", "method": "GET"}, receive, send
        )
        assert calls == disconnect_on_attempt
        assert messages == []
    finally:
        await streaming.aclose_relay_clients()


@pytest.mark.asyncio
async def test_redirect_probe_retries_on_new_pool_without_negative_cache(monkeypatch, caplog):
    link = streaming.StrmLink("http://127.0.0.1/video?sign=private-sign")
    target = "https://cdn.115.com/video?sign=new-sign"
    clients = []

    async def follow(client, _link, _agent):
        clients.append(client)
        if len(clients) <= 2:
            raise httpx.ReadError(link.url)
        return target

    monkeypatch.setattr(streaming, "_follow_to_reachable", follow)
    caplog.set_level(logging.INFO, logger=streaming.logger.name)
    try:
        assert await streaming.strm_redirect_target(link, None) is None
        assert clients[0] is streaming.relay_client()
        assert clients[1] is not clients[0] and clients[1].is_closed
        assert await streaming.strm_redirect_target(link, None) == target
        assert await streaming.strm_redirect_target(link, None) == target
        assert clients == [clients[0], clients[1], clients[0]]
        assert "ReadError" in caplog.text
        assert "sign=" not in caplog.text
    finally:
        streaming._redirect_cache.pop((link.url, None), None)
        await streaming.aclose_relay_clients()


def test_body_can_arrive_after_opening_read_timeout(server, monkeypatch):
    from movieclaw_playback import credential_redirects

    monkeypatch.setattr(credential_redirects, "REDIRECT_READ_TIMEOUT", 0.2)
    # 没有 Content-Range 的 206 无法续传，直接走 watch=False 的正文读取。
    origin = _Origin(206, b"slow body", body_delay=0.4)
    try:
        response = _fetch(server, f"{origin.base}/video")
        assert response.status_code == 206
        assert response.content == b"slow body"
        assert len(origin.hits) == 1
    finally:
        origin.close()
