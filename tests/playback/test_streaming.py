from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from movieclaw_playback.streaming import (
    ClientDisconnected,
    DisconnectAwareFileResponse,
    await_unless_disconnected,
    register_device_stream,
    stop_device_streams,
    unregister_device_stream,
)


def _scope(
    *, method: str = "GET", headers: list[tuple[bytes, bytes]] | None = None
) -> dict[str, Any]:
    return {
        "type": "http",
        "method": method,
        "headers": headers or [],
        "extensions": {},
    }


def _receiver(disconnect_after: int | None = None):
    """模拟 ASGI 服务器的 receive：先给空请求体，之后挂起直到断连。

    ``disconnect_after=N`` 表示第 N 次 receive 调用时返回 http.disconnect。
    """
    calls = 0

    async def receive() -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if disconnect_after is not None and calls >= disconnect_after:
            return {"type": "http.disconnect"}
        if calls == 1:
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    return receive


async def _receive() -> dict[str, Any]:
    """连接保持、永不断开的 receive（请求体为空，GET/HEAD 不会再读它）。"""
    await asyncio.Event().wait()
    raise AssertionError("unreachable")


def _sender(messages: list[dict[str, Any]]):
    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    return send


@pytest.mark.asyncio
async def test_disconnect_aware_file_response_skips_open_when_client_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "movie.mkv"
    video.write_bytes(b"x" * 128)
    messages: list[dict[str, Any]] = []

    async def should_not_open(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("断开的客户端不应继续打开媒体文件")

    monkeypatch.setattr("movieclaw_playback.streaming.anyio.open_file", should_not_open)
    response = DisconnectAwareFileResponse(video)
    # 第一次 receive 就是 http.disconnect：监听任务先于打开文件前置位
    await response(_scope(), _receiver(disconnect_after=1), _sender(messages))

    # 头已带 Content-Length，不能再补空的结束帧，直接返回让服务器关连接
    assert [message["type"] for message in messages] == ["http.response.start"]


@pytest.mark.asyncio
async def test_disconnect_aware_file_response_disables_pathsend(
    tmp_path: Path,
) -> None:
    video = tmp_path / "movie.mkv"
    video.write_bytes(b"x" * 128)
    messages: list[dict[str, Any]] = []

    response = DisconnectAwareFileResponse(video)
    await response(
        {**_scope(), "extensions": {"http.response.pathsend": {}}},
        _receive,
        _sender(messages),
    )

    assert [message["type"] for message in messages] == [
        "http.response.start",
        "http.response.body",
    ]
    assert b"".join(message.get("body", b"") for message in messages) == video.read_bytes()
    assert all(message["type"] != "http.response.pathsend" for message in messages)


@pytest.mark.asyncio
async def test_stopped_playback_signal_skips_opening_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """播放器已上报 Stopped 时，即使 TCP 尚未断开也不能继续预读。"""
    video = tmp_path / "movie.mkv"
    video.write_bytes(b"x" * 128)
    messages: list[dict[str, Any]] = []
    stopped = asyncio.Event()
    stopped.set()

    async def should_not_open(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Stopped 后不应继续打开媒体文件")

    monkeypatch.setattr("movieclaw_playback.streaming.anyio.open_file", should_not_open)
    response = DisconnectAwareFileResponse(
        video,
        session_stopped=stopped,
    )
    await response(_scope(), _receive, _sender(messages))

    assert [message["type"] for message in messages] == ["http.response.start"]


def test_stop_device_streams_sets_all_active_streams() -> None:
    """一个设备的停止上报要收口它并发建立的全部 Range 请求。"""
    first = register_device_stream("device-a")
    second = register_device_stream("device-a")
    try:
        assert stop_device_streams("device-a") == 2
        assert first.is_set() and second.is_set()
    finally:
        unregister_device_stream("device-a", first)
        unregister_device_stream("device-a", second)


@pytest.mark.asyncio
async def test_stopped_playback_signal_stops_active_stream_before_next_chunk(
    tmp_path: Path,
) -> None:
    """Stopped 到达正在发送的流后，下一块读取前必须结束响应。"""
    video = tmp_path / "movie.mkv"
    content = b"x" * (DisconnectAwareFileResponse.chunk_size * 2)
    video.write_bytes(content)
    messages: list[dict[str, Any]] = []
    stopped = asyncio.Event()

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)
        if message.get("body") == content[: DisconnectAwareFileResponse.chunk_size]:
            stopped.set()

    response = DisconnectAwareFileResponse(
        video,
        session_stopped=stopped,
    )
    await response(_scope(), _receive, send)

    body = b"".join(message.get("body", b"") for message in messages)
    assert body == content[: DisconnectAwareFileResponse.chunk_size]
    # 停在半路：既不补结束帧也不继续读盘，未完成的响应由服务器关闭连接收场
    assert messages[-1]["more_body"] is True


@pytest.mark.asyncio
async def test_disconnect_aware_file_response_stops_before_next_chunk(tmp_path: Path) -> None:
    video = tmp_path / "movie.mkv"
    content = b"x" * (DisconnectAwareFileResponse.chunk_size * 2)
    video.write_bytes(content)
    messages: list[dict[str, Any]] = []
    disconnect = asyncio.Event()

    async def receive() -> dict[str, Any]:
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)
        if message.get("body") == content[: DisconnectAwareFileResponse.chunk_size]:
            # 第一块刚发出客户端就断开；监听任务在下一块读取前置位
            disconnect.set()
            await asyncio.sleep(0)

    response = DisconnectAwareFileResponse(video)
    await response(_scope(), receive, send)

    body = b"".join(message.get("body", b"") for message in messages)
    assert body == content[: DisconnectAwareFileResponse.chunk_size]
    assert messages[-1]["more_body"] is True


@pytest.mark.asyncio
async def test_on_disconnect_fires_once_when_the_client_leaves_mid_response(
    tmp_path: Path,
) -> None:
    """分片被掐在半路：on_disconnect 调一次，转码会话靠它知道取流断了。"""
    video = tmp_path / "seg00000.m4s"
    video.write_bytes(b"x" * (DisconnectAwareFileResponse.chunk_size * 2))
    disconnect = asyncio.Event()
    calls: list[str] = []

    async def receive() -> dict[str, Any]:
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message.get("body"):
            disconnect.set()
            await asyncio.sleep(0)

    response = DisconnectAwareFileResponse(video, on_disconnect=lambda: calls.append("gone"))
    await response(_scope(), receive, send)

    assert calls == ["gone"]


@pytest.mark.asyncio
async def test_on_disconnect_stays_quiet_when_the_response_completes(tmp_path: Path) -> None:
    """发完之后才来的 http.disconnect（服务器收尾时每个请求都有一条）不算中途断开。"""
    video = tmp_path / "seg00000.m4s"
    video.write_bytes(b"x" * 4096)
    finished = asyncio.Event()
    calls: list[str] = []

    async def receive() -> dict[str, Any]:
        await finished.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        # 与真服务器一致：发出最后一块的同时就能收到断开，但 send 本身不让出
        if message["type"] == "http.response.body" and not message.get("more_body"):
            finished.set()

    response = DisconnectAwareFileResponse(video, on_disconnect=lambda: calls.append("gone"))
    await response(_scope(), receive, send)

    assert calls == []


@pytest.mark.asyncio
async def test_disconnect_aware_file_response_keeps_range_response(tmp_path: Path) -> None:
    video = tmp_path / "movie.mkv"
    content = b"0123456789" * 20_000
    video.write_bytes(content)
    messages: list[dict[str, Any]] = []

    response = DisconnectAwareFileResponse(video)
    await response(
        _scope(headers=[(b"range", b"bytes=100-69999")]),
        _receive,
        _sender(messages),
    )

    start = messages[0]
    headers = {key.decode(): value.decode() for key, value in start["headers"]}
    body = b"".join(message.get("body", b"") for message in messages[1:])
    assert start["status"] == 206
    assert headers["content-range"] == f"bytes 100-69999/{len(content)}"
    assert headers["content-length"] == "69900"
    assert body == content[100:70000]


@pytest.mark.asyncio
async def test_disconnect_aware_file_response_keeps_head_response(tmp_path: Path) -> None:
    video = tmp_path / "movie.mkv"
    video.write_bytes(b"x" * 128)
    messages: list[dict[str, Any]] = []

    response = DisconnectAwareFileResponse(video)
    await response(_scope(method="HEAD"), _receive, _sender(messages))

    headers = {key.decode(): value.decode() for key, value in messages[0]["headers"]}
    assert headers["content-length"] == "128"
    assert messages[-1] == {"type": "http.response.body", "body": b"", "more_body": False}


@pytest.mark.asyncio
async def test_disconnect_aware_file_response_keeps_multiple_range_response(
    tmp_path: Path,
) -> None:
    video = tmp_path / "movie.mkv"
    content = b"0123456789" * 20
    video.write_bytes(content)
    messages: list[dict[str, Any]] = []

    response = DisconnectAwareFileResponse(video)
    await response(
        _scope(headers=[(b"range", b"bytes=0-9,100-109")]),
        _receive,
        _sender(messages),
    )

    headers = {key.decode(): value.decode() for key, value in messages[0]["headers"]}
    body = b"".join(message.get("body", b"") for message in messages[1:])
    assert messages[0]["status"] == 206
    assert headers["content-type"].startswith("multipart/byteranges; boundary=")
    assert headers["content-length"] == str(len(body))
    assert b"Content-Range: bytes 0-9/200" in body
    assert b"Content-Range: bytes 100-109/200" in body
    assert content[:10] in body and content[100:110] in body
    assert messages[-1]["more_body"] is False


@pytest.mark.asyncio
async def test_disconnect_aware_file_response_keeps_head_range_response(tmp_path: Path) -> None:
    video = tmp_path / "movie.mkv"
    video.write_bytes(b"x" * 128)
    messages: list[dict[str, Any]] = []

    response = DisconnectAwareFileResponse(video)
    await response(
        _scope(method="HEAD", headers=[(b"range", b"bytes=10-29")]),
        _receive,
        _sender(messages),
    )

    headers = {key.decode(): value.decode() for key, value in messages[0]["headers"]}
    assert messages[0]["status"] == 206
    assert headers["content-range"] == "bytes 10-29/128"
    assert headers["content-length"] == "20"
    assert messages[-1] == {"type": "http.response.body", "body": b"", "more_body": False}


@pytest.mark.asyncio
async def test_stopped_playback_ends_multiple_range_response(tmp_path: Path) -> None:
    video = tmp_path / "movie.mkv"
    video.write_bytes(b"x" * 128)
    messages: list[dict[str, Any]] = []
    stopped = asyncio.Event()
    stopped.set()

    response = DisconnectAwareFileResponse(
        video,
        session_stopped=stopped,
    )
    await response(
        _scope(headers=[(b"range", b"bytes=0-9,100-109")]),
        _receive,
        _sender(messages),
    )

    assert [message["type"] for message in messages] == ["http.response.start"]
    assert messages[0]["status"] == 206


@pytest.mark.asyncio
async def test_whole_file_response_declares_content_length(tmp_path: Path) -> None:
    """整文件响应必须带 Content-Length。

    回归守卫：曾经为了能提前收尾而剥掉长度头改用 chunked，Infuse/VidHub 等
    AVFoundation 播放器因此不停地开小 Range 再掐断，把 NAS 磁盘读爆
    （详见 DisconnectAwareFileResponse 的类注释）。
    """
    video = tmp_path / "movie.mkv"
    content = b"x" * 4096
    video.write_bytes(content)
    messages: list[dict[str, Any]] = []

    response = DisconnectAwareFileResponse(video)
    await response(_scope(), _receive, _sender(messages))

    headers = {key.decode(): value.decode() for key, value in messages[0]["headers"]}
    assert headers["content-length"] == str(len(content))
    assert b"".join(message.get("body", b"") for message in messages) == content
    assert messages[-1]["more_body"] is False


@pytest.mark.asyncio
async def test_byte_patches_apply_across_chunks_ranges_and_multipart(tmp_path: Path) -> None:
    """hev1 → hvc1 之类的字节补丁：整文件、单 Range、多 Range 三条路径都要
    改到，跨块边界只改落在块内的那段，长度头一律不变（issue #430）。"""
    video = tmp_path / "movie.mp4"
    content = bytearray(b"." * 5000)
    content[2046:2050] = b"hev1"  # 横跨 chunk_size=2048 的边界
    content[4000:4004] = b"hev1"
    video.write_bytes(content)
    patches = ((2046, b"hvc1"), (4000, b"hvc1"))
    expected = bytes(content).replace(b"hev1", b"hvc1")

    async def body_of(headers: list[tuple[bytes, bytes]]) -> tuple[dict[str, str], bytes]:
        messages: list[dict[str, Any]] = []
        response = DisconnectAwareFileResponse(video, byte_patches=patches)
        response.chunk_size = 2048
        await response(_scope(headers=headers), _receive, _sender(messages))
        start = messages[0]
        head = {key.decode(): value.decode() for key, value in start["headers"]}
        return head, b"".join(message.get("body", b"") for message in messages[1:])

    head, body = await body_of([])
    assert head["content-length"] == "5000" and body == expected

    head, body = await body_of([(b"range", b"bytes=2000-4001")])
    assert head["content-length"] == "2002" and body == expected[2000:4002]

    head, body = await body_of([(b"range", b"bytes=2048-2049, 4002-4003")])
    assert head["content-type"].startswith("multipart/byteranges")
    assert b"c1" in body and b"hev1" not in body and b"hvc1" not in body
    assert video.read_bytes() == bytes(content), "磁盘上的文件不能被改动"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "range_header", "status", "body"),
    [
        ("GET", None, 200, b"0123456789" * 20),
        ("GET", b"bytes=100-109", 206, b"0123456789"),
        ("GET", b"bytes=0-9,100-109", 206, None),
        ("HEAD", None, 200, b""),
        ("HEAD", b"bytes=10-29", 206, b""),
    ],
    ids=["whole", "single-range", "multi-range", "head", "head-range"],
)
async def test_response_never_runs_starlette_file_response_send_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    range_header: bytes | None,
    status: int,
    body: bytes | None,
) -> None:
    """回归守卫（2026-12-20 CI 全线失败）：父类 ``FileResponse`` 的发送流程属私有实现。

    Starlette 1.11.2 把开文件挪进父类 ``__call__``、并把文件对象按位置塞进
    ``_handle_*`` 原先的 ``send_header_only`` 参数位，覆盖它们的旧写法于是 GET 全发空
    body、HEAD 反去读盘。这里把父类整条发送路径全部换成炸弹，五种请求形态都得照常工作，
    以后 Starlette 怎么重写这些私有方法都不再影响视频流。
    """
    from starlette.responses import FileResponse

    def boom(name: str):
        def fail(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError(f"不应走父类 FileResponse.{name}")

        return fail

    for name in (
        "__call__",
        "_handle_simple",
        "_handle_single_range",
        "_handle_multiple_ranges",
        "_open_file",
    ):
        monkeypatch.setattr(FileResponse, name, boom(name), raising=False)

    content = b"0123456789" * 20
    video = tmp_path / "movie.mkv"
    video.write_bytes(content)
    messages: list[dict[str, Any]] = []
    headers = [(b"range", range_header)] if range_header else []

    response = DisconnectAwareFileResponse(video)
    await response(_scope(method=method, headers=headers), _receive, _sender(messages))

    start_headers = {key.decode(): value.decode() for key, value in messages[0]["headers"]}
    sent = b"".join(message.get("body", b"") for message in messages[1:])
    assert messages[0]["status"] == status
    assert messages[-1]["more_body"] is False
    if body is None:  # 多段：multipart 包着两段原始字节
        assert start_headers["content-length"] == str(len(sent))
        assert content[:10] in sent and content[100:110] in sent
    else:
        assert sent == body
    if method == "HEAD":
        expected_length = "20" if range_header else "200"
        assert start_headers["content-length"] == expected_length


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("range_header", "status"),
    [(b"bytes=500-600", 416), (b"items=0-1", 400)],
)
async def test_unsatisfiable_or_malformed_range_keeps_starlette_errors(
    tmp_path: Path, range_header: bytes, status: int
) -> None:
    video = tmp_path / "movie.mkv"
    video.write_bytes(b"x" * 128)
    messages: list[dict[str, Any]] = []

    response = DisconnectAwareFileResponse(video)
    await response(_scope(headers=[(b"range", range_header)]), _receive, _sender(messages))

    assert messages[0]["status"] == status
    if status == 416:
        headers = {key.decode(): value.decode() for key, value in messages[0]["headers"]}
        assert headers["content-range"] == "bytes */128"


@pytest.mark.asyncio
async def test_wait_is_cancelled_when_client_disconnects() -> None:
    """等转码分片期间客户端掐掉请求：等待被取消（挂号随之注销），抛 ClientDisconnected。"""
    gone = asyncio.Event()
    messages = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive() -> dict:
        if messages:
            return messages.pop(0)
        await gone.wait()
        return {"type": "http.disconnect"}

    cancelled = asyncio.Event()

    async def slow_segment() -> str:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return "seg"

    waiter = asyncio.ensure_future(await_unless_disconnected(receive, slow_segment()))
    await asyncio.sleep(0.05)
    gone.set()
    with pytest.raises(ClientDisconnected):
        await asyncio.wait_for(waiter, 2)
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_wait_returns_result_and_releases_receive() -> None:
    """正常等到结果：原样返回，后台 receive 已收掉——之后的响应对象还要自己 receive。"""
    pending: list[asyncio.Future] = []

    async def receive() -> dict:
        future = asyncio.get_running_loop().create_future()
        pending.append(future)
        return await future

    async def quick_segment() -> str:
        await asyncio.sleep(0.01)
        return "seg"

    assert await await_unless_disconnected(receive, quick_segment()) == "seg"
    assert pending and all(future.cancelled() for future in pending)
