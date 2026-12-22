"""进程外运行器（docs/design/plugin-phase3.md §4，C2）。

真实应用 + ``plugins.yaml`` 里 ``runtime: process`` 的本地插件：插件代码只在子进程里导入；钩子经代理
跨进程调用，``next()`` 带改过的载荷也成立；子进程被杀 → 钩子立刻走默认实现、自动重启后恢复；
卸载不留进程；子进程拿不到主进程的敏感环境变量。
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import textwrap
import time

import pytest
from fastapi.testclient import TestClient

from movieclaw_api import hooks
from movieclaw_api.core.config import get_settings
from movieclaw_api.plugins.local import PACKAGE
from movieclaw_api.services import durable_events, plugin_runtime
from movieclaw_api.services.plugin_isolation import isolation

PLUGIN = """
import os

from pydantic import BaseModel

from movieclaw_api import hooks
from movieclaw_sdk import plugin


class Config(BaseModel):
    groups: list[str] = []


@plugin("acme.blocklist", title="发布组黑名单", config=Config)
async def apply(ctx) -> None:
    blocked = set(ctx.config.groups)

    async def drop_groups(batch, next_):
        result = await next_()
        mine = tuple(
            hooks.Rejection(
                key=c.key, reason_code="group", reason_text=f"屏蔽发布组 {c.release_group}"
            )
            for c in batch.candidates
            if c.release_group in blocked
        )
        return hooks.FilterResult(rejected=result.rejected + mine)

    async def more_keywords(payload, next_):
        # 改了载荷再交给下游：下游看到的是改过的
        return await next_(payload.model_copy(update={"keywords": (*payload.keywords, "国语")}))

    def pick(query):
        if query.media_kind == "tv":
            reason = f"剧集走 7 号（pid {os.getpid()}）"
            return hooks.DownloaderChoice(downloader_id=7, reason=reason)
        return None

    ctx.on(hooks.CANDIDATES_FILTER, drop_groups, id="groups")
    ctx.on(hooks.SEARCH_KEYWORDS, more_keywords, id="keywords")
    ctx.on(hooks.DOWNLOADER_SELECT, pick, id="downloader")
    print("blocklist ready", "MASTER_KEY" in os.environ, "DATABASE_URL" in os.environ)
"""


DRIVE_PLUGIN = """
from movieclaw_sdk import plugin
from movieclaw_sdk import drives as dv


class Backend(dv.DriveBackend):
    type = "path-cache-test"
    title = "Path cache test"

    def __init__(self, cache):
        self.cache = cache

    async def list_tree(self, account, dir_id):
        cids = {dir_id}
        paths = await self.cache.get(account=account.user_id, cids=cids)
        chain = paths.get(dir_id)
        if chain is None:
            await self.cache.put(account=account.user_id, paths={dir_id: ((dir_id, "片名"),)})
            return dv.RemoteTree()
        return dv.RemoteTree(path=tuple(
            dv.RemoteDir(remote_id=cid, name=name) for cid, name in chain
        ))

    async def changes(self, account, cursor):
        await self.cache.invalidate(account=account.user_id, cids={cursor})
        return dv.ChangePage(cursor=cursor)


@plugin("acme.drive-test", title="Drive test", inject=(dv.DRIVE_PATH_CACHE,))
async def apply(ctx):
    cache = ctx.use(dv.DRIVE_PATH_CACHE).scoped(ctx)
    ctx.contribute(dv.DRIVE_BACKENDS, "test", Backend(cache))
"""


@pytest.fixture
def app_client(tmp_path, monkeypatch, request):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'proc.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SITE_CONFIGS_DIR", str(tmp_path / "site-configs"))
    monkeypatch.setenv("MOVIECLAW_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("MASTER_KEY", "must-not-leak")
    monkeypatch.setattr(plugin_runtime, "BACKOFF_MAX", 0.2)
    get_settings.cache_clear()
    durable_events.reset_state()
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "blocklist.py").write_text(PLUGIN, encoding="utf-8")
    (tmp_path / "plugins.yaml").write_text(
        textwrap.dedent(
            """
            - id: acme.blocklist
              local: true
              runtime: process
              config: { groups: [BAD] }
            """
        ),
        encoding="utf-8",
    )
    if getattr(request, "param", None) in {"drive", "drive-unwritable"}:
        (tmp_path / "plugins" / "drive_test.py").write_text(DRIVE_PLUGIN, encoding="utf-8")
        with (tmp_path / "plugins.yaml").open("a", encoding="utf-8") as stream:
            stream.write("- id: acme.drive-test\n  local: true\n  runtime: process\n")
    if getattr(request, "param", None) == "drive-unwritable":
        cache_dir = tmp_path / "plugins/data/acme.drive-test/drive-path-cache"
        cache_dir.parent.mkdir(parents=True)
        # An occupied path fails consistently, including when CI runs as root.
        cache_dir.touch()
    from movieclaw_api.app import create_app

    app = create_app()
    with TestClient(app) as client:
        yield app, client
    durable_events.reset_state()
    get_settings.cache_clear()


def media() -> hooks.MediaBrief:
    return hooks.MediaBrief(id=1, kind="tv", title="测试剧集")


def candidate(key: str, group: str) -> hooks.CandidateView:
    site, torrent = key.split("/")
    return hooks.CandidateView(
        key=key, site_id=site, torrent_id=torrent, title=f"Show S01 {group}", release_group=group
    )


def run_hooks(client) -> tuple[hooks.FilterResult, tuple, hooks.DownloaderChoice | None]:
    batch = hooks.CandidateBatch(
        media=media(),
        subscription_id=1,
        selection_mode="best",
        purpose="wanted",
        candidates=(candidate("s/1", "GOOD"), candidate("s/2", "BAD")),
    )
    keywords = hooks.Keywords(
        media=media(), subscription_id=1, purpose="wanted", keywords=("测试",)
    )

    async def scenario():
        filtered = await hooks.waterfall(
            hooks.CANDIDATES_FILTER, batch, terminal=lambda b: hooks.FilterResult()
        )
        # 终点收到的是插件改过的载荷
        searched = await hooks.waterfall(
            hooks.SEARCH_KEYWORDS, keywords, terminal=lambda k: k.keywords
        )
        chosen = await hooks.bail(
            hooks.DOWNLOADER_SELECT, hooks.DownloaderQuery(title="测试剧集", media_kind="tv")
        )
        return filtered, searched, chosen

    return client.portal.call(scenario)


def wait_for(predicate, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("等待超时")


def test_process_plugin_runs_hooks_out_of_process_and_survives_a_crash(app_client, caplog):
    app, client = app_client
    fiber = app.state.kernel.fiber("acme.blocklist")
    assert fiber.state.value == "active", fiber.error
    # 插件代码只在子进程里导入
    assert not [m for m in sys.modules if m.startswith(PACKAGE) or m == "blocklist"]
    session = plugin_runtime.sessions["acme.blocklist"]
    pid = session.pid
    assert pid != os.getpid()

    filtered, searched, chosen = run_hooks(client)
    assert [r.key for r in filtered.rejected] == ["s/2"]
    assert filtered.rejected[0].reason_text == "屏蔽发布组 BAD"
    assert searched == ("测试", "国语")
    assert chosen is not None and chosen.downloader_id == 7
    assert f"pid {pid}" in chosen.reason
    # 子进程的 print 进了宿主日志；敏感环境变量没有传过去
    logged = [r.getMessage() for r in (*caplog.get_records("setup"), *caplog.records)]
    assert any("blocklist ready False False" in line for line in logged)

    # 杀掉子进程：钩子立刻走默认实现（不卡住决策），随后自动重启恢复
    os.kill(pid, 9)
    wait_for(lambda: not session.online)
    filtered, searched, chosen = run_hooks(client)
    assert filtered.rejected == () and searched == ("测试",) and chosen is None
    wait_for(lambda: session.online and session.pid != pid)
    filtered, _, chosen = run_hooks(client)
    assert [r.key for r in filtered.rejected] == ["s/2"]
    assert chosen is not None and f"pid {session.pid}" in chosen.reason

    # 卸载：进程退出、代理撤销，钩子回到默认
    last_pid = session.pid
    client.portal.call(app.state.kernel.unmount, "acme.blocklist")
    assert "acme.blocklist" not in plugin_runtime.sessions
    with pytest.raises(ProcessLookupError):
        os.kill(last_pid, 0)
    assert not hooks.active(hooks.CANDIDATES_FILTER)


def test_process_plugin_startup_failure_marks_the_entry_failed(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'bad.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SITE_CONFIGS_DIR", str(tmp_path / "site-configs"))
    monkeypatch.setenv("MOVIECLAW_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    durable_events.reset_state()
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "broken.py").write_text(
        textwrap.dedent(
            """
            from movieclaw_sdk import plugin

            @plugin("acme.broken", title="起不来")
            async def apply(ctx) -> None:
                raise RuntimeError("缺少配置 token")
            """
        ),
        encoding="utf-8",
    )
    (tmp_path / "plugins.yaml").write_text(
        "- id: acme.broken\n  local: true\n  runtime: process\n", encoding="utf-8"
    )
    from movieclaw_api.app import create_app

    app = create_app()
    try:
        with TestClient(app):
            fiber = app.state.kernel.fiber("acme.broken")
            assert fiber.state.value == "failed"
            assert "缺少配置 token" in fiber.error
            assert "acme.broken" not in plugin_runtime.sessions
    finally:
        durable_events.reset_state()
        get_settings.cache_clear()


QUIET_PLUGIN = """
import asyncio

from movieclaw_api.plugins.keys import PLUGIN_DATA
from movieclaw_sdk import plugin


@plugin("acme.quiet", title="只跑后台任务", inject=(PLUGIN_DATA,))
async def apply(ctx) -> None:
    store = ctx.use(PLUGIN_DATA).scoped(ctx)

    async def tick() -> None:
        while True:
            await asyncio.sleep(60)

    async def farewell() -> None:
        # 释放时还能经网关调宿主服务
        await store.set("disposed", True)

    ctx.task(tick(), name="tick")
    ctx.effect(farewell, label="farewell")
"""


def test_plugins_without_exports_do_not_serve_and_dispose_on_sigterm(tmp_path, monkeypatch):
    """没有导出的插件不起服务；卸载是 SIGTERM，插件的清理照常执行（plugin-ipc-http.md §4.1）。"""
    from sqlmodel import select

    from movieclaw_db.engine import get_database
    from movieclaw_db.models import PluginData

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'quiet.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SITE_CONFIGS_DIR", str(tmp_path / "site-configs"))
    monkeypatch.setenv("MOVIECLAW_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    durable_events.reset_state()
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "acme_quiet.py").write_text(QUIET_PLUGIN, encoding="utf-8")
    (tmp_path / "plugins.yaml").write_text(
        "- id: acme.quiet\n  local: true\n  module: acme_quiet\n  runtime: process\n",
        encoding="utf-8",
    )
    from movieclaw_api.app import create_app

    app = create_app()

    async def disposed() -> list:
        async with get_database().session() as session:
            rows = await session.execute(
                select(PluginData).where(PluginData.entry_id == "acme.quiet")
            )
            return [(row.key, row.value) for row in rows.scalars()]

    try:
        with TestClient(app) as client:
            assert app.state.kernel.fiber("acme.quiet").state.value == "active"
            session = plugin_runtime.sessions["acme.quiet"]
            assert session.online and not session.serving
            proc = session._proc
            client.portal.call(app.state.kernel.unmount, "acme.quiet")
            assert proc.returncode == 0  # 体面退出，不是被强杀
            assert client.portal.call(disposed) == [("disposed", True)]
    finally:
        durable_events.reset_state()
        get_settings.cache_clear()


def test_crash_loop_stops_restarting_and_reports(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'loop.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SITE_CONFIGS_DIR", str(tmp_path / "site-configs"))
    monkeypatch.setenv("MOVIECLAW_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setattr(plugin_runtime, "BACKOFF_MAX", 0.05)
    get_settings.cache_clear()
    durable_events.reset_state()
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "flaky.py").write_text(
        textwrap.dedent(
            """
            import asyncio
            import os

            from movieclaw_sdk import plugin

            @plugin("acme.flaky", title="一跑就崩")
            async def apply(ctx) -> None:
                async def die() -> None:
                    await asyncio.sleep(0.05)
                    os._exit(3)

                ctx.task(die(), name="die")
            """
        ),
        encoding="utf-8",
    )
    (tmp_path / "plugins.yaml").write_text(
        "- id: acme.flaky\n  local: true\n  runtime: process\n", encoding="utf-8"
    )
    from movieclaw_api.app import create_app

    app = create_app()
    try:
        with TestClient(app):
            fiber = app.state.kernel.fiber("acme.flaky")
            assert fiber.state.value == "active"
            session = plugin_runtime.sessions["acme.flaky"]
            wait_for(lambda: fiber.stats.last_error is not None, timeout=30)
            assert "已停止重启" in fiber.stats.last_error
            assert not session.online
            pid = session.pid
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
    finally:
        durable_events.reset_state()
        get_settings.cache_clear()


JOBS_PLUGIN = """
import os
from pathlib import Path

from movieclaw_api.pipeline import INGEST_STEPS, IngestStep
from movieclaw_api.plugins.keys import SITE_DATA_PACKS
from movieclaw_api.services.jobs import JOB_HANDLERS, JobBlocked, RegisteredJobHandler
from movieclaw_sdk import plugin


@plugin("acme.jobs", title="任务插件")
async def apply(ctx) -> None:
    async def echo(context, data):
        await context.update_progress(
            mode="determinate", phase="work", message="做了一半", current=1, total=2
        )
        if data.get("block"):
            raise JobBlocked(
                "缺少网盘凭据",
                actions=[{"type": "open_settings", "label": "去配置", "target": "app"}],
            )
        return {"echo": data["value"], "pid": os.getpid(), "job": context.job_id}

    ctx.contribute(JOB_HANDLERS, "echo", RegisteredJobHandler(echo, frozenset({1})))
    step = IngestStep(job_type=f"{ctx.entry_id}:echo", title="上传")
    ctx.contribute(INGEST_STEPS, "upload", step)
    ctx.contribute(SITE_DATA_PACKS, "sites", Path(__file__).parent / "acme_sites")
"""


def test_process_plugin_contributes_job_handlers_steps_and_site_packs(tmp_path, monkeypatch):
    from sqlmodel import select

    from movieclaw_api import pipeline
    from movieclaw_api.services import jobs
    from movieclaw_db.engine import get_database
    from movieclaw_db.models import Job, JobEvent, JobStatus
    from movieclaw_tracker import get_site_config, load_all_sites
    from movieclaw_tracker.exceptions import SiteNotFoundError

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'jobs.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SITE_CONFIGS_DIR", str(tmp_path / "site-configs"))
    monkeypatch.setenv("MOVIECLAW_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    durable_events.reset_state()
    plugins = tmp_path / "plugins"
    (plugins / "acme_sites").mkdir(parents=True)
    (plugins / "acme_jobs.py").write_text(JOBS_PLUGIN, encoding="utf-8")
    (plugins / "acme_sites" / "acmept.yaml").write_text(
        "site_id: acmept\ndisplay_name: Acme PT\nbase_url: https://acme.example\n"
        "framework: nexusphp\ncategories:\n  movie: [401]\n",
        encoding="utf-8",
    )
    (tmp_path / "plugins.yaml").write_text(
        "- id: acme.jobs\n  local: true\n  module: acme_jobs\n  runtime: process\n",
        encoding="utf-8",
    )
    from movieclaw_api.app import create_app

    app = create_app()

    async def enqueue(data: dict) -> str:
        async with get_database().session() as session:
            created = await jobs.create_job(session, job_type="acme.jobs:echo", input_data=data)
            return created.job.id

    async def load(job_id: str) -> Job:
        async with get_database().session() as session:
            return (await session.execute(select(Job).where(Job.id == job_id))).scalar_one()

    async def events_of(job_id: str) -> list:
        async with get_database().session() as session:
            rows = await session.execute(select(JobEvent).where(JobEvent.job_id == job_id))
            return [row.payload for row in rows.scalars()]

    def finished(client, job_id: str) -> Job:
        done = (JobStatus.SUCCEEDED, JobStatus.BLOCKED, JobStatus.FAILED)
        wait_for(lambda: client.portal.call(load, job_id).status in done, timeout=30)
        return client.portal.call(load, job_id)

    try:
        with TestClient(app) as client:
            fiber = app.state.kernel.fiber("acme.jobs")
            assert fiber.state.value == "active", fiber.error
            assert fiber.plugin.title == "任务插件（独立进程）"
            # 纯数据项原样贡献（第三方 id 带插件前缀）
            [step] = pipeline.steps_for(pipeline.INGEST_STAGED, "tv")
            assert step.job_type == "acme.jobs:echo"
            assert get_site_config("acmept").display_name == "Acme PT"

            # 任务在子进程里执行：结果、进度经协议回到宿主
            ok = finished(client, client.portal.call(enqueue, {"value": 42}))
            assert ok.status == JobStatus.SUCCEEDED, ok.error
            assert ok.result["echo"] == 42 and ok.result["job"] == ok.id
            assert ok.result["pid"] == plugin_runtime.sessions["acme.jobs"].pid != os.getpid()
            assert "做了一半" in json.dumps(
                client.portal.call(events_of, ok.id), ensure_ascii=False
            )

            # 控制异常原样还原：阻塞、带「去配置」动作
            blocked = finished(client, client.portal.call(enqueue, {"value": 1, "block": True}))
            assert blocked.status == JobStatus.BLOCKED
            assert blocked.error["message"] == "缺少网盘凭据"
            assert blocked.error["actions"] == [
                {"type": "open_settings", "label": "去配置", "target": "app"}
            ]

            # 卸载：贡献全部撤销
            client.portal.call(app.state.kernel.unmount, "acme.jobs")
            assert pipeline.steps_for(pipeline.INGEST_STAGED, "tv") == []
            assert jobs.resolve_job_handler("acme.jobs:echo") is None
            with pytest.raises(SiteNotFoundError):
                get_site_config("acmept")
    finally:
        durable_events.reset_state()
        get_settings.cache_clear()
        load_all_sites()


ROUTES_PLUGIN = """
import os
from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from movieclaw_api.plugins.keys import PLUGIN_ROUTES
from movieclaw_sdk import plugin


class Settings(BaseModel):
    place: str | None = Field(default=None, description="默认地点")


@plugin("acme.web", title="插件接口", inject=(PLUGIN_ROUTES,))
async def apply(ctx) -> None:
    routes = ctx.use(PLUGIN_ROUTES)
    admin = APIRouter()

    @admin.post("/echo/{n}", operation_id="plugins.acme.web.echo")
    async def echo(n: int, body: dict) -> dict:
        return {"n": n, "body": body, "pid": os.getpid()}

    @admin.get("/locale", operation_id="plugins.acme.web.locale")
    async def locale(request: Request) -> dict:
        return {"locale": ctx.locale, "header": request.headers.get("accept-language")}

    @admin.get("/headers", operation_id="plugins.acme.web.headers")
    async def headers(request: Request) -> list[str]:
        return sorted(request.headers.keys())

    @admin.get("/weather", operation_id="plugins.acme.web.weather")
    async def weather(
        place: Annotated[str | None, Query(description="地点")] = None, days: int = 3
    ) -> dict:
        return {"place": place, "days": days}

    @admin.post("/settings", operation_id="plugins.acme.web.settings")
    async def settings(body: Settings) -> dict:
        return body.model_dump()

    public = APIRouter()

    @public.get("/blob", operation_id="plugins.acme.web.blob")
    async def blob() -> dict:
        return {"pid": os.getpid()}

    routes.mount(ctx, admin, zone="admin")
    routes.mount(ctx, public, zone="public")
"""


def test_process_plugin_routes_are_proxied_with_host_auth(tmp_path, monkeypatch) -> None:
    from movieclaw_api.api.deps import require_login
    from movieclaw_api.services.auth import Principal

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'web.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SITE_CONFIGS_DIR", str(tmp_path / "site-configs"))
    monkeypatch.setenv("MOVIECLAW_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setattr(plugin_runtime, "BACKOFF_MAX", 0.2)
    get_settings.cache_clear()
    durable_events.reset_state()
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "acme_web.py").write_text(ROUTES_PLUGIN, encoding="utf-8")
    (tmp_path / "plugins.yaml").write_text(
        "- id: acme.web\n  local: true\n  module: acme_web\n  runtime: process\n",
        encoding="utf-8",
    )
    from movieclaw_api.app import create_app

    app = create_app()
    try:
        with TestClient(app) as client:
            assert app.state.kernel.fiber("acme.web").state.value == "active"
            session = plugin_runtime.sessions["acme.web"]
            # 管理员区：宿主注入鉴权，未登录 401；登录后请求体、路径参数原样到插件进程
            assert client.post("/api/v1/plugins/acme.web/echo/3", json={"a": 1}).status_code == 401
            admin = Principal(kind="admin", name="t")
            app.dependency_overrides[require_login] = lambda: admin
            reply = client.post("/api/v1/plugins/acme.web/echo/3", json={"a": 1})
            assert reply.status_code == 200, reply.text
            assert reply.json() == {"n": 3, "body": {"a": 1}, "pid": session.pid}
            # 用户的登录凭据不转给插件进程（宿主已验过身份）；别的请求头照常
            seen = client.get(
                "/api/v1/plugins/acme.web/headers",
                headers={
                    "Authorization": "Bearer mcp_secret",
                    "Cookie": "movieclaw_session=secret",
                    "X-Trace": "1",
                },
            ).json()
            assert "authorization" not in seen and "cookie" not in seen
            assert "x-trace" in seen
            for language in ("en", "zh-Hans", "en"):
                response = client.get(
                    "/api/v1/plugins/acme.web/locale",
                    headers={
                        "Accept-Language": language,
                    },
                )
                assert response.json() == {"locale": language, "header": language}
            # The normalized cookie selection takes precedence over the raw language header.
            response = client.get(
                "/api/v1/plugins/acme.web/locale",
                headers={
                    "Cookie": "mc_locale=en",
                    "Accept-Language": "zh-CN",
                },
            )
            assert response.json() == {"locale": "en", "header": "en"}
            # 路由套接字由宿主绑定：文件 0600、目录 0700，别的插件进程连不上也删不掉
            assert stat.S_IMODE(os.stat(session.socket).st_mode) == 0o600
            assert stat.S_IMODE(os.stat(os.path.dirname(session.socket)).st_mode) == 0o700
            if isolation().enabled:
                assert other_uid_cannot_connect(session.socket, isolation().uid)
            # 反代复用连接池：不再每个请求新建客户端
            pooled = session.http()
            for _ in range(3):
                assert client.post("/api/v1/plugins/acme.web/echo/1", json={}).status_code == 200
            assert session.http() is pooled
            assert client.get(
                "/api/v1/plugins/acme.web/weather", params={"place": "杭州", "days": 5}
            ).json() == {"place": "杭州", "days": 5}
            # 端点的参数与请求体定义进了宿主的接口目录：mclaw 据此生成选项，AI 助手才传得了参
            paths = app.openapi()["paths"]
            params = {
                p["name"]: p for p in paths["/api/v1/plugins/acme.web/weather"]["get"]["parameters"]
            }
            assert params["place"]["in"] == "query" and params["place"]["description"] == "地点"
            assert params["days"]["schema"]["default"] == 3
            body = paths["/api/v1/plugins/acme.web/settings"]["post"]["requestBody"]
            schema = body["content"]["application/json"]["schema"]
            assert "$ref" not in json.dumps(schema)  # 插件的模型不在宿主的 components 里，必须内联
            assert schema["properties"]["place"]["description"] == "默认地点"
            app.dependency_overrides.clear()
            # 公开区：没签名 404（验签在宿主；签名链接的完整流程见网盘示例的进程外用例）
            assert client.get("/api/v1/plugins/acme.web/blob").status_code == 404
            # 进程挂了：代理返回 503，重启后恢复
            pid = session.pid
            os.kill(pid, 9)
            wait_for(lambda: not session.online)
            app.dependency_overrides[require_login] = lambda: admin
            assert client.post("/api/v1/plugins/acme.web/echo/1", json={}).status_code == 503
            wait_for(lambda: session.online and session.pid != pid)
            assert client.post("/api/v1/plugins/acme.web/echo/1", json={}).json()["pid"] == (
                session.pid
            )
            assert session.http() is not pooled  # 连到旧进程的连接随重启丢弃
    finally:
        durable_events.reset_state()
        get_settings.cache_clear()


def other_uid_cannot_connect(path: str, uid: int) -> bool:
    """以插件进程的用户身份连路由套接字：应当被内核拒绝（宿主以 root 运行、开启隔离时）。"""
    probe = textwrap.dedent(
        f"""
        import os, socket, sys
        os.setgroups([]); os.setgid({uid}); os.setuid({uid})
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect({path!r})
        except PermissionError:
            sys.exit(0)
        sys.exit(1)
        """
    )
    return subprocess.run([sys.executable, "-c", probe], check=False).returncode == 0


def test_diagnostics_tell_process_plugins_apart(app_client) -> None:
    from movieclaw_api.api.deps import require_admin, require_login
    from movieclaw_api.services.auth import Principal

    app, client = app_client
    admin = Principal(kind="admin", name="t")
    app.dependency_overrides[require_admin] = lambda: admin
    app.dependency_overrides[require_login] = lambda: admin
    plugins = {p["id"]: p for p in client.get("/api/v1/app/plugins").json()["data"]["plugins"]}
    assert plugins["acme.blocklist"]["runtime"] == "process"
    assert plugins["acme.blocklist"]["title"] == "发布组黑名单（独立进程）"
    assert plugins["core.database"]["runtime"] == "inline"


@pytest.mark.parametrize("app_client", ["drive"], indirect=True)
def test_drive_path_cache_cross_process(app_client, tmp_path):
    from movieclaw_api.services.drives.registry import backend
    from movieclaw_sdk import drives as dv

    _, client = app_client

    async def list_path():
        return (await backend("path-cache-test").list_tree(account, "42")).path

    async def invalidate():
        await backend("path-cache-test").changes(account, "42")

    account = dv.DriveAccount(user_id="test-user")
    assert client.portal.call(list_path) == ()
    expected = (dv.RemoteDir(remote_id="42", name="片名"),)
    assert client.portal.call(list_path) == expected

    session = plugin_runtime.sessions["acme.drive-test"]
    pid = session.pid
    os.kill(pid, 9)
    wait_for(lambda: session.online and session.pid != pid)
    assert client.portal.call(list_path) == expected

    client.portal.call(invalidate)
    assert client.portal.call(list_path) == ()
    assert (
        tmp_path / "plugins/data/acme.drive-test/drive-path-cache/directory-paths.sqlite3"
    ).is_file()


@pytest.mark.parametrize("app_client", ["drive-unwritable"], indirect=True)
def test_drive_path_cache_unwritable_directory_keeps_plugin_running(app_client, caplog):
    from movieclaw_api.services.drives.registry import backend
    from movieclaw_sdk import drives as dv

    _, client = app_client

    async def exercise():
        drive = backend("path-cache-test")
        account = dv.DriveAccount(user_id="test-user")
        assert (await drive.list_tree(account, "42")).path == ()
        assert (await drive.list_tree(account, "42")).path == ()
        await drive.changes(account, "42")

    client.portal.call(exercise)
    assert sum("Disabling drive path cache" in record.message for record in caplog.records) == 1
    assert plugin_runtime.sessions["acme.drive-test"].online
