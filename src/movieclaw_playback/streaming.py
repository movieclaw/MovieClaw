"""取流领域服务：本地文件 Range 直连与 strm 网盘直链解析。

- 本地文件：交给 Starlette FileResponse（原生 Range/206/If-Range/HEAD），
  Content-Type 按容器查表；
- strm 占位文件：读第一个非空、非 ``#`` 开头的行（``parse_strm``）。两种内容：
  - http/https/rtsp/rtp 地址（网盘直链、302 服务）：直出走 302；播放器多半连不上的
    内网 / 回环 / 容器服务名地址先由服务端替播放器跟跳转（``strm_redirect_target``），
    落不到播放器连得上的地址才按 Range 原样转发（``RemoteRelayResponse``）。换封装 /
    转码时由服务端的 ffmpeg 直接读直链（``strm_input_args``）；
  - 服务器本地路径（CloudDrive2 / rclone 挂载，Emby / Kodi 的写法；绝对路径、
    ``file://``、相对 strm 所在目录的路径）：解析成真实文件后与本地文件同样取字节。
    只认存在的视频文件——strm 能写任意路径就成了任意文件读取（Jellyfin 10.11.7 因此
    整个禁掉本地路径，GHSA-j2hf-x4q5-47j3），限定视频扩展名后数据库、密钥都读不到。
  见 docs/design/strm-playback.md。
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import stat
import time
import weakref
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from http.cookiejar import CookieJar
from pathlib import Path
from secrets import token_hex
from typing import TypeVar
from urllib.parse import parse_qsl, unquote, urlsplit

import anyio
import httpx
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import (
    FileResponse,
    MalformedRangeHeader,
    PlainTextResponse,
    RangeNotSatisfiable,
    Response,
)
from starlette.types import Message, Receive, Scope, Send

from movieclaw_playback.credential_redirects import (
    REDIRECT_CHAIN_TIMEOUT,
    final_status,
    open_followed_stream,
    open_media_stream,
    resolve_ffmpeg_input,
)
from movieclaw_playback.mp4_sample_entry import (
    BytePatch,
    apply_byte_patches,
    hev1_to_hvc1_patches,
)
from movieclaw_playback.remote_range import LocalRangeFile, RemoteRangeFile

logger = logging.getLogger("movieclaw_playback.streaming")

STRM_EXT = ".strm"

_ALLOWED_STRM_SCHEMES = {"http", "https", "rtsp", "rtp"}

#: strm 指向本地文件时只认这些扩展名（媒体库视频扩展名 + 光盘镜像）
_LOCAL_TARGET_EXTS = frozenset(
    {
        ".mkv", ".mp4", ".avi", ".ts", ".m2ts", ".wmv", ".mov", ".flv", ".rmvb",
        ".mpg", ".mpeg", ".m4v", ".webm", ".iso",
    }
)  # fmt: skip
#: strm 只读开头这么多字节：真 strm 是一两行文本，误起名成 .strm 的大文件不能整个读进内存
_STRM_MAX_BYTES = 64 * 1024
_URI_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*)://")
_WINDOWS_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")

#: ffmpeg / ffprobe 读网盘直链时只放行网络协议。直链来自库里的文本文件，远端若回一份
#: 播放列表或清单，ffmpeg 默认会照着打开里面写的地址——不放行 file，就读不到服务器本地文件。
#: ``httpproxy``：环境里设了 http_proxy 时 ffmpeg 经它连 http 地址，不放行就一律读不了。
STRM_PROTOCOL_WHITELIST = "http,https,httpproxy,tcp,tls,crypto,rtsp,rtp,udp"

#: 读直链的断线续读：网盘 CDN 中途断开是常态，不续读就会被 ffmpeg 当成读到了片尾。
#: ``rw_timeout``（微秒）让卡死的连接按超时断开后走续读，而不是让会话永远挂着。
_STRM_HTTP_OPTIONS = (
    "-reconnect",
    "1",
    "-reconnect_on_network_error",
    "1",
    "-reconnect_delay_max",
    "10",
    "-rw_timeout",
    "30000000",
)

# 一个播放器设备在停止播放后，可能仍保留若干 HTTP Range 连接。它们不一定马上
# 触发 TCP disconnect，不能只靠 Request.is_disconnected() 才停止读盘。
_active_stream_stops: dict[str, set[asyncio.Event]] = {}

_T = TypeVar("_T")

# 容器 → MIME（对齐 Jellyfin MimeTypes.cs 的常用子集；未知视频容器兜底 video/{ext}）
_CONTAINER_MIME = {
    "mkv": "video/x-matroska",
    "mp4": "video/mp4",
    "m4v": "video/x-m4v",
    "ts": "video/mp2t",
    "m2ts": "video/mp2t",
    "avi": "video/x-msvideo",
    "mov": "video/quicktime",
    "webm": "video/webm",
    "wmv": "video/x-ms-wmv",
    "flv": "video/x-flv",
    "mpg": "video/mpeg",
    "mpeg": "video/mpeg",
    "iso": "application/x-iso9660-image",
}


def register_device_stream(device_id: str) -> asyncio.Event:
    """登记设备的一条本地取流，并返回会话停止时置位的取消信号。"""
    stopped = asyncio.Event()
    _active_stream_stops.setdefault(device_id, set()).add(stopped)
    return stopped


def unregister_device_stream(device_id: str, stopped: asyncio.Event) -> None:
    """回收已结束取流的取消信号，避免设备长期播放后积累无用引用。"""
    streams = _active_stream_stops.get(device_id)
    if streams is None:
        return
    streams.discard(stopped)
    if not streams:
        _active_stream_stops.pop(device_id, None)


def stop_device_streams(device_id: str) -> int:
    """停止一个播放器设备仍在读取的全部本地流，返回受影响的连接数。"""
    streams = tuple(_active_stream_stops.get(device_id, ()))
    for stopped in streams:
        stopped.set()
    if streams:
        logger.info("播放器会话已停止，已取消 %d 条仍在读取的视频流", len(streams))
    return len(streams)


class ClientDisconnected(Exception):
    """等待期间客户端断开了连接（见 :func:`await_unless_disconnected`）。"""


async def _wait_disconnect(receive: Receive) -> None:
    """一直等到 ``http.disconnect``。GET 的请求体消费完后 receive 会挂起到连接断开。"""
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return
        # 防御：某些测试桩会重复返回空的 http.request，让出事件循环避免空转
        await asyncio.sleep(0)


async def await_unless_disconnected(receive: Receive, awaitable: Awaitable[_T]) -> _T:
    """等 ``awaitable`` 的同时盯着客户端：客户端先断开就取消它，抛 :class:`ClientDisconnected`。

    为什么要它（docs/design/transcode-latency.md §4.1）：转码会话的分片请求可能要等好几秒，
    客户端等不及会自己掐掉——AVPlayer 跳转时取消在途请求、一个分片等满约 4 秒就放弃重发。
    uvicorn 并不会因为连接断开就取消应用协程，于是没人要的旧请求一直挂在「在等的分片」表里，
    直到 30 秒超时；转码重启判定把它当成客户端还要的分片，回拖时它会挡住真正的目标、或者
    在宽限期满后把转码拽回过时的位置。这里起一个后台 receive 盯断开，断开即取消等待，
    等待方的 ``finally`` 随之注销挂号。

    返回前一定收掉后台 receive：之后的响应对象（``DisconnectAwareFileResponse``）还要自己
    receive，ASGI 的 receive 同一时刻只能有一个等待者。
    """
    task = asyncio.ensure_future(awaitable)
    watcher = asyncio.ensure_future(_wait_disconnect(receive))
    try:
        await asyncio.wait({task, watcher}, return_when=asyncio.FIRST_COMPLETED)
        if task.done():
            return task.result()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise ClientDisconnected
    finally:
        if not task.done():
            # 外层自己被取消（服务端关机等）：别把等待留在后台
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if not watcher.done():
            watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


class DisconnectAwareFileResponse(FileResponse):
    """客户端断开或播放器上报停止后立即停止读盘的 ``FileResponse``。

    Uvicorn 检测到 TCP 连接断开后会静默丢弃后续 ASGI ``send`` 消息；而
    Starlette 原生 ``FileResponse`` 不读取 ``receive``，仍会把整个 Range
    循环从磁盘读完。对数十 GB 的机械盘媒体文件，这会表现为客户端已经退出、
    服务端却持续高 CPU 和读盘（播放器每次 seek 留下的旧 Range 连接都会把
    文件读到底）。

    断连检测的实现要点（2026-08 NAS 现场事故的教训）：

    - **不要每块调用** ``Request.is_disconnected()``：Starlette 1.x 的实现是
      "预取消的 CancelScope + await receive()"，在 ``BaseHTTPMiddleware``
      包裹下永远在中间件内部的检查点处被取消、**恒返回 False**，而且每块两次
      取消舞的 CPU 开销比读盘发包本身还高。
    - 改为响应开始时起**一个**后台任务 ``await receive()``，收到
      ``http.disconnect`` 就置位 ``_disconnected``；发送循环里只做
      ``Event.is_set()`` 的同步检查，每块开销趋近于零。
    - 块大小提到 1 MiB（Starlette 默认 64 KiB）：每块都要经过 ASGI send、
      中间件转发和 uvicorn 写缓冲，块数少 16 倍就是 CPU 少 16 倍。

    该类沿用 Starlette 的 Range 头和分段规则，并且**一律发送
    ``Content-Length``**（2026-08-22 NAS 现场事故的教训）：

    - 早期版本为了能在"播放器上报停止、TCP 仍连着"时用一个空的结束帧收尾，
      非 HEAD 请求一律剥掉 ``Content-Length``、让服务器改用 chunked。真
      Jellyfin 不是这么干的，而 Infuse / VidHub / Apple TV 这类基于
      AVFoundation 的播放器拿不到响应长度就无法预估缓冲，表现为**不停地开一个
      小 Range、读一点、掐断、再开一个**：现场实测 40 秒内打进来 89 个 Range
      请求（约 2 次/秒），每个响应在客户端断开前已经从磁盘读了 23–60 MB，
      合计约 2.2 GB——比整个 1.67 GB 的剧集文件还多。磁盘被打满后，同一时刻的
      媒体库列表和封面请求全部超时，客户端表现为"连不上、库里空空的"。
    - 因此长度头必须留着。代价是提前停止时**无法再合法地收尾**（body 短于
      已声明的长度是协议错误），只能停止发送、由服务器关闭连接：

      * TCP 已断连：uvicorn 本就丢弃后续 send，直接返回即静默结束；
      * 播放器上报 Stopped 而 TCP 仍在：uvicorn 会记一条
        "ASGI callable returned without completing response." 并关闭连接——
        关掉这条已被放弃的连接正是我们要的结果，为了让部署者看懂，停止读盘时
        先用中文说明原因。

    断开时最多多读一个已在途的块。

    整个响应流程（stat、If-Range/Range 判定、三种发送路径）由本类自己的 ``__call__`` 驱动，
    **不调** ``FileResponse.__call__``、也不覆盖它的 ``_handle_*`` 私有方法（2026-12-20 CI
    全线失败的教训）：Starlette 1.11.2 把"打开文件"挪进父类 ``__call__``，并把打开的
    文件对象按位置塞进 ``_handle_*`` 原来 ``send_header_only`` 的参数位，旧的覆盖写法因此
    把每个 GET 都当成 HEAD 发空 body，而 HEAD 反倒去读盘发 body；父类先开文件也让"断连后
    不再打开文件"失效。父类只沿用 ``__init__``（响应头）、``set_stat_headers``、
    ``_parse_range_header``、``_should_use_range`` 和 ``generate_multipart``，这几个从
    0.44 到 1.11.2 签名都没变过。
    """

    chunk_size = 1024 * 1024

    def __init__(
        self,
        path: str | Path,
        *,
        session_stopped: asyncio.Event | None = None,
        on_close: Callable[[], None] | None = None,
        byte_sink: Callable[[int], None] | None = None,
        byte_patches: tuple[BytePatch, ...] = (),
        probe=None,
        on_disconnect: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(path, **kwargs)
        self._session_stopped = session_stopped
        self._on_close = on_close
        # 响应没发完就结束（客户端断开 / 播放器上报停止 / 读盘出错）时调一次；发完不调。
        # 转码会话的分片响应借它告诉会话「取流断了」，见 SessionManager.note_stream_disconnect。
        # 不能拿 ``_stopped_early`` 判：读盘出错、外层取消等路径也走不到 ``_should_stop_reading``
        self._on_disconnect = on_disconnect
        #: 最后一块（more_body=False）是否已交给服务器
        self._completed = False
        # 每发出一块调用一次的字节计量回调（活动页「观看」视角的速率来源）；
        # 必须是同步且近零开销的，不能拖慢发送循环
        self._byte_sink = byte_sink
        # 流经时原地替换的字节（目前只有 HEVC MP4 的 hev1 → hvc1 标签，见
        # mp4_sample_entry）。长度不变，Content-Length / Range 语义都不受影响；
        # 磁盘上的文件一个字节都不动
        self._byte_patches = byte_patches
        # 播放体验打点的取流计时（docs/design/playback-qoe.md §5.3）：读出第一块时调
        # ``first_chunk()``，结束时调 ``finish(字节数, disconnected=…)``；两者都只改内存，近零开销
        self._probe = probe
        #: 这条响应是否没发完就停了（客户端断开 / 播放器上报停止）。不能拿 ``_disconnected`` 判：
        #: 响应正常发完后服务器也会给一条 http.disconnect，每个请求都会被误记成「中途断开」
        self._stopped_early = False
        self._disconnected = asyncio.Event()
        self._bytes_read = 0
        self._stop_logged = False

    def _should_stop_reading(self) -> bool:
        """同步、零开销的停止判断；每块调用一次。"""
        if self._session_stopped is not None and self._session_stopped.is_set():
            reason = "播放器已上报停止"
            # TCP 还连着，这条响应会短于已声明的 Content-Length：服务器接下来
            # 会打印一条英文的 "returned without completing response" 并关闭
            # 连接，那是预期行为而不是故障，先在这里讲清楚
            detail = "，将关闭这条已被放弃的连接"
        elif self._disconnected.is_set():
            reason = "客户端已断开"
            detail = ""
        else:
            return False
        self._stopped_early = True
        if not self._stop_logged:
            self._stop_logged = True
            logger.info(
                "%s视频流，停止继续读取（本响应已读取 %d 字节）%s",
                reason,
                self._bytes_read,
                detail,
            )
        return True

    async def _watch_disconnect(self, receive: Receive) -> None:
        """后台等待客户端断开。

        请求体（GET/HEAD 为空）消费完后，ASGI 服务器的 ``receive`` 会一直挂起
        直到连接断开才返回 ``http.disconnect``；BaseHTTPMiddleware 的包装同样
        会把这条消息透传下来（Starlette 自己的 StreamingResponse 也靠这条路径
        监听断连）。
        """
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                self._disconnected.set()
                return
            # 防御：某些测试桩/服务器会重复返回空的 http.request，让出事件循环
            # 避免空转
            await asyncio.sleep(0)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """无论正常结束、客户端断开还是会话取消，都回收设备流登记与监听任务。"""

        async def tracked_send(message: Message) -> None:
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                self._completed = True

        watcher = asyncio.ensure_future(self._watch_disconnect(receive))
        try:
            await self._respond(scope, receive, tracked_send)
        finally:
            watcher.cancel()
            if self._probe is not None:
                self._probe.finish(self._bytes_read, disconnected=self._stopped_early)
            if not self._completed and self._on_disconnect is not None:
                self._on_disconnect()
            if self._on_close is not None:
                self._on_close()

    async def _respond(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Range 判定与分发，规则同 Starlette ``FileResponse``。

        从不发 ``http.response.pathsend``：pathsend 会把文件路径交给 ASGI 服务器，之后
        应用层既不能观察 Stopped，也无法中止服务器的持续读盘。视频流必须由本响应逐块
        读取和检查。
        """
        method = scope["method"].upper()
        send_header_only = method == "HEAD"
        if self.stat_result is None:
            try:
                stat_result = await anyio.to_thread.run_sync(os.stat, self.path)
            except FileNotFoundError:
                raise RuntimeError(f"File at path {self.path} does not exist.") from None
            if not stat.S_ISREG(stat_result.st_mode):
                raise RuntimeError(f"File at path {self.path} is not a file.")
            self.set_stat_headers(stat_result)
        else:
            stat_result = self.stat_result

        headers = Headers(scope=scope)
        http_range = headers.get("range")
        http_if_range = headers.get("if-range")
        ranges: list[tuple[int, int]] = []
        if (
            self.status_code == 200
            and http_range is not None
            and method in ("GET", "HEAD")
            and (http_if_range is None or self._should_use_range(http_if_range))
        ):
            try:
                ranges = self._parse_range_header(http_range, stat_result.st_size)
            except MalformedRangeHeader as exc:
                return await PlainTextResponse(exc.content, status_code=400)(scope, receive, send)
            except RangeNotSatisfiable as exc:
                response = PlainTextResponse(
                    status_code=416, headers={"Content-Range": f"bytes */{exc.max_size}"}
                )
                return await response(scope, receive, send)

        if len(ranges) == 0:
            await self._serve_whole(send, send_header_only)
        elif len(ranges) == 1:
            start, end = ranges[0]
            await self._serve_single_range(send, start, end, stat_result.st_size, send_header_only)
        else:
            await self._serve_multiple_ranges(send, ranges, stat_result.st_size, send_header_only)

        if self.background is not None:
            await self.background()

    async def _send_span(self, file, send: Send, start: int, end: int | None) -> None:
        """把文件 ``[start, end)`` 区间逐块发出，中途停止则直接返回。

        ``end`` 为 None 表示读到文件末尾（无 Range 的整文件响应）。
        提前停止时不补结束帧：Content-Length 已经发出去了，补一个短 body
        是协议错误，交给服务器关闭连接即可。
        """
        await file.seek(start)
        more_body = True
        while more_body:
            if self._should_stop_reading():
                return
            size = self.chunk_size if end is None else min(self.chunk_size, end - start)
            chunk = await file.read(size)
            if self._probe is not None:
                self._probe.first_chunk()
            self._bytes_read += len(chunk)
            if self._byte_sink is not None:
                self._byte_sink(len(chunk))
            if self._byte_patches:
                chunk = apply_byte_patches(chunk, start, self._byte_patches)
            start += len(chunk)
            more_body = len(chunk) == self.chunk_size and (end is None or start < end)
            await send({"type": "http.response.body", "body": chunk, "more_body": more_body})

    async def _serve_whole(self, send: Send, send_header_only: bool) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers,
            }
        )
        if send_header_only:
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return
        if self._should_stop_reading():
            return
        async with await anyio.open_file(self.path, mode="rb") as file:
            await self._send_span(file, send, 0, None)

    async def _serve_single_range(
        self, send: Send, start: int, end: int, file_size: int, send_header_only: bool
    ) -> None:
        headers = MutableHeaders(raw=list(self.raw_headers))
        headers["content-range"] = f"bytes {start}-{end - 1}/{file_size}"
        headers["content-length"] = str(end - start)
        await send(
            {
                "type": "http.response.start",
                "status": 206,
                "headers": headers.raw,
            }
        )
        if send_header_only:
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return
        if self._should_stop_reading():
            return
        async with await anyio.open_file(self.path, mode="rb") as file:
            await self._send_span(file, send, start, end)

    async def _serve_multiple_ranges(
        self,
        send: Send,
        ranges: list[tuple[int, int]],
        file_size: int,
        send_header_only: bool,
    ) -> None:
        boundary = token_hex(13)
        content_length, header_generator = self.generate_multipart(
            ranges, boundary, file_size, self.headers["content-type"]
        )
        headers = MutableHeaders(raw=list(self.raw_headers))
        headers["content-type"] = f"multipart/byteranges; boundary={boundary}"
        headers["content-length"] = str(content_length)
        await send(
            {
                "type": "http.response.start",
                "status": 206,
                "headers": headers.raw,
            }
        )
        if send_header_only:
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return
        if self._should_stop_reading():
            return
        async with await anyio.open_file(self.path, mode="rb") as file:
            for start, end in ranges:
                if self._should_stop_reading():
                    return
                await send(
                    {
                        "type": "http.response.body",
                        "body": header_generator(start, end),
                        "more_body": True,
                    }
                )
                await file.seek(start)
                while start < end:
                    if self._should_stop_reading():
                        return
                    chunk = await file.read(min(self.chunk_size, end - start))
                    if self._probe is not None:
                        self._probe.first_chunk()
                    self._bytes_read += len(chunk)
                    if self._byte_sink is not None:
                        self._byte_sink(len(chunk))
                    if self._byte_patches:
                        chunk = apply_byte_patches(chunk, start, self._byte_patches)
                    start += len(chunk)
                    await send({"type": "http.response.body", "body": chunk, "more_body": True})
                await send({"type": "http.response.body", "body": b"\r\n", "more_body": True})
            await send(
                {
                    "type": "http.response.body",
                    "body": f"--{boundary}--".encode("latin-1"),
                    "more_body": False,
                }
            )


#: 只有这些容器的 HEVC 才有 hev1/hvc1 之分（MKV 没有样本条目类型码）
_ISOBMFF_CONTAINERS = {"mp4", "m4v", "mov"}


async def direct_play_byte_patches(
    path: str | Path, container: str | None, video_codec: str | None
) -> tuple[BytePatch, ...]:
    """档 0 直出要带的字节补丁：HEVC MP4 的 ``hev1`` → ``hvc1``（issue #430）。

    WebKit 只认 hvc1，而 WEB-DL 的 MP4 大多打 hev1；改的只是 stsd 里 4 字节
    类型码，对其它播放器也都合法。非 HEVC / 非 ISO BMFF 直接返回空，不开文件。
    首次要读盒子头（moov 在文件尾时几次 seek），放线程池里做；之后按
    (路径, mtime, 大小) 命中缓存。
    """
    if (container or "").lower() not in _ISOBMFF_CONTAINERS:
        return ()
    if (video_codec or "").lower() != "hevc":
        return ()
    return await asyncio.to_thread(hev1_to_hvc1_patches, path)


class FileWindowResponse(DisconnectAwareFileResponse):
    """把文件里的几段首尾相接当成一个独立文件供出：长度、Range 都按拼接后的偏移算。

    光盘镜像里的剪辑没有自己的文件，远程 Worker 按段取源时由它从镜像上读这一段
    （iso_source.py）；剪辑在镜像里断成多截时（双层盘换层、交错存放）按顺序拼起来。
    读盘、断连、计量与父类完全相同，只是每截区间平移到它在镜像里的位置。
    """

    def __init__(self, path: str | Path, *, windows: Sequence[tuple[int, int]], **kwargs) -> None:
        real = os.stat(path)
        length = sum(end - start for start, end in windows)
        window = os.stat_result(
            (
                real.st_mode,
                real.st_ino,
                real.st_dev,
                real.st_nlink,
                real.st_uid,
                real.st_gid,
                length,
                int(real.st_atime),
                int(real.st_mtime),
                int(real.st_ctime),
            )
        )
        super().__init__(path, stat_result=window, **kwargs)
        self._windows = tuple(windows)
        self._length = length

    async def _send_span(self, file, send: Send, start: int, end: int | None) -> None:
        pieces = slice_windows(self._windows, start, self._length if end is None else end)
        if not pieces:
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return

        async def hold_open(message: Message) -> None:
            # 前几截读完不能收尾：父类每截末尾发 more_body=False，这里改成还有下文
            await send({**message, "more_body": True})

        for i, (a, b) in enumerate(pieces):
            await super()._send_span(file, send if i == len(pieces) - 1 else hold_open, a, b)
            if self._should_stop_reading():
                return


def slice_windows(
    windows: Sequence[tuple[int, int]], start: int, end: int
) -> list[tuple[int, int]]:
    """几截首尾相接的区间里的 ``[start, end)`` → 落在原文件上的各截 ``(起, 止)``。

    在原文件上恰好相邻的截合并成一截。
    """
    out: list[tuple[int, int]] = []
    offset = 0
    for a, b in windows:
        lo, hi = max(start, offset), min(end, offset + b - a)
        if lo < hi:
            piece = (a + lo - offset, a + hi - offset)
            if out and out[-1][1] == piece[0]:
                out[-1] = (out[-1][0], piece[1])
            else:
                out.append(piece)
        offset += b - a
        if offset >= end:
            break
    return out


def container_mime_type(container: str | None) -> str:
    """按容器名取 Content-Type；未知容器给 video/{ext} 兜底。"""
    if not container:
        return "application/octet-stream"
    ext = container.lower().lstrip(".")
    return _CONTAINER_MIME.get(ext, f"video/{ext}")


def is_strm(file_path: str) -> bool:
    return file_path.lower().endswith(STRM_EXT)


# ---- 只在网盘上的库文件（docs/design/cloud-storage.md §7.1）-----------------------
# 宿主把「这条台账路径的字节只在网盘上」登记进来，读字节的入口（media_input / open_strm_range）
# 据此把路径换成网盘直链。播放层不认识网盘账号与插件：判定与取链都由宿主给的两个函数完成。
_cloud_check: Callable[[str], bool] | None = None
_cloud_resolve: Callable[[str], StrmLink | None] | None = None
_cloud_stamp: Callable[[str], tuple[int, int] | None] | None = None


def bind_cloud(
    check: Callable[[str], bool] | None,
    resolve: Callable[[str], StrmLink | None] | None,
    stamp: Callable[[str], tuple[int, int] | None] | None = None,
) -> None:
    global _cloud_check, _cloud_resolve, _cloud_stamp
    _cloud_check, _cloud_resolve, _cloud_stamp = check, resolve, stamp


def file_stamp(file_path: str | Path) -> tuple[int, int] | None:
    """片源的（大小, 修改时间纳秒），缓存按它判断片子有没有变；取不到返回 None。

    只在网盘上的文件本地 stat 不到，用台账记的大小与修改时间——否则释放本地之后，
    已经抽好的字幕、转好的分片全部判成过期（cloud-storage.md §14.1）。
    """
    path = str(file_path)
    if _cloud_stamp is not None and is_cloud(path):
        return _cloud_stamp(path)
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def is_cloud(file_path: str) -> bool:
    """这条台账路径的字节只在网盘上（本地没有这个文件）。"""
    return _cloud_check is not None and _cloud_check(str(file_path))


def is_remote(file_path: str) -> bool:
    """读字节要走网络：strm 条目或只在网盘上的文件。整片通读这类活对它们要换成按索引稀疏读。"""
    return is_strm(str(file_path)) or is_cloud(file_path)


def cloud_link(file_path: str) -> StrmLink | None:
    """只在网盘上的文件的服务器直链；取不到返回 None。"""
    if _cloud_resolve is None or not is_cloud(file_path):
        return None
    return _cloud_resolve(str(file_path))


@dataclass(frozen=True)
class StrmLink:
    """strm 文件解析出的远程地址与取它要带的请求头。"""

    url: str
    headers: dict[str, str] = field(default_factory=dict)


#: Kodi / VLC 写法 ``#EXTVLCOPT:http-user-agent=…`` 的选项名 → 请求头名
_VLC_HEADER_OPTIONS = {
    "http-user-agent": "User-Agent",
    "http-referrer": "Referer",
    "http-referer": "Referer",
}
_HEADER_NAME = re.compile(r"^[A-Za-z0-9-]{1,64}$")


class StrmError(ValueError):
    """strm 内容用不了；``str(exc)`` 是给用户看的原因。"""


def parse_strm(file_path: str | Path) -> StrmLink | Path:
    """读 strm 文件解析出播放源：远端地址（``StrmLink``）或本地视频文件（``Path``）。

    取第一个非空且不以 ``#`` 开头的行；UTF-8（容忍 BOM），读不成 UTF-8 的按 GB18030
    （Windows 中文工具的默认编码）。每次播放现读文件——strm 内容可能是带时效签名的直链，
    不缓存。用不了抛 ``StrmError``（带原因）。

    远端地址只认 http/https/rtsp/rtp。请求头两种 Kodi 写法都认（115 一类网盘按
    User-Agent 校验直链）：地址前的 ``#EXTVLCOPT:http-user-agent=…`` /
    ``http-referrer=…`` 行，与地址后的 ``|User-Agent=…&Referer=…``（值按 URL 编码）。
    头名只收字母数字与连字符、值里不许有换行——它们会原样进 ffmpeg 的 ``-headers``，
    放进换行就能注入别的头。地址原样保留、不重新编码：生成工具写的中文、``%2F``、
    签名里的 ``=:`` 都要原样交给对端。

    不带 ``scheme://`` 的是本地路径（``_local_target``）。
    """
    path = Path(file_path)
    try:
        with path.open("rb") as f:
            data = f.read(_STRM_MAX_BYTES)
    except OSError as exc:
        raise StrmError(f"strm 文件读取失败（{exc.strerror or exc}）") from exc
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("gb18030", errors="replace")
    headers: dict[str, str] = {}
    for line in text.splitlines():
        candidate = line.strip()
        if candidate.upper().startswith("#EXTVLCOPT:"):
            option, _, value = candidate[len("#EXTVLCOPT:") :].partition("=")
            name = _VLC_HEADER_OPTIONS.get(option.strip().lower())
            if name is not None:
                add_header(headers, name, value.strip())
            continue
        if not candidate or candidate.startswith("#"):
            continue
        match = _URI_SCHEME.match(candidate)
        scheme = match.group(1).lower() if match else ""
        if scheme == "file":
            return _local_target(_file_uri_path(candidate), path)
        if not scheme:
            return _local_target(candidate, path)
        if scheme not in _ALLOWED_STRM_SCHEMES:
            raise StrmError(
                f"不支持 {scheme}:// 地址（只认 http/https/rtsp/rtp 直链，或服务器上的本地路径；"
                "共享目录请先挂载到服务器再写挂载路径）"
            )
        url, _, suffix = candidate.partition("|")
        try:  # 主机、端口写坏了在这里报，别让下游各处抛 500
            urlsplit(url).port  # noqa: B018
            httpx.URL(url)
        except (ValueError, httpx.InvalidURL) as exc:
            raise StrmError(f"strm 里的地址格式不对（{exc}）：{url}") from exc
        for name, value in parse_qsl(suffix, keep_blank_values=False):
            add_header(headers, name.strip(), value.strip())
        return StrmLink(url=url, headers=headers)
    raise StrmError("strm 文件里没有播放地址")


def _file_uri_path(uri: str) -> str:
    parts = urlsplit(uri)
    if parts.netloc not in ("", "localhost"):
        raise StrmError(f"file:// 地址指向了别的主机（{parts.netloc}），服务器读不到")
    return unquote(parts.path)


def _local_target(written: str, strm_path: Path) -> Path:
    """strm 里写的本地路径 → 真实的视频文件。

    相对路径按 strm 所在目录解析（Kodi 的写法）。解析到真实位置（展开软链）后必须是
    存在的普通文件、扩展名是视频——数据库、密钥、系统文件都过不了这一关。有的生成工具把
    路径按 URL 编码写进去，原样找不到时再按解码后的找一次。
    """
    if _WINDOWS_PATH.match(written):
        raise StrmError(
            f"strm 里是 Windows 路径（{written}），服务器上用不了，请写服务器上的挂载路径"
        )
    tried: list[str] = []
    for raw in dict.fromkeys((written, unquote(written))):
        candidate = Path(raw) if raw.startswith("/") else strm_path.parent / raw
        tried.append(str(candidate))
        try:
            target = candidate.resolve(strict=True)
        except (OSError, RuntimeError, ValueError):  # ValueError：路径里有 NUL
            continue
        if target.suffix.lower() not in _LOCAL_TARGET_EXTS or not target.is_file():
            raise StrmError(f"strm 指向的不是视频文件：{raw}")
        return target
    if Path(written).suffix.lower() not in _LOCAL_TARGET_EXTS:
        raise StrmError(f"strm 内容既不是 http/https/rtsp/rtp 地址，也不是视频文件路径：{written}")
    raise StrmError(
        f"找不到 strm 指向的本地文件（挂载没上线，或容器里的路径与 strm 里写的不一致）：{tried[0]}"
    )


def resolve_strm(file_path: str | Path) -> StrmLink | Path | None:
    """``parse_strm`` 的不抛异常版：用不了记一条带原因的日志，返回 None。"""
    try:
        return parse_strm(file_path)
    except StrmError as exc:
        logger.warning("strm 用不了：%s（%s）", exc, file_path)
        return None


def add_header(headers: dict[str, str], name: str, value: str) -> None:
    """收一个请求头：头名只收字母数字与连字符，值里不许有换行（值会原样进 ffmpeg）。"""
    if _HEADER_NAME.match(name) and value and not any(c in value for c in "\r\n"):
        headers[name] = value


def local_strm_container(container: str | None, target: Path) -> str:
    """strm 指向本地文件时的容器：探过规格用台账的，没探过（台账记的是 ``strm``）按真实文件的
    扩展名。"""
    if container and container != "strm":
        return container
    return target.suffix.lower().lstrip(".")


def strm_location(file_path: str | Path) -> str | None:
    """strm 指向哪里：远端地址（不含请求头），或本地文件的真实路径；用不了返回 None。"""
    source = resolve_strm(file_path)
    if source is None:
        return None
    return str(source) if isinstance(source, Path) else source.url


def strm_input_args(url: str, headers: dict[str, str] | None = None) -> list[str]:
    """ffmpeg / ffprobe 读网盘直链 ``url`` 时要放在 ``-i`` 前的输入选项（含 strm 里的请求头）。"""
    args = ["-protocol_whitelist", STRM_PROTOCOL_WHITELIST]
    if urlsplit(url).scheme.lower() in {"http", "https"}:
        args += _STRM_HTTP_OPTIONS
        extra = dict(headers or {})
        if user_agent := extra.pop("User-Agent", None):
            args += ["-user_agent", user_agent]
        if extra:
            args += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in extra.items())]
    return args


def media_input(file_path: str) -> tuple[str, list[str]] | None:
    """ffmpeg / ffprobe 读这个台账文件时的（输入地址, ``-i`` 前的输入选项）。

    本地文件就是路径本身、没有额外选项；strm 每次起 ffmpeg 都**现读**（直链多带时效
    签名）：远端是直链加网络协议选项，本地路径是它指向的真实文件。strm 用不了返回 None。
    """
    if is_cloud(file_path):
        link = cloud_link(file_path)
        return None if link is None else strm_source_input(link)
    if not is_strm(file_path):
        return file_path, []
    source = resolve_strm(file_path)
    return None if source is None else strm_source_input(source)


def strm_source_input(source: StrmLink | Path) -> tuple[str, list[str]]:
    """``parse_strm`` 的结果 → ffmpeg / ffprobe 的（输入地址, ``-i`` 前的输入选项）。

    带凭据时使用宿主转发地址，每次实际取流都由宿主逐跳处理凭据；这里不访问网络。
    """
    if isinstance(source, Path):
        return str(source), []
    url, headers = resolve_ffmpeg_input(source.url, source.headers)
    return url, strm_input_args(url, headers)


def strm_link_status(link: StrmLink) -> int | None:
    """（阻塞）直链现在的 HTTP 状态码（只取响应头）；不是 http、连不上返回 None。

    读不出规格时用来分辨「直链过期 / 没权限」与「网盘连不上、格式不支持」。
    """
    if urlsplit(link.url).scheme.lower() not in {"http", "https"}:
        return None
    return final_status(link.url, {**link.headers, "Range": "bytes=0-0"})


def open_strm_range(file_path: str | Path) -> RemoteRangeFile | LocalRangeFile | None:
    """按区间读 strm 指向的文件（读索引、抽稀疏关键帧 / 字幕块用）；读不了返回 None。

    远端只认 http/https（要 Range）；本地路径打开真实文件。两者接口相同，调用方不用分。
    只在网盘上的库文件读网盘直链。
    """
    source = cloud_link(str(file_path)) if is_cloud(str(file_path)) else resolve_strm(file_path)
    if isinstance(source, Path):
        return LocalRangeFile(source)
    if source is None or urlsplit(source.url).scheme.lower() not in {"http", "https"}:
        return None
    return RemoteRangeFile(source.url, headers=source.headers)


#: 播放器多半连不上的主机名后缀（局域网 mDNS、路由器本地域名）
_LOCAL_SUFFIXES = (".local", ".lan", ".internal", ".localdomain", ".home.arpa")
#: 运营商级 NAT / Tailscale 一类的地址段：ipaddress 不算它 private，外面同样连不上
_SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")


def strm_needs_relay(url: str, headers: dict[str, str] | None = None) -> bool:
    """这条网盘直链要不要由服务端转发，而不是 302 给播放器。

    strm 里写了请求头（``parse_strm``）、地址里带账号密码（``user:pass@host``，SmartStrm
    的 WebDAV 写法）的一律转发：302 出去的播放器不会带这些头，浏览器也拒绝带凭据的媒体地址。

    回环、私网、链路本地地址与单标签 / 局域网主机名（容器服务名 ``alist``、``nas.local``）
    只在服务器所在的网络里连得上：MoviePilot 一类工具常把 strm 写成
    ``http://127.0.0.1:5244/d/...`` 或 ``http://alist:5244/d/...``，302 给外网的浏览器、
    电视就是连不上。判断只看地址本身，不看请求方——容器桥接网络里看到的客户端地址
    常常都是网关，靠它分内外网不可靠；局域网里的播放器多走一跳服务器，代价只是局域网带宽。
    """
    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        return False
    if headers or "@" in parts.netloc:
        return True
    host = parts.hostname.lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host == "localhost" or "." not in host or host.endswith(_LOCAL_SUFFIXES)
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or (ip.version == 4 and ip in _SHARED_ADDRESS_SPACE)
    )


#: 替播放器跟跳转最多几跳（alist 的 /d → /p、302 服务 → 网盘 CDN，常见的都在三跳以内）
_MAX_REDIRECT_HOPS = 5
#: 跟跳转的结论记多久（秒）：播放器拖进度一次就是几条 Range 请求，不该每条都再问一遍内网服务；
#: 网盘直链的时效以小时计，一分钟内复用不会过期
_REDIRECT_TTL_S = 60.0
_REDIRECT_CACHE_MAX = 256
_REDIRECT_PROBE_TIMEOUT = 10.0
_PROBE_RETRY_ERRORS = (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError)
_redirect_cache: dict[tuple[str, str | None], tuple[float, str | None]] = {}


def relay_open_deadline() -> float:
    return asyncio.get_running_loop().time() + REDIRECT_CHAIN_TIMEOUT


async def strm_redirect_target(
    link: StrmLink, user_agent: str | None, *, deadline: float | None = None
) -> str | None:
    """直出 strm 时把播放器 302 到哪；None 表示要由服务端转发（``RemoteRelayResponse``）。

    播放器连得上的地址原样 302。内网地址（``strm_needs_relay``）多半是网盘 302 服务
    （MoviePilot 的 P115StrmHelper、alist ``/d/``……）：服务端带着播放器自己的 User-Agent
    替它跟跳转（115 一类直链与 User-Agent 绑定），跳到播放器连得上的地址就把播放器 302
    过去，整片不经服务器——go-emby2openlist、MediaWarp 一类 302 反代同一思路。一路都是
    内网、或者内网服务自己出字节（alist 本地代理、CD2 ``/static``）才转发。strm 写了请求头
    的一律转发：302 出去的播放器不会带这些头。只取响应头：带 ``Range: bytes=0-0``，
    自己出字节的服务也只回一个字节。稳定结论按（地址, UA）记一分钟。若调用方会回落到
    中继，将同一个 deadline 传给响应，探测至多占用其中 10 秒。
    """
    if not strm_needs_relay(link.url, link.headers):
        return link.url
    if link.headers or urlsplit(link.url).scheme.lower() not in {"http", "https"}:
        return None
    key = (link.url, user_agent)
    cached = _redirect_cache.get(key)
    if cached is not None and cached[0] > time.monotonic():
        return cached[1]
    probe_deadline = asyncio.get_running_loop().time() + _REDIRECT_PROBE_TIMEOUT
    if deadline is not None:
        probe_deadline = min(probe_deadline, deadline)
    try:
        async with asyncio.timeout_at(probe_deadline):
            try:
                target = await _follow_to_reachable(relay_client(), link, user_agent)
            except _PROBE_RETRY_ERRORS:
                async with _make_relay_client() as client:
                    target = await _follow_to_reachable(client, link, user_agent)
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        logger.info(
            "替播放器跟跳转失败，改由服务端转发：%s（%s）",
            urlsplit(link.url).hostname,
            type(exc).__name__,
        )
        return None
    if len(_redirect_cache) >= _REDIRECT_CACHE_MAX:
        _redirect_cache.clear()
    _redirect_cache[key] = (time.monotonic() + _REDIRECT_TTL_S, target)
    return target


async def _follow_to_reachable(
    client: httpx.AsyncClient, link: StrmLink, user_agent: str | None
) -> str | None:
    headers = {"Range": "bytes=0-0"}
    if user_agent:
        headers["User-Agent"] = user_agent
    url = httpx.URL(link.url)
    for _ in range(_MAX_REDIRECT_HOPS):
        response = await open_media_stream(client, url, headers)
        try:
            location = response.headers.get("location") if response.is_redirect else None
            # 瞬时拒绝或故障不缓存，下一次 Range 请求仍可探测。
            if response.status_code in {401, 403, 408, 429} or response.status_code >= 500:
                response.raise_for_status()
        finally:
            await response.aclose()
        if not location:
            return None
        url = url.join(location)
        if url.scheme not in ("http", "https"):
            return None
        if not strm_needs_relay(str(url)):
            return str(url)
    return None


#: 转发时透传给播放器的上游响应头
_RELAY_HEADERS = (
    "content-type",
    "content-length",
    "content-range",
    "accept-ranges",
    "last-modified",
    "etag",
    "content-encoding",
)


def _content_range_start(content_range: str | None) -> int | None:
    """``Content-Range: bytes 100-999/1000`` → 100；没有或形态不对返回 None。"""
    if not content_range:
        return None
    match = re.match(r"bytes\s+(\d+)-", content_range, re.IGNORECASE)
    return int(match.group(1)) if match else None


#: 状态 >= 400 时不透传的响应头：上游 body 不转发，声明了的长度就不能带（否则 uvicorn
#: 报 "Response content shorter than Content-Length" 再回 500 截断）
_ERROR_NO_RELAY = frozenset({"content-length", "content-encoding"})

#: 上游打不开时给播放器的错误体，与接口错误体同形（success / code / message）
_RETRY_AFTER = "2"
_UPSTREAM_UNAVAILABLE_BODY = json.dumps(
    {
        "success": False,
        "code": "UPSTREAM_UNAVAILABLE",
        "message": "网盘直链暂时打不开（连接或跳转超时），请稍后重试",
    },
    ensure_ascii=False,
).encode()


def _unavailable_headers(body: bytes, *, head: bool, status: int) -> list[tuple[bytes, bytes]]:
    """HEAD 不回 body，也就不声明长度。Retry-After 只用于播放中继的 503。"""
    headers = [(b"content-type", b"application/json; charset=utf-8")]
    if status == 503:
        headers.append((b"retry-after", _RETRY_AFTER.encode()))
    if not head:
        headers.append((b"content-length", str(len(body)).encode()))
    return headers


#: 中继共用的上游客户端：连接、TLS 会话与 DNS 都复用，不为每条 Range 请求重建（115 直链
#: 建连 + 握手要几百毫秒到几秒，拖一次进度条就是几条 Range 请求）。按事件循环分开缓存：
#: 客户端绑在创建它的循环上，而测试里每个 ``asyncio.run`` 都是一个新循环。
_RELAY_MAX_CONNECTIONS = 64
_RELAY_MAX_KEEPALIVE = 16
_relay_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
    weakref.WeakKeyDictionary()
)


class _NoStoreCookieJar(CookieJar):
    """只发不收：上游的 Set-Cookie 不落进共享客户端，免得一个播放器的会话 cookie 跟着
    另一个播放器的请求发到同一个 CDN 域名上。strm 请求头里显式写的 Cookie 照常发。"""

    def extract_cookies(self, response, request) -> None:  # noqa: ANN001 — http.cookiejar 的接口
        return


def _make_relay_client() -> httpx.AsyncClient:
    """建一个跟中继用的客户端：不跟跳转（跨源要去掉厂商令牌头）、不走代理（中继的都是内网地址）。"""
    return httpx.AsyncClient(
        follow_redirects=False,
        trust_env=False,
        timeout=httpx.Timeout(30.0, read=60.0),
        cookies=_NoStoreCookieJar(),
        limits=httpx.Limits(
            max_connections=_RELAY_MAX_CONNECTIONS,
            max_keepalive_connections=_RELAY_MAX_KEEPALIVE,
            keepalive_expiry=30.0,
        ),
    )


def relay_client() -> httpx.AsyncClient:
    """当前事件循环共用的上游客户端（首次用到时建）。"""
    loop = asyncio.get_running_loop()
    client = _relay_clients.get(loop)
    if client is None or client.is_closed:
        client = _make_relay_client()
        _relay_clients[loop] = client
    return client


async def aclose_relay_clients() -> None:
    """应用关闭时关掉共享客户端（不关就是一堆没释放的连接和 socket 警告）。"""
    for loop, client in list(_relay_clients.items()):
        del _relay_clients[loop]
        # 循环已经关了的话连接随循环一起没了，没什么可收
        with suppress(RuntimeError):
            await client.aclose()


#: 115 直链所在的域名后缀：主站与 CDN（2026-11-30 真机看到的最终地址是
#: ``cdnfhnfile.115cdn.net``，不是 115.com）
_115_HOST_SUFFIXES = ("115.com", "115cdn.net", "115cdn.com")


def _mapped_status(upstream: httpx.Response) -> int:
    """把上游状态码调成播放器该看到的那个。

    115 对同一条签名直链同一时刻只容约一条连接，并发 Range 会回 403（2026-11-30 真机：
    12 条并发 9 条 403、3 条 206）。转成 503 表达暂时不可用：SourceProbe 把
    401/403 视为源可达，503 则走探测失败路径。
    """
    host = (upstream.url.host or "").lower().rstrip(".")
    if upstream.status_code == 403 and any(
        host == suffix or host.endswith("." + suffix) for suffix in _115_HOST_SUFFIXES
    ):
        return 503
    return upstream.status_code


class RemoteRelayResponse(Response):
    """把网盘直链按播放器的 Range 原样转发（不起 ffmpeg）——Jellyfin 的
    ``GetStaticRemoteStreamResult`` 同一思路。

    断连、播放器上报停止、字节计量与 ``DisconnectAwareFileResponse`` 同一套：响应开始时起一个
    后台任务等 ``http.disconnect``，每块只做一次同步检查；上游的 Content-Length 原样透传，提前
    停止时不补结束帧、交给服务器关连接。上游一律用 GET（预签名直链常常只签了 GET），播放器
    发的 HEAD 只回响应头。上游不走代理：要转发的都是内网地址。

    2026-11-17 真机取证：续播/暂停恢复这类「从中间拉」的 Range 请求，网盘 CDN 常给成
    停顿/低速（15~120KB/s）的坏连接，而换一条新连接（重新跟跳转、换节点）常就恢复
    200KB/s+——histreamer 等不起，画面冻结。所以逐块转发时做窗口测速：窗口内字节不够
    就关掉这条上游、带 ``Range: bytes=<已收字节之后>-`` 重连续传（重连响应的
    Content-Range 起点必须对上断点，对不上宁可截断也不错位喂）；重连额度用尽后最后
    一条只转发、不再掐。只把等上游的时间计入窗口（发给播放器的阻塞不算），客户端
    缓冲反压不会误判成上游过慢。
    """

    chunk_size = 1024 * 1024

    #: 打开后的首窗：给足重定向+首块时间；窗口内至少要到这么多字节，否则换连接
    _FIRST_WINDOW_S = 8.0
    _FIRST_WINDOW_MIN_BYTES = 1024 * 1024
    #: 后续窗口：5 秒内至少 640KB（约 128KB/s 底线；块是 1MB 时实际门槛是一条
    #: 整块 5 秒内到不到，即 200KB/s）
    _WINDOW_S = 5.0
    _WINDOW_MIN_BYTES = 640 * 1024
    #: 过慢/停顿最多重连次数（一条播放器请求最多开 3 条上游连接）
    _MAX_RECONNECTS = 2

    def __init__(
        self,
        url: str,
        *,
        range_header: str | None = None,
        upstream_headers: dict[str, str] | None = None,
        session_stopped: asyncio.Event | None = None,
        on_close: Callable[[], None] | None = None,
        byte_sink: Callable[[int], None] | None = None,
        probe=None,  # noqa: ANN001 — qoe.serve_probe 的返回值
        open_deadline: float | None = None,
        unavailable_status: int = 503,
    ) -> None:
        super().__init__()
        self._url = url
        self._range = range_header
        self._upstream_headers = dict(upstream_headers or {})
        self._session_stopped = session_stopped
        self._on_close = on_close
        self._byte_sink = byte_sink
        self._probe = probe
        self._open_deadline = open_deadline
        self._unavailable_status = unavailable_status
        self._disconnected = asyncio.Event()
        self._bytes = 0
        self._reconnects = 0
        self._stopped_early = False

    def _should_stop(self) -> bool:
        stopped = (
            self._session_stopped is not None and self._session_stopped.is_set()
        ) or self._disconnected.is_set()
        if stopped and not self._stopped_early:
            self._stopped_early = True
            logger.info("播放器已断开或上报停止，停止转发网盘直链（已转发 %d 字节）", self._bytes)
        return stopped

    async def _watch_disconnect(self, receive: Receive) -> None:
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                self._disconnected.set()
                return
            await asyncio.sleep(0)

    def _resume_ok(self, upstream: httpx.Response, absolute_start: int | None) -> bool:
        """重连响应必须从断点字节接着给：Content-Range 起点对上才继续喂，对不上
        宁可截断也不能错位——错位喂出去就是花屏坏帧，比停了更糟。"""
        if upstream.status_code >= 400:
            logger.warning("网盘中继重连被上游拒绝（HTTP %d），停止转发", upstream.status_code)
            return False
        expected = None if absolute_start is None else absolute_start + self._bytes
        start = _content_range_start(upstream.headers.get("content-range"))
        if start is not None:
            if expected is not None and start != expected:
                logger.warning(
                    "网盘中继重连位置不符：Content-Range 从 %d 开始，期望 %d，停止转发",
                    start,
                    expected,
                )
                return False
            return True
        if upstream.status_code == 200 and expected == 0:
            return True
        logger.warning(
            "网盘中继重连响应没有 Content-Range（HTTP %d，已转 %d 字节），停止转发",
            upstream.status_code,
            self._bytes,
        )
        return False

    async def _relay_body(self, send: Send, upstream: httpx.Response, *, watch: bool) -> str:
        """逐块转发上游响应体，返回 ``"complete"`` / ``"stopped"`` / ``"slow"``。

        ``watch=True`` 时做窗口测速：只累计等上游的时间（发给播放器的阻塞不计入），
        首窗 ``_FIRST_WINDOW_S`` 内至少 ``_FIRST_WINDOW_MIN_BYTES``、后续窗口
        ``_WINDOW_S`` 内至少 ``_WINDOW_MIN_BYTES``，不够返回 ``"slow"`` 交调用方换
        连接续传；``watch=False``（重连额度用尽 / 定位不到续传起点）只转发不掐。
        """
        loop = asyncio.get_running_loop()
        window_min = self._FIRST_WINDOW_MIN_BYTES
        window_budget = self._FIRST_WINDOW_S
        window_bytes = 0
        upstream_wait = 0.0
        chunks = upstream.aiter_raw(self.chunk_size)
        while True:
            if self._should_stop():
                return "stopped"
            began = loop.time()
            try:
                chunk = await asyncio.wait_for(
                    anext(chunks),
                    timeout=max(window_budget - upstream_wait, 0.05) if watch else None,
                )
            except StopAsyncIteration:
                return "complete"
            except TimeoutError:
                return "slow"
            except httpx.HTTPError:
                if watch:
                    return "slow"
                raise
            upstream_wait += loop.time() - began
            if self._probe is not None:
                self._probe.first_chunk()
            self._bytes += len(chunk)
            window_bytes += len(chunk)
            if self._byte_sink is not None:
                self._byte_sink(len(chunk))
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
            if not watch:
                continue
            if window_bytes >= window_min:
                window_min = self._WINDOW_MIN_BYTES
                window_budget = self._WINDOW_S
                window_bytes = 0
                upstream_wait = 0.0
            elif upstream_wait >= window_budget:
                return "slow"

    async def _send_unavailable(self, scope: Scope, send: Send) -> None:
        """播放返回 503；原文件离线下载返回 502，保留 503 给转码队列。

        Retry-After 提供 HTTP 重试提示；Web、Apple、Android 的 SourceProbe
        根据状态码判断媒体流可达性，不读取这个响应头。
        """
        head = scope.get("method") == "HEAD"
        body = _UPSTREAM_UNAVAILABLE_BODY
        await send(
            {
                "type": "http.response.start",
                "status": self._unavailable_status,
                "headers": _unavailable_headers(body, head=head, status=self._unavailable_status),
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b"" if head else body,
                "more_body": False,
            }
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        watcher = asyncio.ensure_future(self._watch_disconnect(receive))
        started = False
        absolute_start: int | None = None
        loop = asyncio.get_running_loop()
        began = loop.time()
        open_deadline = (
            self._open_deadline if self._open_deadline is not None else relay_open_deadline()
        )
        try:
            # 先让监听器处理 ASGI 已经排队的断开消息。
            await asyncio.sleep(0)
            base_headers = dict(self._upstream_headers)
            if self._range:
                base_headers["Range"] = self._range
            for attempt in range(self._MAX_RECONNECTS + 1):
                if self._should_stop():
                    return
                headers = dict(base_headers)
                if attempt and absolute_start is not None and self._bytes:
                    headers["Range"] = f"bytes={absolute_start + self._bytes}-"
                # 共用连接池（DNS / TLS 复用）；下面偶尔换一条独占客户端，用 private 标明
                client = relay_client()
                private = False
                try:
                    try:
                        timeout = REDIRECT_CHAIN_TIMEOUT if started else open_deadline - loop.time()
                        if timeout <= 0:
                            raise httpx.ReadTimeout("relay opening deadline exceeded")
                        upstream = await open_followed_stream(
                            client, self._url, headers, timeout=timeout
                        )
                    except httpx.HTTPError as exc:
                        if started:
                            if attempt < self._MAX_RECONNECTS and absolute_start is not None:
                                logger.warning(
                                    "网盘中继重连打开失败，再换一条连接：%s", type(exc).__name__
                                )
                                continue
                            raise
                        # 还没往播放器发过一个字节：换一条新连接（重新 DNS、换节点）再要一次，
                        # 两次都打不开才放弃。共享池里的旧连接可能正是刚超时的那一条。
                        if self._should_stop():
                            return
                        timeout = open_deadline - loop.time()
                        if timeout <= 0:
                            raise
                        logger.warning(
                            "网盘中继打开上游失败，换一条新连接重试一次：%s", type(exc).__name__
                        )
                        client, private = _make_relay_client(), True
                        upstream = await open_followed_stream(
                            client, self._url, headers, timeout=timeout
                        )
                    try:
                        if attempt == 0:
                            status = _mapped_status(upstream)
                            if self._should_stop():
                                return
                            if status != upstream.status_code or (
                                status == 503 and self._unavailable_status != 503
                            ):
                                logger.info(
                                    "上游 %d 暂时不可用，回 %d：%s",
                                    upstream.status_code,
                                    self._unavailable_status,
                                    upstream.url.host,
                                )
                                await self._send_unavailable(scope, send)
                                return
                            # 状态 >= 400 时上游 body 不转发：Content-Length 一律不透传，否则
                            # 声明了长度却不发 body，uvicorn 报 "Response content shorter than
                            # Content-Length" 再回 500 截断（115 并发 403 就是这么坏的）
                            upstream_error = upstream.status_code >= 400
                            relayed = [
                                (name.encode(), value.encode())
                                for name in _RELAY_HEADERS
                                if not (upstream_error and name in _ERROR_NO_RELAY)
                                and (value := upstream.headers.get(name)) is not None
                            ]
                            await send(
                                {
                                    "type": "http.response.start",
                                    "status": status,
                                    "headers": relayed,
                                }
                            )
                            started = True
                            if scope.get("method") == "HEAD" or upstream.status_code >= 400:
                                await send(
                                    {
                                        "type": "http.response.body",
                                        "body": b"",
                                        "more_body": False,
                                    }
                                )
                                return
                            absolute_start = _content_range_start(
                                upstream.headers.get("content-range")
                            )
                            if upstream.status_code == 200 and absolute_start is None:
                                absolute_start = 0
                        elif not self._resume_ok(upstream, absolute_start):
                            return
                        watch = attempt < self._MAX_RECONNECTS and absolute_start is not None
                        outcome = await self._relay_body(send, upstream, watch=watch)
                        if outcome == "complete":
                            await send(
                                {"type": "http.response.body", "body": b"", "more_body": False}
                            )
                            return
                        if outcome == "stopped":
                            return
                        self._reconnects += 1
                        logger.warning(
                            "网盘中继上游过慢/停顿，换连接续传：已转 %d 字节（第 %d/%d 次重连）",
                            self._bytes,
                            self._reconnects,
                            self._MAX_RECONNECTS,
                        )
                    finally:
                        await upstream.aclose()
                finally:
                    if private:
                        await client.aclose()
        except httpx.HTTPError as exc:
            logger.warning("转发网盘直链失败：%s", type(exc).__name__)
            if not started and not self._should_stop():
                await self._send_unavailable(scope, send)
        finally:
            watcher.cancel()
            logger.info(
                "网盘中继结束：转发了 %d 字节，用时 %.1f 秒，重连 %d 次",
                self._bytes,
                asyncio.get_running_loop().time() - began,
                self._reconnects,
            )
            if self._probe is not None:
                self._probe.finish(self._bytes, disconnected=self._stopped_early)
            if self._on_close is not None:
                self._on_close()
