"""进程外运行器（插件侧，docs/design/plugin-phase3.md §4、plugin-ipc-http.md）。

宿主以 ``python -s -m movieclaw_sdk.runner --path <插件目录> --module <模块> --entry <条目 id>``
拉起本进程，stdin 写一行引导信息（配置、网关地址与令牌）后关闭。插件代码照常写 ``@plugin`` 和
``ctx.on(...)``，拿到的是 ``RemoteContext``，与内核 ``Context`` 同名同签名：

- 插件调宿主：经宿主的插件网关（HTTP over Unix 套接字），服务按契约生成代理，宿主操作直接请求接口；
- 宿主调插件：插件跑完 ``apply`` 后，有导出（监听器、贡献项、回调、路由）就在宿主绑定好的套接字上
  起服务，``/_mc/`` 是控制服务，其余是插件路由；然后经网关报就绪，一次带上全部声明；
- 释放：宿主发 ``SIGTERM``，这里执行 ``ctx.dispose()`` 后退出。

插件自己的 ``print`` 会被改到标准错误；stdout 与 stderr 都只是日志，宿主按行收进日志。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import contextvars
import dataclasses
import importlib
import json
import logging
import os
import sys
import time
import traceback
import types
from collections.abc import AsyncIterator, Callable, Coroutine
from pathlib import Path
from typing import Any

from movieclaw_kernel import (
    DURABLE_EVENTS,
    DeliveryInfo,
    Event,
    Mode,
    Origin,
    Plugin,
    ServiceKey,
)
from movieclaw_kernel.observe import current_locale
from movieclaw_sdk import rpc
from movieclaw_sdk.events import EventType
from movieclaw_sdk.http import UnixHttp
from movieclaw_sdk.ops import (
    OperationRef,
    OpsError,
    SseEvent,
    build_request,
    iter_sse,
    parse_response,
)
from movieclaw_sdk.protocol import dump, encode, known_events, load
from movieclaw_sdk.rpc import RpcClient, ServiceProxy
from movieclaw_sdk.services import SERVICES

logger = logging.getLogger("movieclaw_sdk.runner")

_UNSET: Any = object()
#: 宿主调进来时带的调用号（ASGI 里请求头是小写字节串）
_CALL_HEADER = rpc.CALL_HEADER.lower().encode()

#: 宿主取消一次调用后的宽限期（秒）：收消息循环先看到停止信号自行退出，过期再强制取消
CANCEL_GRACE = 5.0

_current_delivery: contextvars.ContextVar[DeliveryInfo | None] = contextvars.ContextVar(
    "movieclaw_sdk_delivery", default=None
)


# ---------------------------------------------------------------------- 服务门面
# 与进程内服务同名同签名；底下是按契约生成的远程代理（movieclaw_sdk.services / rpc），经网关调宿主。
#: 宿主操作的默认时限（与进程内一致）
_OPS_TIMEOUT = 60.0


class _RemoteOpsClient:
    """宿主操作：直接请求宿主的标准接口（网关上），鉴权、授权、审计都走宿主现有链路。"""

    def __init__(self, runner: Runner, entry_id: str, refs: list[OperationRef]) -> None:
        self._runner = runner
        self.entry_id = entry_id
        self._refs = {ref.operation_id: ref for ref in refs}
        self.operations = frozenset(self._refs)

    def allowed(self, operation_id: str) -> bool:
        return operation_id in self.operations

    def _request(
        self, operation_id: str, arguments: dict[str, Any] | None
    ) -> tuple[OperationRef, str, dict[str, Any], Any]:
        ref = self._refs.get(operation_id)
        if ref is None:
            raise OpsError(
                403, "PLUGIN_OPERATION_DENIED", f"插件没有获得调用 {operation_id} 的授权"
            )
        try:
            path, query, body = build_request(
                ref.path, ref.arg_locations, ref.required, arguments or {}, label=operation_id
            )
        except ValueError as exc:
            raise OpsError(400, "INVALID_ARGUMENTS", str(exc)) from exc
        return ref, path, query, body

    async def call(
        self,
        operation_id: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        ref, path, query, body = self._request(operation_id, arguments)
        if ref.stream:
            raise OpsError(400, "STREAM_OPERATION", f"{operation_id} 是流式操作，请用 stream()")
        host = self._runner.host
        assert host is not None
        response = await host.http.request(
            ref.method.upper(),
            path,
            params=query or None,
            json=body,
            headers=host.headers(),
            timeout=timeout if timeout is not None else _OPS_TIMEOUT,
        )
        return parse_response(response.status_code, response.text)

    async def stream(
        self, operation_id: str, arguments: dict[str, Any] | None = None
    ) -> AsyncIterator[SseEvent]:
        """流式操作（SSE）：逐个产出事件；迭代器关闭即断开。"""
        ref, path, query, body = self._request(operation_id, arguments)
        host = self._runner.host
        assert host is not None
        async with host.http.stream(
            ref.method.upper(), path, params=query or None, json=body, headers=host.headers()
        ) as response:
            if response.status_code >= 400:
                text = (await response.aread()).decode("utf-8", "replace")
                parse_response(response.status_code, text)
            async for event in iter_sse(response.aiter_lines()):
                yield event


class _RemoteHostOps:
    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    async def client(self, ctx: Any, *, timeout: float | None = None) -> _RemoteOpsClient:
        refs = await self._runner.service("ops").operations()
        return _RemoteOpsClient(self._runner, ctx.entry_id, refs)


class _RemoteStore:
    def __init__(self, runner: Runner, entry_id: str) -> None:
        self._api = runner.service("data")
        self.entry_id = entry_id

    async def get(self, key: str, *, scope: str = "global", default: Any = None) -> Any:
        found = await self._api.get(key=key, scope=scope)
        return found.value if found.found else default

    async def set(
        self, key: str, value: Any, *, scope: str = "global", secret: bool = False
    ) -> None:
        await self._api.set(key=key, value=value, scope=scope, secret=secret)

    async def delete(self, key: str, *, scope: str = "global") -> bool:
        return await self._api.delete(key=key, scope=scope)

    async def items(self, *, scope: str = "global") -> dict[str, Any]:
        return await self._api.items(scope=scope)

    async def scopes(self, key: str, *, entity: str | None = None) -> dict[str, Any]:
        return await self._api.scopes(key=key, entity=entity)


class _RemoteDrivePathCache:
    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    def scoped(self, ctx: Any) -> ServiceProxy:
        return self._runner.service("drive-path-cache")


class _RemotePluginData:
    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    def scoped(self, ctx: Any) -> _RemoteStore:
        return _RemoteStore(self._runner, ctx.entry_id)


class _RemoteJobs:
    def __init__(self, runner: Runner) -> None:
        self._api = runner.service("jobs")

    async def create(
        self,
        job_type: str,
        *,
        input: dict[str, Any] | None = None,
        subject: str | None = None,
        priority: int = 0,
        dedupe_key: str | None = None,
        resources: Any = (),
    ) -> Any:
        from movieclaw_sdk.jobs import JobRef

        found = await self._api.create(
            job_type=job_type,
            input=input,
            subject=subject,
            priority=priority,
            dedupe_key=dedupe_key,
            resources=[dataclasses.asdict(r) for r in resources],
        )
        return JobRef(**found)


class _RemotePluginJobs:
    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    def scoped(self, ctx: Any) -> _RemoteJobs:
        return _RemoteJobs(self._runner)


class _RemotePublisher:
    def __init__(self, api: Any, names: set[str]) -> None:
        self._api = api
        self._names = names

    async def publish(self, event: Any, payload: Any) -> None:
        if event.name not in self._names:
            raise ValueError(f"事件 {event.name} 没有登记，先 register")
        await self._api.publish(name=event.name, payload=payload.model_dump(mode="json"))


class _RemotePluginEvents:
    def __init__(self, runner: Runner) -> None:
        self._api = runner.service("events")

    async def register(self, ctx: Any, *events: Any) -> _RemotePublisher:
        definitions = [
            {
                "name": event.name,
                "title": getattr(event, "title", event.name),
                "doc": event.doc,
                "schema": event.payload.model_json_schema(),
            }
            for event in events
        ]
        await self._api.register(definitions=definitions)
        return _RemotePublisher(self._api, {e.name for e in events})


class _RemoteHealth:
    def __init__(self, runner: Runner) -> None:
        self._api = runner.service("health")

    async def degraded(self, key: str, message: str, *, action_href: str | None = None) -> None:
        await self._api.degraded(key=key, message=message, action_href=action_href)

    async def ok(self, key: str, message: str = "") -> None:
        await self._api.ok(key=key, message=message)


class _RemotePluginHealth:
    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    def reporter(self, ctx: Any) -> _RemoteHealth:
        return _RemoteHealth(self._runner)


class RemoteJobContext:
    """进程外任务处理器拿到的 ``JobContext``。

    进度、取消查询交给宿主的真实上下文（网关按调用号找到）。
    """

    def __init__(self, runner: Runner, job_id: str) -> None:
        self._api = runner.service("job")
        self.job_id = job_id
        self._last_progress_write = time.monotonic() - 3600.0

    def progress_due(self, *, min_interval: float = 1.0) -> bool:
        now = time.monotonic()
        if now - self._last_progress_write < min_interval:
            return False
        self._last_progress_write = now
        return True

    async def update_progress(self, **progress: Any) -> None:
        await self._api.update_progress(progress=progress)

    async def current_progress(self) -> dict[str, Any]:
        return dict(await self._api.current_progress() or {})

    async def cancel_requested(self) -> bool:
        return bool(await self._api.cancel_requested())

    async def raise_if_cancelled(self) -> None:
        from movieclaw_sdk.jobs import JobCancelled

        if await self.cancel_requested():
            raise JobCancelled()

    async def acquire_target_resource(self, resource_type: str, resource_id: str | int) -> bool:
        raise NotImplementedError("进程外任务暂不能申请资源锁")


def _contribution(registry: str, item: Any) -> tuple[dict[str, Any], Any]:
    """注册表贡献项 → （发给宿主的数据，留在本进程的东西）。只开放纯数据项与任务处理器。"""
    if registry == "job-handlers":
        title = getattr(item, "title", None)
        return {"versions": sorted(item.definition_versions), "title": title}, item.handler
    if registry == "scheduled-tasks":
        # 处理函数留在本进程：宿主登记一个代理任务，到点经协议调回来
        return {
            "key": item.key,
            "title": item.title,
            "default_trigger_type": str(
                getattr(item.default_trigger_type, "value", item.default_trigger_type)
            ),
            "default_interval_seconds": item.default_interval_seconds,
            "default_cron": item.default_cron,
            "default_enabled": item.default_enabled,
            "description": item.description,
            "title_key": getattr(item, "title_key", None),
            "description_key": getattr(item, "description_key", None),
        }, item.handler
    if registry == "ingest-steps":
        return dataclasses.asdict(item), None
    if registry == "site-data-packs":
        return {"path": str(Path(item).resolve())}, None
    if registry == "library.delete-participants":
        # 预览函数留在本进程：宿主登记一个代理，打开删除弹窗时经协议调回来
        return {
            "label": item.label,
            "help": item.help,
            "job_type": item.job_type,
            "applies_to": sorted(item.applies_to),
        }, item
    if registry == "downloader-adapters":
        from movieclaw_sdk.config_schema import connection_schema

        # 适配器留在本进程：宿主登记一个代理，下载器的每个方法经协议调回来
        return {
            "type": item.type,
            "title": item.title,
            # 连接参数的 Schema：模型留在本进程，宿主只要它的描述
            "connection": connection_schema(item),
            "help": item.help,
        }, item
    if registry == "drive-backends":
        from movieclaw_sdk.drives import backend_spec

        # 后端留在本进程：宿主登记一个代理，登录与文件操作经协议调回来（cloud-storage.md §11.6）
        return backend_spec(item), item
    if registry == "im-channels":
        from movieclaw_sdk.channels import driver_spec

        # 驱动留在本进程：宿主登记一个桩，收发与绑定经协议调回来（plugin-channels.md §5.3）
        return driver_spec(item), item
    raise NotImplementedError(f"进程外插件暂不能往注册表 {registry} 贡献")


def _operations(routes: list[Any]) -> dict[str, dict[str, Any]]:
    """各路由的参数与请求体定义（引用展开成内联）。

    宿主那边只挂一个通用的转发端点，FastAPI 看不到插件端点的签名；不把定义带过去，
    接口目录里就没有参数，mclaw 生成不出对应的选项，AI 助手也就传不了参。
    """
    from fastapi.openapi.utils import get_openapi

    spec = get_openapi(title="plugin", version="0", routes=routes)
    schemas = spec.get("components", {}).get("schemas", {})

    def inline(node: Any, depth: int = 0) -> Any:
        if isinstance(node, list):
            return [inline(item, depth) for item in node]
        if not isinstance(node, dict):
            return node
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/") and depth < 20:
            return inline(schemas.get(ref.rsplit("/", 1)[1], {}), depth + 1)
        return {key: inline(value, depth) for key, value in node.items()}

    found: dict[str, dict[str, Any]] = {}
    for methods in spec.get("paths", {}).values():
        for operation in methods.values():
            extra = {
                key: inline(operation[key])
                for key in ("description", "parameters", "requestBody")
                if key in operation
            }
            found[operation.get("operationId", "")] = extra
    return found


class _RemotePluginRoutes:
    """插件路由：路由器挂进本进程自己的 ASGI 应用（Unix 套接字）。

    宿主按区挂代理路由，鉴权、验签都在宿主；请求与响应流式转发。
    """

    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    def mount(self, ctx: Any, router: Any, *, zone: str = "admin") -> str:
        from fastapi.routing import APIRoute

        prefix = f"/api/v1/plugins/{ctx.entry_id}"
        api_routes = [route for route in router.routes if isinstance(route, APIRoute)]
        operations = _operations(api_routes)
        routes = [
            {
                "path": route.path,
                "methods": sorted(route.methods or ()),
                "operation_id": route.operation_id,
                "summary": route.summary,
                "name": route.name,
                "openapi": operations.get(route.operation_id) or {},
            }
            for route in api_routes
        ]
        self._runner.serve_router(router, prefix)
        self._runner.declare("routes", {"zone": zone, "routes": routes})
        return prefix

    async def sign(
        self,
        ctx: Any,
        path: str,
        *,
        params: dict[str, str] | None = None,
        expires_in: int | None = None,
        absolute: bool = False,
    ) -> str:
        return await self._runner.service("routes").sign(
            path=path, params=params, expires_in=expires_in, absolute=absolute
        )


class _RemoteCallbacks:
    """回调端点：处理函数留在本进程，宿主登记转发函数；发密钥、作废经协议交给宿主。

    只能在 ``apply`` 里登记（和插件路由一样随握手声明给宿主）。
    """

    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    def endpoint(
        self,
        ctx: Any,
        name: str,
        handler: Callable[..., Any],
        *,
        methods: tuple[str, ...] = ("POST",),
        max_body: int = 1024 * 1024,
        timeout: float = 10.0,
    ) -> None:
        if name in ctx._callbacks:
            raise ValueError(f"回调端点 {name} 重复登记")
        ctx._callbacks[name] = handler
        self._runner.declare(
            "callbacks",
            {
                "name": name,
                "methods": [m.upper() for m in methods],
                "max_body": int(max_body),
                "timeout": float(timeout),
            },
        )

    async def issue(self, ctx: Any, name: str, *, scope: str = "plugin") -> Any:
        from movieclaw_sdk.callbacks import issued_from_dict

        issued = await self._runner.service("callbacks").issue(name=name, scope=scope)
        return issued_from_dict(issued)

    async def revoke(self, ctx: Any, key_id: int) -> None:
        await self._runner.service("callbacks").revoke(key_id=int(key_id))

    async def keys(self, ctx: Any, name: str | None = None) -> list[Any]:
        from movieclaw_sdk.callbacks import issued_from_dict

        found = await self._runner.service("callbacks").keys(name=name)
        return [issued_from_dict(d) for d in found]


class _RemoteFiles:
    """文件接口（插件侧）。

    ``open`` 由宿主检查授权后打开，文件描述符经专用套接字递过来，插件直接读写。
    """

    def __init__(self, runner: Runner, entry_id: str, data_dir: str) -> None:
        self._runner = runner
        self._api = runner.service("files")
        self.entry_id = entry_id
        self._private = Path(data_dir) / "plugins" / "data" / entry_id

    async def open(self, path: Any, mode: str = "rb") -> Any:
        if "b" not in mode:
            raise ValueError("只支持二进制模式（rb / wb / ab / r+b）")
        token = await self._api.open(path=os.fspath(path), mode=mode)
        fd = await self._runner.receive_fd(token)
        return os.fdopen(fd, mode)

    async def stat(self, path: Any) -> dict[str, Any] | None:
        return await self._api.stat(path=os.fspath(path))

    async def exists(self, path: Any) -> bool:
        return await self.stat(path) is not None

    async def listdir(self, path: Any) -> list[str]:
        return list(await self._api.listdir(path=os.fspath(path)))

    async def makedirs(self, path: Any) -> None:
        await self._api.makedirs(path=os.fspath(path))

    async def rename(self, src: Any, dst: Any) -> None:
        await self._api.rename(src=os.fspath(src), dst=os.fspath(dst))

    async def remove(self, path: Any) -> None:
        await self._api.remove(path=os.fspath(path))

    def path(self, alias: str, *parts: str) -> str:
        if alias != "plugin":
            raise ValueError("path() 只支持 plugin 别名")
        return str(self._private.joinpath(*parts))

    def response(self, path: Any) -> Any:
        """路由里交出文件：只回一个响应头，宿主代理检查授权后自己发送（插件碰不到字节）。"""
        from urllib.parse import quote

        from starlette.responses import Response

        # 响应头只能是 latin-1：路径（常含中文）按百分号编码，宿主侧解码
        return Response(status_code=200, headers={"X-MovieClaw-Sendfile": quote(os.fspath(path))})


class _RemotePluginFiles:
    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    def scoped(self, ctx: Any) -> _RemoteFiles:
        return _RemoteFiles(self._runner, ctx.entry_id, ctx.settings.data_dir)


class _RemoteAgentService:
    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    def scoped(self, ctx: Any) -> Any:
        from movieclaw_sdk.agent import AgentClient

        return AgentClient(self._runner.service("agent"))


_SERVICE_PROXIES: dict[str, Callable[[Runner], Any]] = {
    "agent": _RemoteAgentService,
    "host-ops": _RemoteHostOps,
    "plugin-data": _RemotePluginData,
    "drive-path-cache": _RemoteDrivePathCache,
    "plugin-health": _RemotePluginHealth,
    "plugin-routes": _RemotePluginRoutes,
    "plugin-callbacks": _RemoteCallbacks,
    "plugin-files": _RemotePluginFiles,
    "plugin-jobs": _RemotePluginJobs,
    "plugin-events": _RemotePluginEvents,
}


class RemoteContext:
    """进程外插件拿到的上下文：与内核 ``Context`` 同名同签名。

    支持事件与钩子（含可靠事件与 ``ctx.delivery``）、后台任务、清理；宿主操作、插件数据、
    健康上报三种服务；往任务处理器、入库槽位、站点数据包三个注册表贡献；插件路由与签名链接。
    """

    @property
    def locale(self) -> str:
        return current_locale.get()

    def __init__(
        self,
        runner: Runner,
        entry_id: str,
        title: str,
        config: Any,
        inject: tuple[str, ...],
        data_dir: str = "./data",
    ) -> None:
        self._runner = runner
        self._inject = inject
        #: 只有数据目录：进程外插件拿不到宿主的完整配置（里面有主密钥、数据库地址）
        self.settings = types.SimpleNamespace(data_dir=data_dir)
        self.entry_id = entry_id
        self.title = title
        self.config = config
        self.third_party = True
        self.logger = logging.getLogger(f"movieclaw_plugin.{entry_id}")
        self._handlers: dict[str, tuple[Event[Any, Any], Callable[..., Any]]] = {}
        self._jobs: dict[str, Callable[..., Any]] = {}
        self._scheduled: dict[str, Callable[..., Any]] = {}
        self._channels: dict[str, Any] = {}
        self._participants: dict[str, Any] = {}
        self._downloaders: dict[str, Any] = {}
        self._drives: dict[str, Any] = {}
        #: 按（登记 id, 连接配置）缓存的适配器实例：复用登录态与连接，close 时丢掉
        self._downloader_instances: dict[tuple[str, str], Any] = {}
        self._callbacks: dict[str, Callable[..., Any]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._effects: list[Callable[[], Any]] = []

    def on(
        self,
        event: Event[Any, Any],
        handler: Callable[..., Any],
        *,
        id: str | None = None,
        priority: int = 0,
        durable: bool = False,
    ) -> None:
        known = known_events().get(event.name)
        # 插件事件只在宿主运行时目录里；先上报订阅声明，由宿主核对是否已登记。
        custom = known is None and isinstance(event, EventType) and event.owner == "plugin"
        if known is not event and not custom:
            raise ValueError(f"事件 {event.name} 没有开放给第三方插件")
        if durable:
            if not event.durable:
                raise TypeError(f"事件 {event.name} 不能可靠订阅（高频事件或钩子）")
            if not id:
                raise ValueError(f"可靠订阅 {event.name} 的监听器必须有稳定 id")
            if DURABLE_EVENTS.name not in self._inject:
                raise ValueError(f"可靠订阅 {event.name} 须在 inject 里声明 DURABLE_EVENTS")
        key = id or f"{event.name}#{len(self._handlers)}"
        if key in self._handlers:
            raise ValueError(f"监听器 id 重复：{key}")
        self._handlers[key] = (event, handler)
        self._runner.declare(
            "listeners",
            {"event": event.name, "id": key, "priority": priority, "durable": durable},
        )

    def task(self, coro: Coroutine[Any, Any, Any], *, name: str) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coro, name=f"plugin:{self.entry_id}:{name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def effect(self, disposer: Callable[[], Any], *, label: str = "effect") -> None:
        self._effects.append(disposer)

    @property
    def delivery(self) -> DeliveryInfo | None:
        """当前在处理的可靠事件的投递信息（与内核 ``ctx.delivery`` 相同）。"""
        return _current_delivery.get()

    def use(self, key: ServiceKey[Any]) -> Any:
        if key.name not in self._inject:
            raise LookupError(f"服务 {key.name} 没有在 inject 里声明")
        factory = _SERVICE_PROXIES.get(key.name)
        if factory is None:
            raise NotImplementedError(f"进程外插件暂不能使用服务 {key.name}")
        return factory(self._runner)

    def contribute(
        self,
        key: Any,
        id: str,
        item: Any,
        *,
        priority: int = 0,
        override: bool = False,
    ) -> None:
        data, local = _contribution(key.name, item)
        if key.name == "job-handlers":
            self._jobs[id] = local
        if key.name == "scheduled-tasks":
            self._scheduled[id] = local
        if key.name == "im-channels":
            self._channels[id] = local
        if key.name == "library.delete-participants":
            self._participants[id] = local
        if key.name == "downloader-adapters":
            self._downloaders[id] = local
        if key.name == "drive-backends":
            self._drives[id] = local
        self._runner.declare(
            "contributions",
            {
                "registry": key.name,
                "id": id,
                "item": data,
                "priority": priority,
                "override": override,
            },
        )

    async def dispose(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for disposer in reversed(self._effects):
            try:
                result = disposer()
                if asyncio.iscoroutine(result):
                    await result
            except Exception:  # noqa: BLE001 -- 清理出错不影响其余清理
                logger.exception("插件清理函数出错")


class _RemoteAccount:
    """插件进程里的通道账号句柄：字段来自宿主，回调经协议回到宿主的中枢。"""

    def __init__(self, runner: Runner, channel: str, data: dict[str, Any]) -> None:
        self._runner = runner
        self._channel = channel
        self.channel_id = data["channel_id"]
        self.id = data["id"]
        self.display_name = data["display_name"]
        self.bound_user = data.get("bound_user")
        self.credentials = dict(data.get("credentials") or {})
        self.state = dict(data.get("state") or {})
        self.quiescing = asyncio.Event()
        self.stopping = asyncio.Event()

    async def inbound(self, message: Any) -> None:
        from movieclaw_sdk.channels import message_dict

        if self.quiescing.is_set():
            return
        await self._runner.service("channels").inbound(
            channel=self._channel, account=self.id, message=message_dict(message)
        )

    async def save_state(self, patch: dict[str, Any]) -> None:
        if self.quiescing.is_set():
            return
        self.state.update(patch)
        await self._runner.service("channels").save_state(
            channel=self._channel, account=self.id, patch=patch
        )


class Runner:
    def __init__(self) -> None:
        #: 宿主网关的客户端（引导信息到了才建）
        self.host: RpcClient | None = None
        self._services: dict[str, ServiceProxy] = {}
        #: apply 期间收集的声明，就绪时一次报给宿主（之后不能再声明）
        self.declarations: dict[str, list[dict[str, Any]]] = {
            "listeners": [],
            "contributions": [],
            "routes": [],
            "callbacks": [],
        }
        self._declared = False
        self._calls: set[asyncio.Task[Any]] = set()
        #: 调用 id → 处理它的任务（宿主可以取消一次调用，如停掉通道账号的收消息循环）
        self._call_tasks: dict[str, asyncio.Task[Any]] = {}
        #: 调用 id → 取消时先置位的停止信号（给收消息循环一个体面退出的机会）
        self._stoppers: dict[str, asyncio.Event] = {}
        #: (通道, 账号) → 正在运行的账号句柄
        self._accounts: dict[tuple[str, str], Any] = {}
        self.ctx: RemoteContext | None = None
        self.listen_fd: int | None = None
        """宿主绑定好的路由监听套接字（``--listen-fd``）：插件不自己绑定，别的插件就连不上它。"""
        self.fd_socket: Any = None
        self._fds: dict[str, int] = {}
        self._fd_waiters: dict[str, asyncio.Future[int]] = {}
        self._fd_lock = asyncio.Lock()
        self._app: Any = None
        self._server: Any = None
        self._serving: asyncio.Task[Any] | None = None

    async def receive_fd(self, token: str) -> int:
        """收宿主递来的文件描述符（宿主先发描述符、再回 RPC，同一条套接字上按序到达）。"""
        import socket

        if self.fd_socket is None:
            raise RuntimeError("宿主没有为这个插件建立文件通道")
        async with self._fd_lock:
            while token not in self._fds:
                message, fds, _flags, _addr = await asyncio.to_thread(
                    socket.recv_fds, self.fd_socket, 128, 1
                )
                if not message:
                    raise RuntimeError("文件通道已关闭")
                for got in fds:
                    self._fds[message.decode()] = got
            return self._fds.pop(token)

    def declare(self, kind: str, item: dict[str, Any]) -> None:
        if self._declared:
            raise RuntimeError("只能在 apply 里声明（插件已经就绪）")
        self.declarations[kind].append(item)

    @property
    def exporting(self) -> bool:
        """宿主有没有东西要调进来（没有就不开服务）。纯数据贡献（入库步骤、站点数据包）不算。"""
        declared = self.declarations
        data_only = {"ingest-steps", "site-data-packs"}
        return bool(
            declared["listeners"]
            or declared["routes"]
            or declared["callbacks"]
            or any(c["registry"] not in data_only for c in declared["contributions"])
        )

    def serve_router(self, router: Any, prefix: str) -> None:
        """插件路由挂进本进程的 FastAPI 应用（第一次挂时才导入 FastAPI）。"""
        from fastapi import FastAPI

        if self._app is None:
            self._app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
        self._app.include_router(router, prefix=prefix)

    async def start_serving(self) -> None:
        """在宿主绑定好的套接字上起服务：``/_mc/`` 是控制服务，其余是插件路由。"""
        import socket

        import uvicorn

        if self.listen_fd is None:
            raise RuntimeError("宿主没有为这个插件分配套接字")
        config = uvicorn.Config(
            self.asgi,
            interface="asgi3",
            lifespan="off",
            log_level="warning",
            access_log=False,
            timeout_keep_alive=300,
        )
        config.load()
        self._server = uvicorn.Server(config)
        sock = socket.socket(fileno=self.listen_fd)
        # 不用 serve()：它会接管 SIGTERM，而 SIGTERM 是宿主请插件释放的信号
        self._serving = asyncio.get_running_loop().create_task(self._server._serve(sockets=[sock]))
        deadline = time.monotonic() + 15
        while not self._server.started:
            if self._serving.done():
                self._serving.result()
                raise RuntimeError("插件服务没有起来")
            if time.monotonic() > deadline:
                raise RuntimeError("插件服务 15 秒内没有起来")
            await asyncio.sleep(0.01)

    async def stop_serving(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._serving is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._serving, 5)

    async def asgi(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """按路径分流；请求带的调用号放进上下文，处理期间发出的宿主调用原样带回。"""
        if scope["type"] != "http":
            return
        headers = dict(scope.get("headers") or ())
        call_token = rpc.current_call.set(headers.get(_CALL_HEADER, b"").decode("latin-1") or None)
        # The host sends a normalized locale. Missing headers preserve old-host behavior.
        language = headers.get(b"accept-language", b"zh-Hans").decode("latin-1")
        locale_token = current_locale.set(
            language if language in {"en", "zh-Hans", "de", "es"} else "en"
        )
        try:
            if scope["path"].startswith("/_mc/"):
                await self._control(scope, receive, send)
            elif self._app is not None:
                await self._app(scope, receive, send)
            else:
                await _respond(send, 404, {"code": "NOT_FOUND", "message": "没有这个地址"})
        finally:
            current_locale.reset(locale_token)
            rpc.current_call.reset(call_token)

    async def _control(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """宿主调进来：``POST /_mc/{kind}/{target}``，或体面停止一次调用 ``/_mc/cancel``。

        处理结果（含插件处理失败）都是 200 + 结果信封，与宿主侧还原异常的口径一致；
        宿主断开（超时、取消）就取消这次处理。
        """
        from urllib.parse import unquote

        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        data = json.loads(body) if body else {}
        kind, _, target = scope["path"][len("/_mc/") :].partition("/")
        if kind == "cancel":
            self._cancel(str(data.get("call") or ""))
            await _respond(send, 200, {})
            return
        call_id = rpc.current_call.get() or ""
        task = asyncio.get_running_loop().create_task(
            self._handle_call(
                {
                    "id": call_id,
                    "kind": None if kind == "listener" else kind,
                    "listener": unquote(target),
                    "payload": data.get("payload"),
                    "job_id": data.get("job_id"),
                    "delivery": data.get("delivery"),
                }
            )
        )
        self._call_tasks[call_id] = task

        async def watch() -> None:
            # 宿主走了（超时、取消）：按取消处理（通道收消息循环先给体面退出的机会）
            while (await receive())["type"] != "http.disconnect":
                pass
            self._cancel(call_id)

        watcher = asyncio.get_running_loop().create_task(watch())
        try:
            reply = await task
        except asyncio.CancelledError:
            if not task.cancelled():
                raise
            reply = {"ok": False, "error": "已取消", "error_kind": "cancelled"}
        finally:
            watcher.cancel()
            self._call_tasks.pop(call_id, None)
        with contextlib.suppress(Exception):
            await _respond(send, 200, reply)

    def service(self, name: str) -> ServiceProxy:
        """宿主导出的一个服务（按契约生成的远程代理）。"""
        proxy = self._services.get(name)
        if proxy is None:
            if self.host is None:
                raise RuntimeError("宿主网关还没连上")
            proxy = self._services[name] = ServiceProxy(self.host, name, SERVICES[name])
        return proxy

    # ------------------------------------------------------------------ 调用
    async def _handle_call(self, message: dict[str, Any]) -> None:
        call_id = message["id"]
        rpc.current_call.set(call_id)
        delivery = message.get("delivery")
        if delivery is not None:
            origin = delivery["origin"]
            _current_delivery.set(
                DeliveryInfo(
                    event_id=delivery["event_id"],
                    name=delivery["name"],
                    occurred_at=delivery["occurred_at"],
                    origin=Origin(
                        kind=origin["kind"], id=origin["id"], chain=tuple(origin["chain"])
                    ),
                    attempt=delivery["attempt"],
                )
            )
        handler = {
            "job": self._handle_job,
            "scheduled-task": self._handle_scheduled,
            "channel": self._handle_channel,
            "callback": self._handle_callback,
            "delete-preview": self._handle_delete_preview,
            "downloader": self._handle_downloader,
            "drive": self._handle_drive,
        }.get(message.get("kind") or "")
        if handler is not None:
            return await handler(message)
        try:
            assert self.ctx is not None
            event, handler = self.ctx._handlers[message["listener"]]
            payload = load(event.payload, message["payload"])
            if event.mode is Mode.WATERFALL:
                result = await _maybe_await(handler(payload, self._next_for(call_id, event)))
            else:
                result = await _maybe_await(handler(payload))
            data = dump(event.result, result) if event.mode is not Mode.EMIT else None
            return {"ok": True, "result": data}
        except Exception as exc:  # noqa: BLE001 -- 监听器出错原样报给宿主，由宿主按内核规则处理
            return {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(limit=8),
            }

    async def _handle_job(self, message: dict[str, Any]) -> None:
        from movieclaw_sdk.jobs import JobCancelled, JobControlError, JobRetry

        reply: dict[str, Any] = {}
        try:
            assert self.ctx is not None
            handler = self.ctx._jobs[message["listener"]]
            context = RemoteJobContext(self, message["job_id"])
            result = await _maybe_await(handler(context, message["payload"]))
            reply.update(ok=True, result=result)
        except JobCancelled:
            reply.update(ok=False, error="任务已取消", job={"cls": "JobCancelled"})
        except JobControlError as exc:
            job: dict[str, Any] = {"cls": type(exc).__name__, **exc.as_error()}
            if isinstance(exc, JobRetry):
                job["delay_seconds"] = exc.delay_seconds
            reply.update(ok=False, error=exc.message, job=job)
        except Exception as exc:  # noqa: BLE001 -- 未知错误：宿主按「未知错误」收敛
            traceback.print_exc()
            reply.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        return reply

    async def _handle_scheduled(self, message: dict[str, Any]) -> None:
        """定时任务到点（宿主的调度器触发），跑插件的处理函数。"""
        reply: dict[str, Any] = {}
        try:
            assert self.ctx is not None
            await _maybe_await(self.ctx._scheduled[message["listener"]]())
            reply.update(ok=True, result=None)
        except Exception as exc:  # noqa: BLE001 -- 出错原样报给宿主，由调度器记为这次执行失败
            traceback.print_exc()
            reply.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        return reply

    async def _handle_delete_preview(self, message: dict[str, Any]) -> None:
        """宿主要删除参与方的预览（library-boundary.md §3.2）：只读，按这次要删的文件说明后果。"""
        from movieclaw_api.services.library.delete_participants import DeleteRequest, Preview

        reply: dict[str, Any] = {}
        try:
            assert self.ctx is not None
            participant = self.ctx._participants[message["listener"]]
            preview = await participant.preview(DeleteRequest.model_validate(message["payload"]))
            if not isinstance(preview, Preview):
                raise TypeError("删除参与方的预览须返回 Preview")
            reply.update(ok=True, result=preview.model_dump(mode="json"))
        except Exception as exc:  # noqa: BLE001 -- 预览出错原样报给宿主，宿主把选项置为不可勾
            reply.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        return reply

    async def _handle_downloader(self, message: dict[str, Any]) -> None:
        """宿主调下载器适配器的一个方法（downloader-adapters.md §4）。"""
        import json

        from movieclaw_sdk import downloaders as dl

        cid = message["listener"]
        payload = message["payload"]
        method, args = payload["method"], payload.get("args") or {}
        reply: dict[str, Any] = {}
        try:
            assert self.ctx is not None
            key = (cid, json.dumps(payload["config"], sort_keys=True))
            instance = self.ctx._downloader_instances.get(key)
            if method == "close":
                if instance is not None:
                    del self.ctx._downloader_instances[key]
                    await instance.close()
                reply.update(ok=True, result=None)
                return reply
            if instance is None:
                adapter = self.ctx._downloaders[cid]
                instance = adapter.factory(dl.DownloaderConfig.model_validate(payload["config"]))
                self.ctx._downloader_instances[key] = instance
            if method == "submit":
                args = {"request": dl.request_from_dict(args["request"])}
            elif method == "set_limits":
                args = {"limits": dl.DownloaderLimits.model_validate(args["limits"])}
            result = await getattr(instance, method)(**args)
            if isinstance(result, list):
                result = [
                    r.model_dump(mode="json") if hasattr(r, "model_dump") else r for r in result
                ]
            elif isinstance(result, tuple):
                result = list(result)
            elif hasattr(result, "model_dump"):
                result = result.model_dump(mode="json")
            reply.update(ok=True, result=result)
        except dl.DownloaderException as exc:
            reply.update(ok=False, error=exc.message, error_kind=type(exc).__name__)
            if getattr(exc, "message_ref", None):
                reply["message_ref"] = exc.message_ref
        except Exception as exc:  # noqa: BLE001 -- 未知错误原样报给宿主
            reply.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        return reply

    async def _handle_drive(self, message: dict[str, Any]) -> None:
        """宿主调网盘后端的一个方法（cloud-storage.md §11.6）。

        结果一律装在信封里返回：网盘错误（限流要带等待秒数）与换了的凭据（出错时也可能已经刷新过令牌）
        都要原样带回宿主，不走通用的失败通道。
        """
        from movieclaw_sdk import drives as dv

        payload = message["payload"]
        method = payload["method"]
        args = payload.get("args") or {}
        account = dv.account_from(payload["account"]) if payload.get("account") else None
        before = dict(account.credentials) if account is not None else None
        envelope: dict[str, Any] = {}
        if account is not None:
            from movieclaw_sdk import net

            async def pace() -> None:
                # 限速器在宿主：带着调用号回去领名额（cloud-storage.md §8）
                error = await self.service("net").pace()
                if error:
                    raise dv.error_from(error)

            net.pacer.set(pace)
        try:
            assert self.ctx is not None
            backend = self.ctx._drives[message["listener"]]
            if method == "begin_login":
                envelope["value"] = dv.flow_dict(await backend.begin_login(args["options"]))
            elif method == "login_state":
                envelope["value"] = dv.flow_dict(await backend.login_state(args["flow_id"]))
            elif method == "cancel_login":
                await backend.cancel_login(args["flow_id"])
            elif method == "login_with_cookie":
                result = await backend.login_with_cookie(args["cookie_header"])
                envelope["value"] = dv.result_dict(result)
            elif method == "login_with_form":
                envelope["value"] = dv.result_dict(await backend.login_with_form(args["values"]))
            elif method == "account_info":
                envelope["value"] = dv.info_dict(await backend.account_info(account))
            elif method == "list_dir":
                dirs = await backend.list_dir(account, args["dir_id"])
                envelope["value"] = [dv.remote_dir_dict(d) for d in dirs]
            elif method == "list_tree":
                envelope["value"] = dv.tree_dict(await backend.list_tree(account, args["dir_id"]))
            elif method == "changes":
                page = await backend.changes(account, args.get("cursor"))
                envelope["value"] = dv.change_page_dict(page)
            elif method == "ensure_dir":
                envelope["value"] = await backend.ensure_dir(
                    account, args["parent_id"], args["path"]
                )
            elif method == "begin_upload":
                range_data = args.get("range_data")
                step = await backend.begin_upload(
                    account,
                    args["dir_id"],
                    args["name"],
                    dv.fingerprint_from(args["fingerprint"]),
                    args.get("state"),
                    base64.b64decode(range_data) if range_data is not None else None,
                )
                envelope["value"] = dv.upload_step_dict(step)
            elif method == "upload_part":
                envelope["value"] = await backend.upload_part(
                    account, args["state"], args["index"], base64.b64decode(args["data"])
                )
            elif method == "finish_upload":
                item = await backend.finish_upload(account, args["state"])
                envelope["value"] = dv.remote_file_dict(item)
            elif method == "delete":
                await backend.delete(account, list(args["remote_ids"]))
            elif method == "stat":
                item = await backend.stat(account, args["remote_id"])
                envelope["value"] = dv.remote_file_dict(item)
            elif method == "direct_link":
                link = await backend.direct_link(account, args["remote_id"], args["user_agent"])
                envelope["value"] = dv.link_dict(link)
            else:
                raise ValueError(f"未知的网盘后端方法 {method}")
        except dv.DriveError as exc:
            envelope["error"] = dv.error_dict(exc)
        except ValueError as exc:
            envelope["error"] = {"kind": "ValueError", "message": str(exc)}
        except Exception as exc:  # noqa: BLE001 -- 未知错误按临时错误报给宿主
            traceback.print_exc()
            envelope["error"] = {"kind": "Transient", "message": f"{type(exc).__name__}: {exc}"}
        if account is not None and account.credentials != before:
            envelope["credentials"] = dict(account.credentials)
        return {"ok": True, "result": envelope}

    async def _handle_callback(self, message: dict[str, Any]) -> None:
        """宿主转来一次回调请求（plugin-callbacks.md §4.3）。"""
        from movieclaw_sdk.callbacks import CallbackResponse, request_from_dict, response_dict

        reply: dict[str, Any] = {}
        try:
            assert self.ctx is not None
            handler = self.ctx._callbacks[message["listener"]]
            response = await _maybe_await(handler(request_from_dict(message["payload"])))
            if not isinstance(response, CallbackResponse):
                raise TypeError("回调处理函数须返回 CallbackResponse")
            reply.update(ok=True, result=response_dict(response))
        except Exception as exc:  # noqa: BLE001 -- 原样报给宿主，宿主回 500
            traceback.print_exc()
            reply.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        return reply

    async def _handle_channel(self, message: dict[str, Any]) -> None:
        """宿主调通道驱动的一个方法（plugin-channels.md §5.3）。"""
        from movieclaw_sdk import channels as ch

        call_id = message["id"]
        cid = message["listener"]
        payload = message["payload"]
        method = payload["method"]
        reply: dict[str, Any] = {}
        try:
            assert self.ctx is not None
            driver = self.ctx._channels[cid]
            result: Any = None
            if method == "validate":
                result = ch.bind_result_dict(await driver.validate(payload["fields"]))
            elif method == "begin_flow":
                accounts = [_RemoteAccount(self, cid, a) for a in payload["accounts"]]
                result = ch.flow_dict(await driver.begin_flow(accounts))
            elif method == "flow_state":
                result = ch.flow_dict(await driver.flow_state(payload["flow_id"]))
            elif method == "flow_input":
                state = await driver.flow_input(payload["flow_id"], payload["value"])
                result = ch.flow_dict(state)
            elif method == "cancel_flow":
                await driver.cancel_flow(payload["flow_id"])
            elif method == "run":
                account = _RemoteAccount(self, cid, payload["account"])
                key = (cid, account.id)
                self._accounts[key] = account
                self._stoppers[call_id] = account.stopping
                try:
                    await driver.run(account)
                    if account.quiescing.is_set() and not account.stopping.is_set():
                        # 停收后仍保留 live account，宿主可完成中断提示与 typing
                        # 清理；最终取消 run RPC 时才进入 stopping 并注销。
                        await account.stopping.wait()
                finally:
                    self._stoppers.pop(call_id, None)
                    if self._accounts.get(key) is account:
                        del self._accounts[key]
            elif method == "quiesce":
                account = self._account(cid, payload["account"])
                account.quiescing.set()
                await driver.quiesce(account)
            elif method == "push_target":
                target = driver.push_target(self._account(cid, payload["account"]))
                result = ch.reply_dict(target) if target is not None else None
            elif method == "webhook":
                from movieclaw_sdk.callbacks import request_from_dict, response_dict

                # 平台回调：用收消息循环里的那个账号句柄，inbound 才回得到中枢
                account = self._account(cid, payload["account"])
                response = await driver.webhook(account, request_from_dict(payload["request"]))
                result = response_dict(response)
            else:
                account = self._account(cid, payload["account"])
                reply_to = ch.reply_from(payload["reply"])
                if method == "send":
                    await driver.send(account, reply_to, payload["text"])
                elif method == "send_photo":
                    import base64

                    photo = base64.b64decode(payload["photo"])
                    await driver.send_photo(account, reply_to, photo, payload["caption"])
                elif method == "typing":
                    await driver.typing(account, reply_to, bool(payload["on"]))
                else:
                    raise ValueError(f"未知的通道方法 {method}")
            reply.update(ok=True, result=result)
        except asyncio.CancelledError:
            reply.update(ok=False, error="已取消", error_kind="cancelled")
        except Exception as exc:  # noqa: BLE001 -- 原样报给宿主，由宿主还原成对应异常
            kind = (
                "auth"
                if isinstance(exc, ch.ChannelAuthError)
                else "value"
                if isinstance(exc, ValueError)
                else "error"
            )
            message_text = str(exc) if kind != "error" else f"{type(exc).__name__}: {exc}"
            reply.update(ok=False, error=message_text, error_kind=kind)
            if getattr(exc, "message_ref", None):
                reply["message_ref"] = exc.message_ref
        return reply

    def _account(self, cid: str, data: dict[str, Any]) -> Any:
        """收发用的账号句柄：账号在运行就用运行中的那个（驱动可能在它身上记了状态）。"""
        live = self._accounts.get((cid, data["id"]))
        return live if live is not None else _RemoteAccount(self, cid, data)

    def _cancel(self, call_id: str) -> None:
        """宿主要停一次调用：先置停止信号，宽限期过了还没结束再强制取消。"""
        stopper = self._stoppers.get(call_id)
        task = self._call_tasks.get(call_id)
        if stopper is not None:
            stopper.set()
        if task is None:
            return

        async def force() -> None:
            await asyncio.sleep(CANCEL_GRACE if stopper is not None else 0)
            if not task.done():
                task.cancel()

        helper = asyncio.get_running_loop().create_task(force())
        self._calls.add(helper)
        helper.add_done_callback(self._calls.discard)

    def _next_for(self, call_id: str, event: Event[Any, Any]) -> Callable[..., Any]:
        async def next_(new_value: Any = _UNSET) -> Any:
            hooks = self.service("hooks")
            if new_value is _UNSET:
                result = await hooks.next()
            else:
                result = await hooks.next(payload=dump(event.payload, new_value), replace=True)
            return load(event.result, result)

        return next_


async def _respond(send: Any, status: int, body: Any) -> None:
    data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": data})


async def _maybe_await(value: Any) -> Any:
    if asyncio.iscoroutine(value):
        return await value
    return value


def _find_plugin(module_name: str, entry_id: str) -> Plugin:
    module = importlib.import_module(module_name)
    for value in vars(module).values():
        if isinstance(value, Plugin) and value.name == entry_id:
            return value
    raise LookupError(f"模块 {module_name} 里没有名为 {entry_id} 的插件")


async def run(args: argparse.Namespace, init: dict[str, Any]) -> int:
    """跑插件：apply → 有导出就起服务 → 经网关报就绪 → 等 SIGTERM（或宿主没了）→ 清理退出。"""
    import signal

    loop = asyncio.get_running_loop()
    runner = Runner()
    if args.fd_socket is not None:
        import socket

        runner.fd_socket = socket.socket(fileno=args.fd_socket)
    runner.listen_fd = args.listen_fd
    runner.host = RpcClient(
        UnixHttp(
            init["gateway"],
            headers={"Authorization": f"Bearer {init['token']}", "X-MovieClaw-Client": "plugin"},
        ),
        "/api/v1/plugin-runtime",
    )
    from movieclaw_sdk import net

    async def resolve_proxy(service: str) -> str | None:
        return await runner.service("net").proxy(service=service)

    # 网络出口（movieclaw_sdk.net）：本进程读不到主程序的代理设置，问宿主
    net._resolver = resolve_proxy
    stop = asyncio.Event()
    loop.add_signal_handler(signal.SIGTERM, stop.set)
    session = runner.service("session")
    try:
        found = _find_plugin(args.module, args.entry)
        config = init.get("config")
        if found.config is not None:
            config = found.config.model_validate(config or {})
        inject = tuple(key.name for key in found.inject)
        runner.ctx = RemoteContext(
            runner,
            args.entry,
            init.get("title") or found.title,
            config,
            inject,
            init.get("data_dir") or "./data",
        )
        await found.apply(runner.ctx)
        runner._declared = True
        serving = runner.exporting
        if serving:
            await runner.start_serving()
    except Exception as exc:  # noqa: BLE001 -- 启动失败报给宿主，由内核标 FAILED
        traceback.print_exc()
        with contextlib.suppress(Exception):
            await session.failed(error_type=type(exc).__name__, error_message=str(exc))
        return 1
    await session.ready(title=found.title, serving=serving, **runner.declarations)
    watcher = loop.create_task(_watch_parent(stop))
    await stop.wait()
    watcher.cancel()
    await runner.ctx.dispose()
    await runner.stop_serving()
    await runner.host.aclose()
    return 0


async def _watch_parent(stop: asyncio.Event) -> None:
    """宿主没了就收工（Linux 另有内核的父进程退出信号；macOS 开发时靠这里）。"""
    parent = os.getppid()
    while os.getppid() == parent:
        await asyncio.sleep(1.0)
    stop.set()


def describe(args: argparse.Namespace) -> int:
    from movieclaw_sdk.config_schema import describe_config

    """只读出插件的声明（宿主据此构造内核条目），不运行它。"""
    found = _find_plugin(args.module, args.entry)
    _PROTOCOL_OUT.write(
        encode(
            {
                "type": "describe",
                "title": found.title,
                "inject": [key.name for key in found.inject],
                "permissions": list(found.permissions),
                # 参数的界面描述（JSON Schema 子集）；主进程不导入插件代码，只能由这里报上去
                "config": describe_config(found.config),
            }
        )
    )
    return 0


def validate_config(args: argparse.Namespace) -> int:
    """用插件自己的配置模型校验一份配置（宿主保存界面设置前调用），输出 pydantic 的错误列表。"""
    import json

    from pydantic import ValidationError

    found = _find_plugin(args.module, args.entry)
    config = json.loads(sys.stdin.read() or "{}")
    errors: list[dict[str, Any]] = []
    if found.config is not None:
        try:
            found.config.model_validate(config)
        except ValidationError as exc:
            errors = json.loads(exc.json(include_url=False, include_input=False))
    _PROTOCOL_OUT.write(encode({"type": "validate", "errors": errors}))
    return 0


_PROTOCOL_OUT: Any = None


def _die_with_parent() -> None:
    """宿主进程没了就跟着退出（Linux）：宿主被强杀、容器又没重启时不留孤儿进程。

    标准输入关闭也会让主循环退出，但插件若卡在不让出的计算里就读不到了，所以再加一道内核信号。
    """
    if not sys.platform.startswith("linux"):
        return
    import ctypes
    import signal

    with contextlib.suppress(OSError, AttributeError):
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
    if os.getppid() == 1:  # 设置之前宿主就已经没了
        os._exit(0)


def _drop_privileges(uid: int | None, gid: int | None) -> None:
    """切换到非特权用户、清空附加组；做不到就直接退出，绝不以 root 跑插件代码。"""
    if uid is None:
        return
    gid = uid if gid is None else gid
    try:
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
    except OSError as exc:
        print(f"无法切换到用户 {uid}：{exc}", file=sys.stderr)
        os._exit(78)
    if os.getuid() != uid or os.geteuid() != uid or os.getgid() != gid:
        print(f"切换用户后核对失败（uid={os.getuid()}）", file=sys.stderr)
        os._exit(78)


def _limit_resources() -> None:
    """插件进程给自己加的限制（只能往下调）：文件数、不写 core、让出 CPU。"""
    with contextlib.suppress(ImportError, ValueError, OSError):
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        want = 1024 if hard == resource.RLIM_INFINITY else min(1024, hard)
        if soft == resource.RLIM_INFINITY or soft > want:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, want))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with contextlib.suppress(OSError, AttributeError):
        os.nice(10)


def main(argv: list[str] | None = None) -> int:
    global _PROTOCOL_OUT
    parser = argparse.ArgumentParser(description="MovieClaw 进程外插件运行器")
    parser.add_argument("--path", required=True, help="插件代码所在目录（加入 sys.path）")
    parser.add_argument("--module", required=True)
    parser.add_argument("--entry", required=True, help="条目 id（@plugin 的名字）")
    parser.add_argument("--describe", action="store_true", help="只输出插件声明后退出")
    parser.add_argument(
        "--validate", action="store_true", help="用插件的配置模型校验标准输入里的配置后退出"
    )
    parser.add_argument("--fd-socket", type=int, default=None, help="宿主递文件描述符用的套接字")
    parser.add_argument("--listen-fd", type=int, default=None, help="宿主绑定好的路由监听套接字")
    parser.add_argument("--uid", type=int, default=None, help="降权到这个用户（宿主是 root 时）")
    parser.add_argument("--gid", type=int, default=None)
    parser.add_argument("--deps", default=None, help="插件包的第三方依赖目录（追加到导入路径最后）")
    args = parser.parse_args(argv)
    # 先降权（导入任何插件代码之前），再设「父进程退出即退出」：内核在 uid 变化时会清掉后者
    _drop_privileges(args.uid, args.gid)
    _die_with_parent()
    _limit_resources()
    # 标准输出只留给协议：插件的 print 改到标准错误
    _PROTOCOL_OUT = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    sys.stdout = sys.stderr
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")
    sys.path.insert(0, args.path)
    # 插件包随包携带的依赖（docs/design/plugin-phase3.md §2）
    vendor = Path(args.path) / "vendor"
    if vendor.is_dir():
        sys.path.insert(1, str(vendor))
    # 批准安装的第三方依赖（plugin-dependencies.md §4）：直接追加到最后、不经 site.addsitedir，
    # 包里的 .pth 不执行；主程序自己的包永远优先
    if args.deps:
        sys.path.append(args.deps)
    if args.describe:
        return describe(args)
    if args.validate:
        return validate_config(args)
    # 引导信息：宿主写一行就关掉 stdin（令牌不放环境变量，同一用户的插件能读彼此的 environ）
    init = json.loads(sys.stdin.readline() or "{}")
    return asyncio.run(run(args, init))


if __name__ == "__main__":
    sys.exit(main())
