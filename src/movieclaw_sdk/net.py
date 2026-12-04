"""插件的网络出口：按用户在「设置 → 网络」里的代理设置连外网（docs/design/plugin-channels.md §7）。

::

    from movieclaw_sdk import net

    client = httpx.AsyncClient(transport=net.http_transport("telegram"))
    client = httpx.AsyncClient(transport=net.http_transport("my-plugin", verify="/data/nas-ca.pem"))
    proxy = await net.proxy_url("discord")   # 给 websockets 这类不吃 httpx transport 的库

- 主进程里运行（随应用携带的插件包、本地插件）：直接用主程序的出口层，配置改了即时生效；
- 独立进程里运行：向宿主询问代理地址（约每 30 秒复查一次）。代理地址可能带账号密码，宿主只
  回答插件「自己的」服务名——条目 id 本身（``wecom-channel``；旧格式带点的 id 用最后一段，
  ``channel.telegram`` → ``telegram``），问别的服务一律直连。

网盘插件必须经这里发请求：宿主调网盘后端期间，出口每发一个请求先向宿主领一个限速名额
（cloud-storage.md §8）。网盘按请求计频率，一次调用里翻几十页也逐页排队、逐页计入每日预算。
"""

from __future__ import annotations

import contextvars
import ssl
import time
from collections.abc import Awaitable, Callable

import httpx

#: 进程外运行时由运行器装上：服务名 → 代理地址（None = 直连）
_resolver: Callable[[str], Awaitable[str | None]] | None = None

#: 进程外复查代理设置的间隔（秒）
REFRESH_S = 30.0

#: 当前这次网盘调用的限速：出口每发一个请求先等它放行。宿主调网盘后端时装上，别的时候是 None；
#: 账号被限流、后台额度用完时它直接抛 ``DriveError``，请求不发出去
pacer: contextvars.ContextVar[Callable[[], Awaitable[None]] | None] = contextvars.ContextVar(
    "movieclaw_net_pacer", default=None
)


async def pace() -> None:
    """发请求前领一个限速名额（不在网盘调用里就直接放行）。"""
    current = pacer.get()
    if current is not None:
        await current()


async def proxy_url(service: str) -> str | None:
    if _resolver is not None:
        return await _resolver(service)
    from movieclaw_net import resolve_proxy_url

    return resolve_proxy_url(service)


def http_transport(service: str, *, verify: bool | str = True) -> httpx.AsyncBaseTransport:
    """某服务的 httpx transport：构造客户端时传 ``transport=``。

    ``verify``：默认校验证书；字符串是 CA 文件路径（自签证书的正解）；``False`` 不校验，凭据可能被
    冒充的服务器拿到，只应由用户显式开启。传了 transport 之后客户端上的 ``verify=`` 不起作用，
    要传在这里。
    """
    context = ssl.create_default_context(cafile=verify) if isinstance(verify, str) else verify
    if _resolver is None:
        from movieclaw_net import egress_transport

        return _Paced(egress_transport(service, verify=context))
    return _Paced(_RemoteTransport(service, context))


class _Paced(httpx.AsyncBaseTransport):
    """每个请求先领限速名额再发。"""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await pace()
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class _RemoteTransport(httpx.AsyncBaseTransport):
    """进程外：按宿主告知的代理建连接，代理设置变了就换一条（旧连接随本 transport 一起关）。"""

    def __init__(self, service: str, verify: ssl.SSLContext | bool = True) -> None:
        self._service = service
        self._verify = verify
        self._inner: httpx.AsyncHTTPTransport | None = None
        self._proxy: str | None = None
        self._checked = 0.0
        self._retired: list[httpx.AsyncHTTPTransport] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        now = time.monotonic()
        if self._inner is None or now - self._checked > REFRESH_S:
            proxy = await proxy_url(self._service)
            self._checked = now
            if self._inner is None or proxy != self._proxy:
                if self._inner is not None:
                    self._retired.append(self._inner)
                from movieclaw_net import build_async_http_transport

                self._inner = build_async_http_transport(proxy=proxy, verify=self._verify)
                self._proxy = proxy
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        for transport in self._retired:
            await transport.aclose()
        self._retired.clear()
        if self._inner is not None:
            await self._inner.aclose()
            self._inner = None
