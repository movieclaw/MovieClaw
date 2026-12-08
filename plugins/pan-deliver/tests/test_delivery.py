"""从 inline 入口和管理员 HTTP 路由跑完整投递 Job，115 与扫描服务均在本机模拟。"""

import importlib
import tomllib
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs
from xml.etree.ElementTree import fromstring

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from PIL import Image

from movieclaw_api.api.deps import require_admin
from movieclaw_api.plugins import packages
from movieclaw_api.plugins.keys import PLUGIN_ROUTES
from movieclaw_api.services import jobs as job_service, plugin_routes
from movieclaw_api.services.plugin_jobs import PluginJobsService
from movieclaw_db import engine
from movieclaw_db.models.job import Job as JobRow, JobEvent, JobResource
from movieclaw_kernel import Registry
from sqlalchemy import select
from sqlmodel import SQLModel
from movieclaw_sdk.events import PLUGIN_EVENTS
from movieclaw_sdk.jobs import JOB_HANDLERS, PLUGIN_JOBS, JobCancelled, JobFailed, JobRetry
from movieclaw_sdk.ops import HOST_OPS, OpsError

ROOT = Path(__file__).resolve().parents[1]
URL = "/api/v1/plugins/pan-deliver/deliveries"
BTIH = "A" * 40
MAGNET = f"magnet:?xt=urn:btih:{BTIH}"
ED2K = f"ed2k://|file|旅程.mkv|8192|{'b' * 32}|/"
NOTE = {"link": MAGNET, "title": "旅程", "directory_name": "旅程 2024", "tmdb_id": 123}


class Job:
    job_id = "job-1"

    def __init__(self):
        self.progress = {}

    async def current_progress(self):
        return self.progress

    async def update_progress(self, **fields):
        self.progress = fields

    async def raise_if_cancelled(self):
        pass


class Fake115:
    def __init__(self, *, finish=True, show_files=True):
        self.offline_error = False
        self.finish = finish
        self.show_files = show_files
        self.events = []
        self.polls = 0
        self.link = ""
        self.upload_error = False
        self.cleanup_error = False
        self.recycle_responses = []
        self.move_response_lost = False
        self.wrapper_delete_error = False
        self.lift_move_response_lost = False
        self.lift_move_failure = False
        self.cloud_root = "10"
        self.libraries = None
        self.scan_ids = []
        self.ancestors = {"11": ["0", "10", "11"]}
        self.path_names = {}
        self.task_lists_key = "tasks"
        self.first_library_view = None
        self.wrapper_name = "下载包装"
        self.video_name = "旅程.mkv"
        self.expected_add_dir_id = "20"
        self.last_add_dir_id = "20"
        self._next_cid = 200
        self.task_info_hash = None
        #: 测试可直接给出落地后的完整目录树（父 cid -> 条目），覆盖多层结构。
        self.landing = None
        self.tree = {cid: [] for cid in ("0", "10", "11", "20", "31", "40", "41", "50", "51")}
        self.uploads = {}
        self.nfo_roots = {}
        self.poster_size = None

    @staticmethod
    def folder(cid, name):
        return {"cid": cid, "n": name}

    @staticmethod
    def file(fid, name, *, size=8192, sha1=""):
        entry = {"fid": fid, "n": name, "s": size}
        if sha1:
            entry["sha"] = sha1
        return entry

    def request(self, request):
        params = request.url.params
        body = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        path = request.url.path
        if request.url.host == "img.example":
            self.events.append("poster_download")
            output = BytesIO()
            Image.new("RGB", (600, 400)).save(output, "PNG")
            return httpx.Response(200, content=output.getvalue())
        assert request.headers["cookie"] == "UID=123_A; CID=c; SEID=s; KID=k"
        if params.get("ac") == "add_task_url":
            self.link = params["url"]
            self.last_add_dir_id = params["wp_path_id"]
            if self.expected_add_dir_id is not None:
                assert params["wp_path_id"] == self.expected_add_dir_id
            self.events.append("submit")
            return httpx.Response(200, json={"state": True})
        if params.get("ac") == "task_lists":
            self.polls += 1
            self.events.append(f"poll:{self.polls}")
            if self.finish and self.show_files and self.polls == 4:
                if self.landing is not None:
                    for parent, entries in self.landing.items():
                        target_parent = self.last_add_dir_id if parent == "*" else parent
                        self.tree[target_parent] = list(entries)
                else:
                    self.tree["20"] = [self.folder("31", self.wrapper_name)]
                    self.tree["31"] = [
                        self.file("32", self.video_name),
                        self.file("33", "社区·最新情报.mp4"),
                        self.file("34", self.video_name.rsplit(".", 1)[0] + ".nfo"),
                    ]
            info_hash = self.task_info_hash or ("C" * 40 if self.link == ED2K else BTIH)
            task = {
                "info_hash": info_hash,
                "name": "旅程.mkv", "size": 8192,
                "status": -1 if self.offline_error else (2 if self.finish and self.polls >= 3 else 1),
            }
            return httpx.Response(200, json={"state": True, "pagecount": 1, self.task_lists_key: [task]})
        if path == "/files":
            entries = self.tree.get(params["cid"], [])
            cid = params["cid"]
            ancestry = self.ancestors.get(cid, ["0", cid] if cid != "0" else ["0"])
            path_items = [
                {"cid": x, **({"name": self.path_names[x]} if x in self.path_names else {})}
                for x in ancestry
            ]
            return httpx.Response(200, json={
                "state": True, "data": entries, "count": len(entries), "path": path_items,
            })
        if path == "/files/add":
            parent = body["pid"]
            cname = body["cname"]
            entries = self.tree.setdefault(parent, [])
            if any(item.get("n") == cname for item in entries):
                return httpx.Response(200, json={"state": False, "message": "已存在"})
            if parent == "0" and cname in {"_pan-deliver-staging", "_pan-deliver-ads"}:
                cid = {"_pan-deliver-staging": "50", "_pan-deliver-ads": "40"}[cname]
            elif parent == "50" and cname == "job-1":
                cid = "51"
            elif parent == "51" and not entries:
                cid = "20"
            elif parent == "40" and not entries:
                cid = "41"
            else:
                self._next_cid += 1
                cid = str(self._next_cid)
            self.tree.setdefault(cid, [])
            entry = self.folder(cid, cname)
            entries.append(entry)
            return httpx.Response(200, json={"state": True, "cid": cid})
        if path == "/files/move":
            fids = [value for key, value in body.items() if key.startswith("fid[")]
            if body["pid"] == "20" and self.lift_move_failure:
                self.lift_move_failure = False
                return httpx.Response(500)
            for fid in fids:
                self.tree.setdefault(body["pid"], []).append(self.remove(fid))
            self.events.append(f"move:{body['pid']}")
            if body["pid"] == "20" and self.lift_move_response_lost:
                self.lift_move_response_lost = False
                raise httpx.ReadError("模拟上提已完成，但响应丢失", request=request)
            if body["pid"] in {"10", "11"} and fids == ["20"]:
                assert self.first_library_view is None
                self.first_library_view = [entry["n"] for entry in self.tree["20"]]
                if self.move_response_lost:
                    raise httpx.ReadError("模拟目录已移动，但响应丢失", request=request)
            return httpx.Response(200, json={"state": True})
        if path == "/files/batch_rename":
            for key, value in body.items():
                if key.startswith("files_new_name[") and key.endswith("]"):
                    fid = key[len("files_new_name["):-1]
                    for entries in self.tree.values():
                        for item in entries:
                            if item.get("fid") == fid or item.get("cid") == fid:
                                item["n"] = value
            self.events.append("rename")
            return httpx.Response(200, json={"state": True})
        if path == "/rb/delete":
            fids = [value for key, value in sorted(body.items()) if key.startswith("fid[")]
            if self.recycle_responses:
                resp = self.recycle_responses.pop(0)
                if resp is not None:
                    return resp
            for fid in fids:
                if fid == "31" and self.wrapper_delete_error:
                    self.events.append("wrapper-delete-failed")
                    return httpx.Response(200, json={"state": False, "error": "没有权限"})
                if fid == "31":
                    assert not self.tree[fid], "不能回收非空包装"
                if self.cleanup_error and fid == "51":
                    self.events.append("cleanup-failed")
                    return httpx.Response(200, json={"state": False})
                self.remove(fid)
                self.events.append(f"recycle:{fid}")
            return httpx.Response(200, json={"state": True})
        pytest.fail(f"Unexpected request {request.url}")

    def remove(self, fid):
        for entries in self.tree.values():
            for item in entries:
                if item.get("fid") == fid or item.get("cid") == fid:
                    entries.remove(item)
                    return item
        pytest.fail(f"Unknown file/directory {fid}")


def library(library_id, kind, cid, *, display_path=None):
    folder = {"backend": "115", "remote_dir_id": cid}
    if display_path is not None:
        folder["display_path"] = display_path
    return {"id": library_id, "name": f"库 {library_id}", "kind": kind, "cloud_folders": [folder]}


async def setup(
    monkeypatch,
    fake,
    *,
    scan=True,
    override=5,
    cookie="UID=123_A; CID=c; SEID=s; KID=k",
    subscribe_events=None,
    skip_if_in_library=True,
    rename_to_episode_format=True,
    scan_retry_attempts=3,
    cleanup_stale_staging=True,
    staging_retention_minutes=60,
):
    from movieclaw_api.services.host_ops import _operation_index
    from movieclaw_mcp.dispatch import build_request

    manifest = packages.Manifest.model_validate(tomllib.loads((ROOT / "movieclaw-plugin.toml").read_text()))
    assert manifest.plugin.version == "0.1.24"
    installed = packages.Installed(
        id=manifest.plugin.id, version=manifest.plugin.version, title=manifest.plugin.title,
        entry=manifest.plugin.entry, runtime=manifest.plugin.runtime,
        operations=manifest.permissions.operations,
    )
    entry = packages._inline(ROOT, installed)
    module = importlib.import_module("pan_deliver.delivery")
    assert entry.permissions == tuple(manifest.permissions.operations)
    op_index = _operation_index()
    app = FastAPI()
    monkeypatch.setattr(plugin_routes, "host_router", APIRouter(prefix="/plugins"))
    routes = plugin_routes.PluginRoutes(app, None)
    app.dependency_overrides[require_admin] = lambda: None

    transport = httpx.MockTransport(fake.request)
    async_client = httpx.AsyncClient
    real_pan = module.Pan115Client
    test_time = 0

    async def wait(job, seconds):
        nonlocal test_time
        test_time += seconds

    monkeypatch.setattr(module, "time", SimpleNamespace(time=lambda: test_time))
    monkeypatch.setattr(module, "_wait", wait)
    monkeypatch.setattr(module, "LANDING_TIMEOUT_SECONDS", 50)
    monkeypatch.setattr(
        module, "httpx", SimpleNamespace(AsyncClient=lambda **kw: async_client(transport=transport, **kw)),
    )

    class TestPan(real_pan):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, transport=transport, **kwargs)

        async def put_file(self, name, content, *, dir_id):
            if name.endswith(".nfo"):
                fake.nfo_roots[name] = fromstring(content).tag
            if name == "poster.jpg":
                with Image.open(BytesIO(content)) as image:
                    fake.poster_size = image.size
            return await super().put_file(name, content, dir_id=dir_id)

        async def _upload_init(self, *, name, sha1, size, dir_id, **kwargs):
            if fake.upload_error:
                raise module.Pan115Error("模拟上传失败")
            fake.events.append(f"upload:{name}")
            fake.uploads[name] = (dir_id, sha1, size)
            fake.tree[dir_id].append(fake.file(str(100 + len(fake.uploads)), name))
            return {"status": 2}

    monkeypatch.setattr(module, "Pan115Client", TestPan)
    class Ops:
        busy = False
        scan_400_on_cloud_paths = False
        scan_invalid_args_on_cloud_paths = False
        expected_sidecar = "旅程.nfo"
        scan_calls = None

        def __init__(self):
            self.scan_calls = []
            self.library_items = {}
            self.library_details = {}
            self.jobs_state = {}
            self.scan_errors = []

        async def call(self, name, data):
            # 用真实宿主 build_request 校验参数格式，防止再次出现顶层/body 错位
            try:
                build_request(op_index[name], data or {})
            except ValueError as exc:
                raise OpsError(400, "INVALID_ARGUMENTS", str(exc)) from exc
            if name == "jobs.show":
                job_id = data["job_id"]
                if job_id not in self.jobs_state:
                    raise OpsError(404, "NOT_FOUND", f"job {job_id} not found")
                return self.jobs_state[job_id]
            if name == "jobs.list":
                active_only = bool(data.get("active_only"))
                active_states = {"queued", "running", "retry_wait", "cancelling", "waiting", "blocked"}
                items = [
                    v for v in self.jobs_state.values()
                    if not active_only or str(v.get("status") or "").lower() in active_states
                ]
                return {"items": items}
            if name == "library.list":
                assert data == {"scope": "all"}
                return fake.libraries if fake.libraries is not None else [library(5, "movie", fake.cloud_root)]
            if name == "library.items.list":
                return self.library_items.get(data["library_id"], [])
            if name == "library.items.get":
                return self.library_details.get((data["library_id"], data["media_item_id"]), {"files": []})
            assert name == "library.scan.start"
            self.scan_calls.append(dict(data))
            body = data.get("body") or {}
            if self.scan_invalid_args_on_cloud_paths and "cloud_paths" in body:
                raise OpsError(400, "INVALID_ARGUMENTS", "bad args")
            if self.scan_400_on_cloud_paths and "cloud_paths" in body:
                raise OpsError(400, "SCOPE_NOT_FOUND", "not found")
            if self.scan_errors:
                raise self.scan_errors.pop(0)
            fake.scan_ids.append(data["library_id"])
            fake.events.append("scan")
            if self.busy:
                raise OpsError(409, "BUSY", "busy")
            if self.expected_sidecar is not None:
                assert self.expected_sidecar in fake.uploads

    ops = Ops()
    handlers = {}
    event_listeners = {}
    published_events = []

    async def ops_client(ctx):
        return ops

    class FakePluginEvents:
        async def register(self, ctx, *events):
            class Pub:
                async def publish(self, event, payload):
                    published_events.append((event.name, payload))

            return Pub()

    services = {
        PLUGIN_ROUTES: routes, PLUGIN_JOBS: PluginJobsService(Registry(JOB_HANDLERS)),
        HOST_OPS: SimpleNamespace(client=ops_client),
        PLUGIN_EVENTS: FakePluginEvents(),
    }

    def contribute(registry, name, handler):
        assert registry is JOB_HANDLERS
        handlers[name] = handler.handler

    def on(event, handler, *, id=None, priority=0, durable=False):
        event_listeners[event.name] = {"event": event, "handler": handler, "id": id, "durable": durable}

    config = {
        "cookie_115": cookie, "default_directory_id": "10", "library_id": override,
        "scan_after_delivery": scan, "scan_delay_seconds": 3,
        "skip_if_in_library": skip_if_in_library,
        "rename_to_episode_format": rename_to_episode_format,
        "scan_retry_attempts": scan_retry_attempts,
        "cleanup_stale_staging": cleanup_stale_staging,
        "staging_retention_minutes": staging_retention_minutes,
    }
    if subscribe_events is not None:
        config["subscribe_events"] = subscribe_events
    ctx = SimpleNamespace(
        entry_id="pan-deliver",
        config=config,
        use=services.__getitem__, effect=lambda *args, **kwargs: None,
        contribute=contribute, on=on,
    )
    await entry.apply(ctx)
    ops.event_listeners = event_listeners
    ops.published_events = published_events
    app.include_router(plugin_routes.host_router, prefix="/api/v1")
    client = async_client(transport=httpx.ASGITransport(app), base_url="http://test")
    return client, handlers["pan-deliver:deliver"], ops


@pytest.fixture
async def db(tmp_path, monkeypatch):
    database = engine.Database(f"sqlite+aiosqlite:///{tmp_path / 'jobs.db'}")
    monkeypatch.setattr(engine, "_db", database)
    monkeypatch.setattr(job_service, "_known_types", set())
    async with database.engine.begin() as connection:
        await connection.run_sync(
            lambda sync: SQLModel.metadata.create_all(
                sync, tables=[JobRow.__table__, JobEvent.__table__, JobResource.__table__]
            )
        )
    try:
        yield database
    finally:
        await database.dispose()


async def queued_input(db):
    async with db.session() as session:
        row = (await session.execute(select(JobRow))).scalar_one()
        assert row.actor_name == "pan-deliver"
        assert "UID=" not in str(row.input_data)
        return row.input_data


@pytest.mark.parametrize(("link", "task_lists_key"), [(MAGNET, "tasks"), (ED2K, "data")])
async def test_delivery_through_admin_route(monkeypatch, db, link, task_lists_key):
    fake = Fake115()
    fake.task_lists_key = task_lists_key
    client, handle, _ = await setup(monkeypatch, fake)
    note = NOTE | {"link": link, "target_directory_id": "11", "poster_url": "https://img.example/poster"}
    async with client:
        invalid = await client.post(URL, json=note | {"directory_name": "../escape"})
        assert invalid.status_code == 422
        response = await client.post(URL, json=note)
        assert response.status_code == 202, response.text
        queued = response.json()
        assert queued["job_id"] and queued["status"] == "queued" and queued["created"]
        assert (await client.post(URL, json=note)).json() == queued | {"created": False}
    assert fake.events == []
    data = await queued_input(db)
    assert data["target_directory_id"] == "11"
    result = await handle(Job(), data)
    assert result == {"directory_id": "20", "scan_triggered": True, "title": "旅程"}
    assert fake.link == link
    assert set(fake.uploads) == {"旅程.nfo", "poster.jpg"}
    assert fake.tree["41"] == [fake.file("33", "社区·最新情报.mp4")]
    assert fake.events.index("poll:4") < fake.events.index("move:20")
    assert fake.events.index("recycle:34") < fake.events.index("upload:旅程.nfo")
    assert set(fake.first_library_view) == {"旅程.mkv", "旅程.nfo", "poster.jpg"}
    assert fake.events[-4:] == ["upload:poster.jpg", "move:11", "recycle:51", "scan"]
    assert fake.tree["11"] == [fake.folder("20", "旅程 2024")]
    assert not fake.tree["50"]


@pytest.mark.parametrize("finish", [False, True])
async def test_timeout_leaves_sidecars_and_scan_untouched(monkeypatch, db, finish):
    fake = Fake115(finish=finish, show_files=False)
    partial = fake.file("32", "still-downloading.mkv") | {"s": 0}
    original_request = fake.request

    def with_partial_download(request):
        if request.url.params.get("ac") == "task_lists":
            fake.tree["20"] = [partial]
        return original_request(request)

    fake.request = with_partial_download
    client, handle, _ = await setup(monkeypatch, fake)
    async with client:
        assert (await client.post(URL, json=NOTE)).status_code == 202
    with pytest.raises(JobFailed) as error:
        await handle(Job(), await queued_input(db))
    assert error.value.code == "LANDING_TIMEOUT"
    assert not fake.uploads and "scan" not in fake.events
    assert fake.tree["20"] == [partial]
    assert fake.tree["50"] == [fake.folder("51", "job-1")]
    assert "recycle:51" not in fake.events


async def test_upload_failure_prevents_scan(monkeypatch, db):
    fake = Fake115()
    fake.upload_error = True
    client, handle, _ = await setup(monkeypatch, fake)
    async with client:
        assert (await client.post(URL, json=NOTE)).status_code == 202
    with pytest.raises(JobFailed) as error:
        await handle(Job(), await queued_input(db))
    assert error.value.code == "PAN_ERROR"
    assert "recycle:51" in fake.events
    assert "scan" not in fake.events
    assert not fake.tree["10"]


async def test_busy_scan_retry_resumes_after_sidecars(monkeypatch, db):
    fake = Fake115()
    client, handle, ops = await setup(monkeypatch, fake)
    async with client:
        assert (await client.post(URL, json=NOTE)).status_code == 202
    job = Job()
    data = await queued_input(db)
    ops.busy = True
    with pytest.raises(JobRetry) as error:
        await handle(job, data)
    assert error.value.code == "LIBRARY_BUSY"
    ops.busy = False
    before = fake.events.copy()
    result = await handle(job, data)
    assert result["scan_triggered"]
    assert fake.events == before + ["scan"]


async def test_scan_disabled(monkeypatch, db):
    fake = Fake115()
    client, handle, _ = await setup(monkeypatch, fake, scan=False)
    async with client:
        assert (await client.post(URL, json=NOTE)).status_code == 202
    assert not (await handle(Job(), await queued_input(db)))["scan_triggered"]
    assert "upload:旅程.nfo" in fake.events and "scan" not in fake.events


async def test_large_note_is_saved_in_job_input(monkeypatch, db):
    client, _, _ = await setup(monkeypatch, Fake115())
    plot = "长" * 24_000
    note = {"link": MAGNET, "title": "旅程", "directory_name": "旅程 2024", "meta": {"plot": plot}}
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    assert len(plot.encode()) > 65536
    assert (await queued_input(db))["note"]["meta"]["plot"] == plot


async def test_staging_cleanup_failure_does_not_block_delivery(monkeypatch, db, caplog):
    fake = Fake115()
    fake.cleanup_error = True
    client, handle, _ = await setup(monkeypatch, fake)
    async with client:
        assert (await client.post(URL, json=NOTE)).status_code == 202
    assert await handle(Job(), await queued_input(db)) == {"directory_id": "20", "scan_triggered": True, "title": "旅程"}
    assert fake.events[-3:] == ["move:10", "cleanup-failed", "scan"]
    assert fake.tree["50"] == [fake.folder("51", "job-1")]
    assert not fake.tree["51"]
    assert "暂存容器 51 清理失败" in caplog.text


async def test_publish_retry_detects_the_already_moved_directory(monkeypatch, db):
    fake = Fake115()
    fake.move_response_lost = True
    client, handle, _ = await setup(monkeypatch, fake)
    async with client:
        assert (await client.post(URL, json=NOTE)).status_code == 202
    data = await queued_input(db)
    job = Job()
    with pytest.raises(JobRetry) as error:
        await handle(job, data)
    assert error.value.code == "PAN_TEMPORARY"
    before = fake.events.copy()
    assert await handle(job, data) == {"directory_id": "20", "scan_triggered": True, "title": "旅程"}
    assert fake.events == before + ["recycle:51", "scan"]


async def test_mounted_pan_root_fails_before_submitting(monkeypatch, db):
    fake = Fake115()
    fake.cloud_root = "0"
    client, handle, _ = await setup(monkeypatch, fake, scan=False)
    async with client:
        assert (await client.post(URL, json=NOTE)).status_code == 202
    with pytest.raises(JobFailed) as error:
        await handle(Job(), await queued_input(db))
    assert error.value.code == "STAGING_IN_LIBRARY"
    assert not fake.events and not fake.tree["0"]


async def test_same_name_file_at_destination_fails_directory_conflict(monkeypatch, db):
    fake = Fake115()
    old = fake.file("99", NOTE["directory_name"])
    fake.tree["10"].append(old)
    client, handle, _ = await setup(monkeypatch, fake)
    async with client:
        assert (await client.post(URL, json=NOTE)).status_code == 202
    with pytest.raises(JobFailed) as error:
        await handle(Job(), await queued_input(db))
    assert error.value.code == "DIRECTORY_CONFLICT"
    assert fake.tree["10"] == [old]
    assert not fake.events


@pytest.mark.parametrize("cleanup_error", [False, True])
async def test_offline_failure_cleans_only_own_staging(monkeypatch, db, caplog, cleanup_error):
    fake = Fake115()
    fake.offline_error = True
    fake.cleanup_error = cleanup_error
    other_job = fake.folder("52", "another-job")
    library_item = fake.folder("99", "库中既有条目")
    ads = fake.folder("40", "_avads")
    fake.tree["50"].append(other_job)
    fake.tree["10"].append(library_item)
    fake.tree["0"].append(ads)
    client, handle, _ = await setup(monkeypatch, fake)
    async with client:
        assert (await client.post(URL, json=NOTE)).status_code == 202
    with pytest.raises(JobFailed) as error:
        await handle(Job(), await queued_input(db))
    assert error.value.code == "OFFLINE_FAILED"
    assert fake.tree["10"] == [library_item]
    assert ads in fake.tree["0"]
    if cleanup_error:
        assert fake.tree["50"] == [other_job, fake.folder("51", "job-1")]
        assert "失败投递的暂存容器 51 清理失败" in caplog.text
    else:
        assert fake.tree["50"] == [other_job]
        assert [event for event in fake.events if event.startswith("recycle:")] == ["recycle:51"]
    assert "scan" not in fake.events


async def test_movie_delivery_preserves_title_and_original_filenames(monkeypatch, db):
    fake = Fake115()
    fake.wrapper_name = "旅程 (2024)"
    fake.video_name = "旅程 (2024).mkv"
    client, handle, _ = await setup(monkeypatch, fake, scan=False)
    note = NOTE | {
        "title": "旅程 [导演剪辑版]",
        "directory_name": "旅程",
        "poster_url": "https://img.example/poster",
    }
    async with client:
        response = await client.post(URL, json=note)
    assert response.status_code == 202
    assert response.json()["title"] == "旅程 [导演剪辑版]"
    async with db.session() as session:
        assert (await session.execute(select(JobRow))).scalar_one().subject == "旅程 [导演剪辑版]"
    result = await handle(Job(), await queued_input(db))
    nfo_name = fake.video_name.removesuffix(".mkv") + ".nfo"
    assert result["title"] == "旅程 [导演剪辑版]"
    assert fake.poster_size == (600, 400)
    assert set(fake.first_library_view) == {fake.video_name, nfo_name, "poster.jpg"}
    assert {name: info[0] for name, info in fake.uploads.items()} == {
        nfo_name: "20", "poster.jpg": "20",
    }


async def test_season_pack_keeps_season_folder_and_writes_one_tvshow_nfo(monkeypatch, db):
    fake = Fake115()
    season = fake.folder("31", "Season 01")
    episodes = [
        fake.file("321", "庆余年.S01E01.mkv"),
        fake.file("322", "庆余年.S01E02.mkv"),
        fake.file("323", "庆余年.S01E01.zh.srt"),
    ]
    fake.landing = {"20": [season], "31": episodes}
    fake.libraries = [library(5, "tv", "10")]
    client, handle, ops = await setup(monkeypatch, fake, scan=False)
    ops.expected_sidecar = "tvshow.nfo"
    note = NOTE | {
        "title": "庆余年 (2019)", "year": 2019, "directory_name": "庆余年 (2019)",
        "poster_url": "https://img.example/poster",
    }
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    result = await handle(Job(), await queued_input(db))
    assert result["directory_id"] == "20"
    assert "move:20" not in fake.events  # 没有把 Season 01 拍平到剧名目录
    assert fake.tree["31"] == episodes  # 分集和字幕原样留在 Season 01
    assert {name: info[0] for name, info in fake.uploads.items()} == {
        "tvshow.nfo": "20", "poster.jpg": "20",
    }
    assert set(fake.first_library_view) == {"Season 01", "tvshow.nfo", "poster.jpg"}


async def test_movie_pack_does_not_write_sidecars_into_extras(monkeypatch, db):
    fake = Fake115()
    movie = fake.file("321", "电影.2024.1080p.mkv")
    fake.landing = {
        "20": [fake.folder("31", "电影 (2024) 1080p"), fake.folder("32", "Extras")],
        "31": [movie],
        "32": [fake.file("331", "Behind.The.Scenes.S01E02.mkv")],
    }
    client, handle, _ = await setup(monkeypatch, fake, scan=False)
    note = NOTE | {
        "title": "电影 (2024)", "year": 2024, "directory_name": "电影 (2024)",
        "poster_url": "https://img.example/poster",
    }
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    assert (await handle(Job(), await queued_input(db)))["directory_id"] == "20"
    assert {name: info[0] for name, info in fake.uploads.items()} == {
        "电影.2024.1080p.nfo": "20", "poster.jpg": "20",
    }
    assert all(info[0] != "32" for info in fake.uploads.values())


@pytest.mark.parametrize(("series", "expected_id"), [(False, 5), (True, 6)])
async def test_auto_scan_uses_kind_and_most_specific_cloud_root(monkeypatch, db, series, expected_id):
    fake = Fake115()
    fake.libraries = [library(4, "movie", "10"), library(5, "movie", "11"), library(6, "tv", "10")]
    if series:
        fake.landing = {
            "20": [fake.folder("31", "Season 01"), fake.folder("32", "Sample")],
            "31": [fake.file("321", "EP01.mkv"), fake.file("322", "02.mp4")],
            "32": [fake.file("331", "样片.mkv")],
        }
    client, handle, ops = await setup(monkeypatch, fake, override=None)
    if series:
        ops.expected_sidecar = "tvshow.nfo"
    async with client:
        assert (await client.post(URL, json=NOTE | {"target_directory_id": "11"})).status_code == 202
    job = Job()
    assert (await handle(job, await queued_input(db)))["scan_triggered"]
    assert fake.scan_ids == [expected_id]
    assert job.progress["details"]["scan_library_id"] == expected_id


@pytest.mark.parametrize(("libraries", "override", "code"), [
    ([library(5, "tv", "10")], None, "LIBRARY_TARGET_MISMATCH"),
    ([library(9, "video", "10")], None, "LIBRARY_KIND_UNSUPPORTED"),
    ([library(5, "movie", "99"), library(9, "video", "10")], None, "LIBRARY_KIND_UNSUPPORTED"),
    ([library(5, "movie", "99")], None, "LIBRARY_TARGET_MISMATCH"),
    ([library(5, "movie", "10"), library(9, "video", "99")], 9, "LIBRARY_KIND_UNSUPPORTED"),
    ([library(5, "movie", "10"), library(9, "video", "10")], 5, "LIBRARY_KIND_UNSUPPORTED"),
    ([library(5, "movie", "10"), library(6, "movie", "10")], None, "LIBRARY_AMBIGUOUS"),
])
async def test_bad_scan_library_stops_before_sidecars_and_publish(monkeypatch, db, libraries, override, code):
    fake = Fake115()
    fake.libraries = libraries
    client, handle, _ = await setup(monkeypatch, fake, override=override)
    async with client:
        assert (await client.post(URL, json=NOTE)).status_code == 202
    with pytest.raises(JobFailed) as error:
        await handle(Job(), await queued_input(db))
    assert error.value.code == code
    if code == "LIBRARY_KIND_UNSUPPORTED":
        assert "video 类型" in error.value.message
        assert not any("submit" in event for event in fake.events)
    assert not fake.uploads and fake.first_library_view is None and not fake.scan_ids


@pytest.mark.parametrize(("media_type", "structure", "override", "kind", "code"), [
    ("movie", "S01", 5, "tv", "MEDIA_TYPE_MISMATCH"),
    ("tv", None, 5, "movie", "MEDIA_TYPE_MISMATCH"),
    ("movie", "S01", None, "tv", "MEDIA_TYPE_MISMATCH"),
    ("auto", "Season 01", None, "movie", "MEDIA_TYPE_MIXED"),
])
async def test_media_type_conflict_stops_before_writing_sidecars(
    monkeypatch, db, media_type, structure, override, kind, code,
):
    fake = Fake115()
    fake.libraries = [library(5, kind, "10")]
    root = [fake.file("33", "电影.mkv")] if media_type != "movie" else []
    fake.landing = {"20": root}
    if structure is not None:
        root.append(fake.folder("31", structure))
        fake.landing["31"] = [fake.file("321", "01.mp4")]
    client, handle, _ = await setup(monkeypatch, fake, scan=False, override=override)
    async with client:
        assert (await client.post(URL, json=NOTE | {"media_type": media_type})).status_code == 202
    with pytest.raises(JobFailed) as error:
        await handle(Job(), await queued_input(db))
    assert error.value.code == code
    assert not fake.uploads and fake.first_library_view is None


@pytest.mark.parametrize(("kind", "name", "expected_sidecar", "expected_root"), [
    ("movie", "旅程.S01E01.mkv", "旅程.S01E01.nfo", "movie"),
    ("tv", "旅程.mkv", "tvshow.nfo", "tvshow"),
])
async def test_explicit_library_kind_controls_sidecars_even_with_misleading_names(
    monkeypatch, db, caplog, kind, name, expected_sidecar, expected_root,
):
    fake = Fake115()
    fake.libraries = [library(5, kind, "10")]
    fake.landing = {
        "20": [fake.folder("31", "实际落点"), fake.folder("32", "Extras")],
        "31": [fake.file("321", name), fake.folder("33", "另一层")],
        "32": [], "33": [],
    }
    client, handle, ops = await setup(monkeypatch, fake)
    ops.expected_sidecar = expected_sidecar
    async with client:
        note = NOTE | {"poster_url": "https://img.example/poster"}
        assert (await client.post(URL, json=note)).status_code == 202
    job = Job()
    with caplog.at_level("INFO"):
        assert (await handle(job, await queued_input(db)))["scan_triggered"]
    assert fake.nfo_roots == {expected_sidecar: expected_root}
    assert fake.uploads[expected_sidecar][0] == fake.uploads["poster.jpg"][0] == ("20" if kind == "tv" else "31")
    assert fake.scan_ids == [5] and job.progress["details"]["library_kind"] == kind
    assert f"的刮削类型 {kind} 写侧车" in caplog.text


@pytest.mark.parametrize(("single_file", "delete_failure", "move_failure"), [
    (True, False, None), (False, False, None), (True, True, None),
    (True, False, "response_lost"), (True, False, "before_move"),
])
async def test_realistic_torrent_wrapper_reaches_scan(
    monkeypatch, db, caplog, single_file, delete_failure, move_failure,
):
    fake = Fake115()
    fake.libraries = [library(5, "tv", "10")]
    fake.wrapper_delete_error = delete_failure
    fake.lift_move_response_lost = move_failure == "response_lost"
    fake.lift_move_failure = move_failure == "before_move"
    name = "Alchemy.of.Souls.S01E01.mkv" if single_file else "MobLand.S01E01.1080p.mkv"
    wrapper_name = name if single_file else name.removesuffix(".mkv")
    fake.landing = {
        "20": [fake.folder("31", wrapper_name), fake.file("311", "说明.txt")],
        "31": [
            fake.file("321", name), fake.file("322", name.removesuffix(".mkv") + ".srt"),
            fake.file("324", name.removesuffix(".mkv") + ".zh-Hans.srt"),
            fake.file("325", name.removesuffix(".mkv") + ".nfo"),
        ],
    }
    originals = fake.landing["31"].copy()
    if not single_file:
        fake.landing["31"].extend([fake.folder("32", "Screens"), fake.file("323", "readme.txt")])
        fake.landing["32"] = [fake.file("331", "preview.png")]
    client, handle, ops = await setup(monkeypatch, fake)
    ops.expected_sidecar = "tvshow.nfo"
    async with client:
        response = await client.post(URL, json=NOTE | {"directory_name": "目标剧集"})
        assert response.status_code == 202
    job = Job()
    data = await queued_input(db)
    if move_failure:
        with pytest.raises(JobRetry) as error:
            await handle(job, data)
        assert error.value.code == "PAN_TEMPORARY"
        if move_failure == "before_move":
            assert all(entry in fake.tree["51"] for entry in originals)
    assert (await handle(job, data))["scan_triggered"]
    assert fake.nfo_roots == {"tvshow.nfo": "tvshow"}
    assert fake.scan_ids == [5]
    if delete_failure:
        assert fake.tree["31"] == originals
        assert "move:20" not in fake.events
        assert fake.events.index("move:51") < fake.events.index("wrapper-delete-failed") < fake.events.index("move:31")
        assert "保留同名包装" in caplog.text
    else:
        assert all(entry in fake.tree["20"] for entry in originals)
        if single_file:
            assert fake.events.index("move:51") < fake.events.index("recycle:31") < fake.events.index("move:20")
        else:
            assert "move:20" in fake.events and fake.tree["32"] == [fake.file("331", "preview.png")]


async def test_merge_append_episode1_then_episode2_with_season(monkeypatch, db):
    """第 1 集新建剧集目录与 Season 01，第 2 集追加进同一目录且不覆盖已有侧车。"""
    fake = Fake115()
    fake.libraries = [library(10, "tv", "10", display_path="/影视/番剧/日番")]
    fake.expected_add_dir_id = None
    btih1 = "1" * 40
    btih2 = "2" * 40
    fake.task_info_hash = btih1
    fake.landing = {"20": [fake.file("321", "[LoliHouse] 葬送的芙莉莲 - 01.mkv", size=9000, sha1="AA11")]}
    client, handle, ops = await setup(monkeypatch, fake, override=None)
    ops.expected_sidecar = "tvshow.nfo"

    ep1_note = {
        "link": f"magnet:?xt=urn:btih:{btih1}",
        "title": "葬送的芙莉莲",
        "media_type": "tv",
        "year": 2023,
        "tmdb_id": 209867,
        "directory_name": "葬送的芙莉莲 (2023)",
        "season": 1,
        "poster_url": "https://img.example/poster",
        "target_directory_id": "10",
    }
    ep2_note = ep1_note | {"link": f"magnet:?xt=urn:btih:{btih2}"}
    async with client:
        r1 = await client.post(URL, json=ep1_note)
        assert r1.status_code == 202
        async with db.session() as session:
            rows = (await session.execute(select(JobRow).order_by(JobRow.created_at))).scalars().all()
            data1 = rows[-1].input_data
        res1 = await handle(Job(), data1)
        show_cid = res1["directory_id"]
        assert res1["scan_triggered"]
        assert fake.tree["10"] == [fake.folder(show_cid, "葬送的芙莉莲 (2023)")]
        season1 = next(e for e in fake.tree[show_cid] if e.get("n") == "Season 01")
        assert [e["n"] for e in fake.tree[season1["cid"]]] == ["[LoliHouse] 葬送的芙莉莲 - 01.mkv"]
        assert {"tvshow.nfo", "poster.jpg"} <= {e["n"] for e in fake.tree[show_cid]}
        assert ops.scan_calls == [
            {"library_id": 10, "body": {"cloud_paths": ["/影视/番剧/日番/葬送的芙莉莲 (2023)"]}}
        ]

        # 第 2 集到来：复用已有剧集目录和 Season 01，不覆盖已有 tvshow.nfo/poster.jpg
        fake.polls = 0
        fake.task_info_hash = btih2
        fake.uploads.clear()
        fake.events.clear()
        ops.expected_sidecar = None
        fake.landing = {
            "*": [fake.file("322", "[LoliHouse] 葬送的芙莉莲 - 02.mkv", size=9500, sha1="BB22")]
        }
        r2 = await client.post(URL, json=ep2_note)
        assert r2.status_code == 202 and r2.json()["created"]
    async with db.session() as session:
        rows = (await session.execute(select(JobRow).order_by(JobRow.created_at))).scalars().all()
        data2 = rows[-1].input_data
    job2 = Job()
    job2.job_id = "job-2"
    res2 = await handle(job2, data2)
    assert res2["directory_id"] == show_cid
    assert res2["scan_triggered"]
    assert {e["n"] for e in fake.tree[season1["cid"]]} == {
        "[LoliHouse] 葬送的芙莉莲 - 01.mkv",
        "[LoliHouse] 葬送的芙莉莲 - 02.mkv",
    }
    assert not fake.uploads  # 不重复上传覆盖 tvshow.nfo / poster.jpg
    assert "poster_download" not in fake.events
    assert not fake.tree["50"]  # 暂存容器已清理
    assert ops.scan_calls[-1] == {
        "library_id": 10,
        "body": {"cloud_paths": ["/影视/番剧/日番/葬送的芙莉莲 (2023)"]},
    }


@pytest.mark.parametrize(("existing_sha1", "incoming_sha1", "size"), [
    ("DEAD11", "dead11", 9000),  # sha1 一致（忽略大小写）
    ("", "", 9000),              # 无 sha1 时按 size 一致判幂等
])
async def test_merge_idempotent_skips_same_file(monkeypatch, db, existing_sha1, incoming_sha1, size):
    fake = Fake115()
    fake.libraries = [library(10, "tv", "10", display_path="/影视/番剧/日番")]
    fake.tree["10"].append(fake.folder("90", "葬送的芙莉莲 (2023)"))
    fake.tree["90"] = [fake.file("91", "tvshow.nfo", size=120), fake.folder("92", "Season 01")]
    existing_ep = fake.file("93", "ep01.mkv", size=size, sha1=existing_sha1)
    fake.tree["92"] = [existing_ep]
    fake.landing = {"20": [fake.file("321", "ep01.mkv", size=size, sha1=incoming_sha1)]}
    client, handle, ops = await setup(monkeypatch, fake, override=None)
    ops.expected_sidecar = None

    note = NOTE | {"media_type": "tv", "directory_name": "葬送的芙莉莲 (2023)", "season": 1}
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    res = await handle(Job(), await queued_input(db))
    assert res["directory_id"] == "90"
    assert fake.tree["92"] == [existing_ep]
    assert "recycle:321" in fake.events
    assert not fake.tree["50"]


@pytest.mark.parametrize(("existing_kwargs", "incoming_kwargs"), [
    ({"size": 9000, "sha1": ""}, {"size": 9999, "sha1": ""}),            # 同名不同大小
    ({"size": 9000, "sha1": "AAAA"}, {"size": 9000, "sha1": "BBBB"}),    # 同大小但 sha1 不同
])
async def test_merge_conflict_file_fails_with_file_conflict(
    monkeypatch, db, existing_kwargs, incoming_kwargs,
):
    fake = Fake115()
    fake.libraries = [library(10, "tv", "10")]
    fake.tree["10"].append(fake.folder("90", "葬送的芙莉莲 (2023)"))
    fake.tree["90"] = [fake.file("91", "tvshow.nfo", size=120), fake.folder("92", "Season 01")]
    existing_ep = fake.file("93", "ep01.mkv", **existing_kwargs)
    fake.tree["92"] = [existing_ep]
    fake.landing = {
        "20": [
            fake.file("321", "ep01.mkv", **incoming_kwargs),
            fake.file("322", "ep02.mkv", size=8000, sha1="CCCC"),
        ]
    }
    client, handle, ops = await setup(monkeypatch, fake, override=None)
    ops.expected_sidecar = None

    note = NOTE | {"media_type": "tv", "directory_name": "葬送的芙莉莲 (2023)", "season": 1}
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    with pytest.raises(JobFailed) as error:
        await handle(Job(), await queued_input(db))
    assert error.value.code == "FILE_CONFLICT"
    # 预检生效：冲突文件与同批其他文件均未写入目标目录，旧文件完好
    assert fake.tree["92"] == [existing_ep]
    assert "scan" not in fake.events


@pytest.mark.parametrize(("season", "landing_folder", "expected_folder"), [
    (0, None, "Season 00"),
    (1, "Season 01", "Season 01"),
    (1, "S01", "Season 01"),
])
async def test_season_directory_placement_avoids_double_nesting(
    monkeypatch, db, season, landing_folder, expected_folder,
):
    fake = Fake115()
    fake.libraries = [library(10, "tv", "10")]
    if landing_folder is None:
        fake.landing = {"20": [fake.file("321", "OVA01.mkv", size=9000)]}
    else:
        fake.landing = {
            "20": [fake.folder("31", landing_folder)],
            "31": [fake.file("321", "EP01.mkv", size=9000), fake.file("322", "EP02.mkv", size=9000)],
        }
    client, handle, ops = await setup(monkeypatch, fake, scan=False, override=None)
    ops.expected_sidecar = "tvshow.nfo"

    note = NOTE | {"media_type": "tv", "directory_name": "测试番剧", "season": season}
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    res = await handle(Job(), await queued_input(db))
    show_entries = fake.tree[res["directory_id"]]
    season_dirs = [e for e in show_entries if e.get("cid") and e["n"] == expected_folder]
    assert len(season_dirs) == 1
    season_children = fake.tree[season_dirs[0]["cid"]]
    # 确保没有嵌套 Season XX/Season XX
    assert all(not e.get("cid") for e in season_children)
    assert any(e["n"].endswith(".mkv") for e in season_children)


async def test_per_note_library_id_overrides_default_and_uses_cloud_paths_with_fallback(
    monkeypatch, db, caplog,
):
    fake = Fake115()
    fake.libraries = [
        library(10, "tv", "10", display_path="/影视/番剧/日番"),
        library(11, "tv", "11", display_path="/影视/番剧/国漫"),
    ]
    fake.ancestors["11"] = ["0", "11"]
    fake.path_names = {"0": "", "11": "国漫"}
    fake.landing = {"20": [fake.file("321", "凡人修仙传 - 01.mkv", size=9000)]}
    # 全局默认配置指向日番库 10，但投递单显式传 library_id=11（国漫库）
    client, handle, ops = await setup(monkeypatch, fake, override=10)
    ops.expected_sidecar = "tvshow.nfo"
    ops.scan_400_on_cloud_paths = True

    note = NOTE | {
        "media_type": "tv",
        "directory_name": "凡人修仙传",
        "target_directory_id": "11",
        "season": 1,
        "library_id": 11,
    }
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    with caplog.at_level("WARNING"):
        res = await handle(Job(), await queued_input(db))
    assert res["scan_triggered"]
    # 先尝试带 body.cloud_paths 定向扫描，400 后降级为全库扫描（且都是 library_id=11）
    assert ops.scan_calls == [
        {"library_id": 11, "body": {"cloud_paths": ["/影视/番剧/国漫/凡人修仙传"]}},
        {"library_id": 11},
    ]
    assert "降级为全库扫描" in caplog.text


async def test_same_info_hash_with_different_dn_reuses_job(monkeypatch, db):
    fake = Fake115()
    client, _, _ = await setup(monkeypatch, fake)
    note1 = NOTE | {"link": f"magnet:?xt=urn:btih:{BTIH}&dn=Ep01-SubA"}
    note2 = NOTE | {"link": f"magnet:?xt=urn:btih:{BTIH.lower()}&dn=Ep01-SubB"}
    async with client:
        r1 = await client.post(URL, json=note1)
        r2 = await client.post(URL, json=note2)
    assert r1.status_code == 202 and r2.status_code == 202
    assert r1.json()["created"] is True
    assert r2.json()["created"] is False
    assert r2.json()["job_id"] == r1.json()["job_id"]


async def test_durable_event_channel_enqueues_and_delivers_end_to_end(monkeypatch, db):
    """验证 pan-deliver 持久订阅 mikan-subscribe.deliver-requested 事件并完整入队、去重、落地。"""
    fake = Fake115()
    fake.libraries = [library(10, "tv", "10", display_path="/影视/番剧/日番")]
    fake.landing = {"20": [fake.file("321", "[LoliHouse] 迷宫饭 - 01.mkv", size=9000)]}
    _, handle, ops = await setup(monkeypatch, fake, override=None)
    ops.expected_sidecar = "tvshow.nfo"

    listener = ops.event_listeners.get("mikan-subscribe.deliver-requested")
    assert listener is not None
    assert listener["durable"] is True
    assert listener["id"] == "deliver:mikan-subscribe.deliver-requested"

    raw_payload = {
        "link": MAGNET,
        "title": "迷宫饭",
        "media_type": "tv",
        "year": 2024,
        "tmdb_id": 207764,
        "target_directory_id": "10",
        "directory_name": "迷宫饭 (2024)",
        "season": 1,
        "library_id": 10,
    }
    # 模拟宿主 DurableEvents._deliver 按事件 payload 模型校验后投递
    validated = listener["event"].payload.model_validate(raw_payload)
    await listener["handler"](validated)
    # 重复事件重放应幂等去重，不建第二条 Job
    await listener["handler"](validated)

    async with db.session() as session:
        rows = (await session.execute(select(JobRow))).scalars().all()
    assert len(rows) == 1
    assert rows[0].input_data["library_id"] == 10
    assert rows[0].input_data["note"]["season"] == 1

    res = await handle(Job(), rows[0].input_data)
    assert res["scan_triggered"]
    assert ops.scan_calls == [
        {"library_id": 10, "body": {"cloud_paths": ["/影视/番剧/日番/迷宫饭 (2024)"]}}
    ]
    season1 = next(e for e in fake.tree[res["directory_id"]] if e.get("n") == "Season 01")
    assert [e["n"] for e in fake.tree[season1["cid"]]] == ["[LoliHouse] 迷宫饭 - 01.mkv"]


async def test_real_durable_events_outbox_delivers_from_mikan_event_to_pan_deliver_job(monkeypatch, tmp_path):
    """真宿主 DurableEvents + PluginEvents 端到端：mikan-subscribe 发布事件 → outbox 落库 → pan-deliver 持久消费建 Job。"""
    import asyncio
    import sys

    from movieclaw_api.services import durable_events, plugin_events
    from movieclaw_db.models import DomainEvent, EventConsumer, EventDeadLetter

    mikan_root = ROOT.parent / "mikan-subscribe"
    if str(mikan_root) not in sys.path:
        sys.path.insert(0, str(mikan_root))
    from mikan_subscribe.models import DeliverRequestedEvent

    # 校验两个插件清单均符合宿主 Manifest 契约与事件声明规则
    pan_manifest = packages.Manifest.model_validate(tomllib.loads((ROOT / "movieclaw-plugin.toml").read_text()))
    mikan_manifest = packages.Manifest.model_validate(tomllib.loads((mikan_root / "movieclaw-plugin.toml").read_text()))
    assert pan_manifest.plugin.version == "0.1.24"
    assert "kernel/durable-events" in pan_manifest.requires
    assert "plugin-events" in pan_manifest.requires
    pan_events, _, _ = pan_manifest.declarations()
    assert "pan-deliver.delivery-finished" in pan_events
    assert "pan-deliver.scan-failed" in pan_events
    assert {"library.items.list", "library.items.get", "jobs.show", "jobs.list"} <= set(pan_manifest.permissions.operations)
    assert mikan_manifest.plugin.version == "0.1.7"
    assert "kernel/durable-events" in mikan_manifest.requires
    assert "library.items.list-episodes" in mikan_manifest.permissions.operations
    mikan_events, _, _ = mikan_manifest.declarations()
    assert "mikan-subscribe.deliver-requested" in mikan_events

    database = engine.Database(f"sqlite+aiosqlite:///{tmp_path / 'outbox.db'}")
    monkeypatch.setattr(engine, "_db", database)
    monkeypatch.setattr(job_service, "_known_types", set())
    async with database.engine.begin() as connection:
        await connection.run_sync(
            lambda sync: SQLModel.metadata.create_all(
                sync,
                tables=[
                    JobRow.__table__,
                    JobEvent.__table__,
                    JobResource.__table__,
                    DomainEvent.__table__,
                    EventConsumer.__table__,
                    EventDeadLetter.__table__,
                ],
            )
        )

    store = durable_events.DurableEvents(database)
    fake = Fake115()
    _, _, ops = await setup(monkeypatch, fake, override=None)
    listener = ops.event_listeners["mikan-subscribe.deliver-requested"]
    unsub = store.subscribe(
        listener["event"],
        entry_id="pan-deliver",
        listener_id=listener["id"],
        handler=listener["handler"],
    )
    try:
        # 等待消费者完成注册（event_consumer 行写入后 record 才会落 outbox）
        for _ in range(50):
            async with database.session() as session:
                row = await session.get(EventConsumer, "pan-deliver:deliver:mikan-subscribe.deliver-requested")
                if row is not None:
                    break
            await asyncio.sleep(0.02)
        assert row is not None

        # 模拟进程外插件 mikan-subscribe 经网关发布事件（remote_event + remote_payload）
        remote_evt = plugin_events.remote_event(
            {
                "name": "mikan-subscribe.deliver-requested",
                "title": "请求网盘投递",
                "schema": DeliverRequestedEvent.model_json_schema(),
            }
        )
        mikan_payload = DeliverRequestedEvent(
            link=MAGNET,
            title="葬送的芙莉莲",
            media_type="tv",
            year=2023,
            tmdb_id=209867,
            target_directory_id="10",
            directory_name="葬送的芙莉莲 (2023)",
            season=1,
            library_id=10,
        )
        remote_data = plugin_events.remote_payload(remote_evt, mikan_payload.model_dump(mode="json"))
        async with database.session() as session:
            recorded = await durable_events.record(session, remote_evt, remote_data)
            await session.commit()
        assert recorded is True

        # 等待 DurableEvents 后台协程把 outbox 事件投递给 pan-deliver 并建 Job
        jobs_found = []
        for _ in range(100):
            async with database.session() as session:
                jobs_found = (await session.execute(select(JobRow))).scalars().all()
            if jobs_found:
                break
            await asyncio.sleep(0.02)
        assert len(jobs_found) == 1
        assert jobs_found[0].job_type == "pan-deliver:deliver"
        assert jobs_found[0].input_data["note"]["season"] == 1
        assert jobs_found[0].input_data["library_id"] == 10
        assert jobs_found[0].input_data["target_directory_id"] == "10"
    finally:
        await unsub()
        await store.close()
        await database.dispose()


async def test_scan_invalid_arguments_does_not_silently_fallback(monkeypatch, db):
    """定向扫库遇到 INVALID_ARGUMENTS（参数错位）时必须报错，不静默降级全库扫描。"""
    fake = Fake115()
    fake.libraries = [library(10, "tv", "10", display_path="/影视/番剧/日番")]
    fake.landing = {"20": [fake.file("321", "ep01.mkv", size=9000)]}
    client, handle, ops = await setup(monkeypatch, fake, override=10)
    ops.expected_sidecar = "tvshow.nfo"
    ops.scan_invalid_args_on_cloud_paths = True

    note = NOTE | {"media_type": "tv", "directory_name": "测试番剧", "season": 1}
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    with pytest.raises(JobFailed) as error:
        await handle(Job(), await queued_input(db))
    assert error.value.code == "SCAN_FAILED"
    assert ops.scan_calls == [
        {"library_id": 10, "body": {"cloud_paths": ["/影视/番剧/日番/测试番剧"]}},
    ]


@pytest.mark.parametrize(("match_by", "missing", "skip_enabled", "expect_skip"), [
    ("tmdb", False, True, True),
    ("title", False, True, True),
    ("tmdb", True, True, False),    # 库里标记缺失的文件不应跳过，需要补下
    ("tmdb", False, False, False),  # 关闭 skip_if_in_library 时照常下载
])
async def test_skip_if_in_library_before_offline(
    monkeypatch, db, match_by, missing, skip_enabled, expect_skip,
):
    """投递前查目标库已有同季同集（按 tmdb_id 或标题）：命中直接跳过并记 already_in_library，不提交 115 离线。"""
    fake = Fake115()
    fake.libraries = [library(11, "tv", "11", display_path="/影视/番剧/国漫")]
    fake.ancestors["11"] = ["0", "11"]
    fake.landing = {"20": [fake.file("321", "[国漫组] 凡人修仙传 - 176.mp4", size=9000)]}
    client, handle, ops = await setup(
        monkeypatch, fake, override=11, skip_if_in_library=skip_enabled,
    )
    ops.expected_sidecar = "tvshow.nfo"
    ops.library_items[11] = [
        {
            "media_item_id": 88,
            "kind": "tv",
            "title": "凡人修仙传",
            "year": 2020,
            "tmdb_id": 106436 if match_by == "tmdb" else None,
        }
    ]
    ops.library_details[(11, 88)] = {
        "media_item_id": 88,
        "files": [
            {
                "state": "in_place",
                "missing": missing,
                "season_number": 1,
                "episode_number": 176,
            }
        ],
    }

    note = {
        "link": MAGNET,
        "title": "凡人修仙传",
        "media_type": "tv",
        "year": 2020,
        "tmdb_id": 106436 if match_by == "tmdb" else None,
        "target_directory_id": "11",
        "directory_name": "凡人修仙传 (2020)",
        "season": 1,
        "episode": 176,
        "library_id": 11,
    }
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    job = Job()
    res = await handle(job, await queued_input(db))
    if expect_skip:
        assert res["already_in_library"] is True
        assert res["skipped"] is True
        assert res["scan_triggered"] is False
        assert res["directory_id"] is None
        assert job.progress["details"]["already_in_library"] is True
        # 未触发任何 115 离线下载或暂存目录创建
        assert "submit" not in fake.events
        assert not fake.tree["50"]
    else:
        assert res.get("already_in_library") is not True
        assert res["scan_triggered"] is True
        assert "submit" in fake.events


async def test_rename_to_episode_format_and_multi_version_suffix(monkeypatch, db):
    """落盘按「剧名 - SxxEyy.ext」重命名正片与外挂字幕；多版本自动加 - v2 防撞名；关闭开关保留原名。"""
    fake = Fake115()
    fake.libraries = [library(11, "tv", "11", display_path="/影视/番剧/国漫")]
    fake.ancestors["11"] = ["0", "11"]
    fake.expected_add_dir_id = None
    btih1 = "3" * 40
    btih2 = "4" * 40
    fake.task_info_hash = btih1
    fake.landing = {
        "*": [
            fake.file("321", "[UHA-Wing][凡人修仙传][176][1080p].mp4", size=9000, sha1="AAA1"),
            fake.file("322", "[UHA-Wing][凡人修仙传][176][1080p].sc.ass", size=200, sha1="SUB1"),
        ]
    }
    client, handle, ops = await setup(
        monkeypatch, fake, override=11, skip_if_in_library=False, rename_to_episode_format=True,
    )
    ops.expected_sidecar = "tvshow.nfo"

    ep_note_v1 = {
        "link": f"magnet:?xt=urn:btih:{btih1}",
        "title": "凡人修仙传",
        "media_type": "tv",
        "year": 2020,
        "tmdb_id": 106436,
        "target_directory_id": "11",
        "directory_name": "凡人修仙传 (2020)",
        "season": 1,
        "episode": 176,
        "library_id": 11,
    }
    ep_note_v2 = ep_note_v1 | {"link": f"magnet:?xt=urn:btih:{btih2}", "revision": 2}

    async with client:
        assert (await client.post(URL, json=ep_note_v1)).status_code == 202
        async with db.session() as session:
            rows = (await session.execute(select(JobRow).order_by(JobRow.created_at))).scalars().all()
            data1 = rows[-1].input_data
        res1 = await handle(Job(), data1)
        show_cid = res1["directory_id"]
        season1 = next(e for e in fake.tree[show_cid] if e.get("n") == "Season 01")
        assert {e["n"] for e in fake.tree[season1["cid"]]} == {
            "凡人修仙传 - S01E176.mp4",
            "凡人修仙传 - S01E176.sc.ass",
        }
        assert "rename" in fake.events

        # 同一集第二个版本（不同内容）落入同一 Season 01，自动追加 - v2 防撞名
        fake.polls = 0
        fake.task_info_hash = btih2
        fake.events.clear()
        ops.expected_sidecar = None
        fake.landing = {
            "*": [
                fake.file("323", "[SubB][凡人修仙传][176v2][1080p].mp4", size=9500, sha1="BBB2"),
            ]
        }
        assert (await client.post(URL, json=ep_note_v2)).status_code == 202
    async with db.session() as session:
        rows = (await session.execute(select(JobRow).order_by(JobRow.created_at))).scalars().all()
        data2 = rows[-1].input_data
    job2 = Job()
    job2.job_id = "job-2"
    res2 = await handle(job2, data2)
    assert res2["directory_id"] == show_cid
    assert {e["n"] for e in fake.tree[season1["cid"]]} == {
        "凡人修仙传 - S01E176.mp4",
        "凡人修仙传 - S01E176.sc.ass",
        "凡人修仙传 - S01E176 - v2.mp4",
    }

    # 关闭 rename_to_episode_format 时保留原始字幕组文件名
    fake_off = Fake115()
    fake_off.libraries = [library(11, "tv", "11", display_path="/影视/番剧/国漫")]
    fake_off.ancestors["11"] = ["0", "11"]
    fake_off.task_info_hash = btih1
    fake_off.landing = {"20": [fake_off.file("401", "[RawGroup] 凡人修仙传 - 177.mp4", size=9000)]}
    client_off, handle_off, ops_off = await setup(
        monkeypatch, fake_off, override=11, rename_to_episode_format=False,
    )
    ops_off.expected_sidecar = "tvshow.nfo"
    async with client_off:
        assert (await client_off.post(URL, json=ep_note_v1 | {"episode": 177, "directory_name": "原名番剧"})).status_code == 202
    async with db.session() as session:
        rows = (await session.execute(select(JobRow).order_by(JobRow.created_at))).scalars().all()
        data_off = rows[-1].input_data
    res_off = await handle_off(Job(), data_off)
    s1_off = next(e for e in fake_off.tree[res_off["directory_id"]] if e.get("n") == "Season 01")
    assert [e["n"] for e in fake_off.tree[s1_off["cid"]]] == ["[RawGroup] 凡人修仙传 - 177.mp4"]
    assert "rename" not in fake_off.events


async def test_frieren_3821_cross_season_s02e10_lands_in_season_02(monkeypatch, db):
    """3821（芙莉莲第二季）换算为 S02E10 后，pan-deliver 正确落盘到 Season 02/葬送的芙莉莲 - S02E10.mp4。"""
    fake = Fake115()
    fake.libraries = [library(6, "tv", "10", display_path="/影视/番剧/日番")]
    fake.landing = {"20": [fake.file("501", "[UHA-Wing][Sousou no Frieren][38][1080p].mp4", size=9000)]}
    client, handle, ops = await setup(monkeypatch, fake, override=6)
    ops.expected_sidecar = "tvshow.nfo"

    note = {
        "link": MAGNET,
        "title": "葬送的芙莉莲",
        "media_type": "tv",
        "year": 2023,
        "tmdb_id": 209867,
        "target_directory_id": "10",
        "directory_name": "葬送的芙莉莲 (2023)",
        "season": 2,
        "episode": 10,
        "library_id": 6,
    }
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    res = await handle(Job(), await queued_input(db))
    show_entries = fake.tree[res["directory_id"]]
    season2 = next(e for e in show_entries if e.get("n") == "Season 02")
    assert [e["n"] for e in fake.tree[season2["cid"]]] == ["葬送的芙莉莲 - S02E10.mp4"]
    assert ops.scan_calls == [
        {"library_id": 6, "body": {"cloud_paths": ["/影视/番剧/日番/葬送的芙莉莲 (2023)"]}}
    ]


async def test_episode_without_season_does_not_guess_season_1_in_library_check(monkeypatch, db):
    """仅有 episode 而无 season 时，入库查重不猜 season=1。"""
    fake = Fake115()
    fake.libraries = [library(6, "tv", "10", display_path="/影视/番剧/日番")]
    fake.landing = {"20": [fake.file("502", "ep38.mp4", size=9000)]}
    client, handle, ops = await setup(monkeypatch, fake, override=6, skip_if_in_library=True)
    ops.expected_sidecar = "tvshow.nfo"
    ops.library_items[6] = [{"media_item_id": 1, "kind": "tv", "title": "葬送的芙莉莲", "tmdb_id": 209867}]
    ops.library_details[(6, 1)] = {
        "files": [{"state": "in_place", "missing": False, "season_number": 1, "episode_number": 38}]
    }
    note = {
        "link": MAGNET,
        "title": "葬送的芙莉莲",
        "media_type": "tv",
        "tmdb_id": 209867,
        "target_directory_id": "10",
        "directory_name": "葬送的芙莉莲 (2023)",
        "episode": 38,
        "library_id": 6,
    }
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    res = await handle(Job(), await queued_input(db))
    assert res.get("already_in_library") is not True
    assert "submit" in fake.events


async def test_delivery_finished_event_emitted_on_terminal_states_and_not_retry(monkeypatch, db):
    """pan-deliver.delivery-finished 只在终态（succeeded/failed/cancelled）发布，中间 JobRetry 不发布，且载荷与蜜柑模型对齐。"""
    import sys

    mikan_root = ROOT.parent / "mikan-subscribe"
    if str(mikan_root) not in sys.path:
        sys.path.insert(0, str(mikan_root))
    from mikan_subscribe.models import DeliveryFinishedEvent as MikanReceiptModel

    # 1) JobRetry 不发回执，重试成功后发 succeeded
    fake = Fake115()
    fake.libraries = [library(6, "tv", "10", display_path="/影视/番剧/日番")]
    fake.landing = {"20": [fake.file("601", "ep01.mkv", size=9000)]}
    client, handle, ops = await setup(monkeypatch, fake, override=6)
    ops.expected_sidecar = "tvshow.nfo"
    ops.busy = True
    note = {
        "link": MAGNET, "title": "葬送的芙莉莲", "media_type": "tv",
        "directory_name": "葬送的芙莉莲 (2023)", "season": 1, "episode": 38, "library_id": 6,
    }
    async with client:
        assert (await client.post(URL, json=note)).status_code == 202
    job = Job()
    data = await queued_input(db)
    with pytest.raises(JobRetry):
        await handle(job, data)
    assert ops.published_events == []  # 非终态不发回执

    ops.busy = False
    await handle(job, data)
    assert len(ops.published_events) == 1
    ev_name, payload = ops.published_events[0]
    assert ev_name == "pan-deliver.delivery-finished"
    assert payload.status == "succeeded"
    assert payload.job_id == "job-1"
    assert payload.btih == BTIH.lower()
    assert payload.season == 1 and payload.episode == 38
    assert payload.error == ""
    # 跨插件契约：蜜柑订阅侧模型可直接校验
    MikanReceiptModel.model_validate(payload.model_dump(mode="json"))

    # 2) failed 终态发 failed 回执
    fake_fail = Fake115()
    fake_fail.offline_error = True
    fake_fail.libraries = [library(6, "tv", "10")]
    _, handle_fail, ops_fail = await setup(monkeypatch, fake_fail, override=6)
    with pytest.raises(JobFailed):
        await handle_fail(Job(), data)
    assert len(ops_fail.published_events) == 1
    assert ops_fail.published_events[0][1].status == "failed"
    assert "OFFLINE_FAILED" in ops_fail.published_events[0][1].error

    # 3) cancelled 终态发 cancelled 回执
    class CancelJob(Job):
        async def raise_if_cancelled(self):
            raise JobCancelled("user cancelled")

    fake_cancel = Fake115()
    fake_cancel.libraries = [library(6, "tv", "10")]
    _, handle_cancel, ops_cancel = await setup(monkeypatch, fake_cancel, override=6)
    with pytest.raises(JobCancelled):
        await handle_cancel(CancelJob(), data)
    assert len(ops_cancel.published_events) == 1
    assert ops_cancel.published_events[0][1].status == "cancelled"


async def test_queued_job_cancelled_emits_receipt_once_idempotently(monkeypatch, db):
    """Job 在 queued 阶段被取消/回收/过期（未进 handler）仍发终态回执，且同一 job_id 严格幂等只发一次。"""
    fake = Fake115()
    fake.libraries = [library(6, "tv", "10", display_path="/影视/番剧/日番")]
    fake.expected_add_dir_id = None
    fake.landing = {"*": [fake.file("701", "ep38.mkv", size=9000)]}
    client, handle, ops = await setup(monkeypatch, fake, override=6)
    ops.expected_sidecar = "tvshow.nfo"
    receipts = handle._receipts

    # 1) 入队后从未进入 handler，直接被取消：巡检发现 cancelled 终态并补发回执，二次巡检不重复发
    note_q = {
        "link": MAGNET, "title": "葬送的芙莉莲", "media_type": "tv",
        "directory_name": "葬送的芙莉莲 (2023)", "season": 1, "episode": 38, "library_id": 6,
    }
    btih3 = "c" * 40
    note_ok = note_q | {"link": f"magnet:?xt=urn:btih:{btih3}", "episode": 40}
    async with client:
        resp = await client.post(URL, json=note_q)
        assert resp.status_code == 202
        queued_job_id = resp.json()["job_id"]
        resp2 = await client.post(URL, json=note_ok)
        assert resp2.status_code == 202
        ok_job_id = resp2.json()["job_id"]

    async with db.session() as session:
        row = (await session.execute(select(JobRow).where(JobRow.id == queued_job_id))).scalar_one()
        queued_payload = row.input_data
        ok_row = (await session.execute(select(JobRow).where(JobRow.id == ok_job_id))).scalar_one()
        ok_data = ok_row.input_data

    ops.jobs_state[queued_job_id] = {
        "id": queued_job_id,
        "status": "cancelled",
        "input_data": queued_payload,
        "error": "cancelled while queued",
    }
    ops.jobs_state[ok_job_id] = {
        "id": ok_job_id,
        "status": "queued",
        "input_data": ok_data,
    }
    assert await receipts.reconcile_once(ops) == 1
    assert await receipts.reconcile_once(ops) == 0  # 幂等：同一 job_id 不再重复发
    assert len(ops.published_events) == 1
    ev_name, payload = ops.published_events[0]
    assert ev_name == "pan-deliver.delivery-finished"
    assert payload.job_id == queued_job_id
    assert payload.status == "cancelled"
    assert payload.btih == BTIH.lower()
    assert payload.season == 1 and payload.episode == 38

    # 2) 重启后通过 jobs.list 接管活跃 queued 任务，随后被回收(404)也发 failed 且只发一次
    btih2 = "b" * 40
    payload_reaped = {
        "note": note_q | {"link": f"magnet:?xt=urn:btih:{btih2}", "episode": 39},
        "target_directory_id": "10",
        "library_id": 6,
    }
    ops.jobs_state["job-reaped"] = {"id": "job-reaped", "status": "queued", "input_data": payload_reaped}
    await receipts.seed_active_jobs(ops)
    del ops.jobs_state["job-reaped"]  # 模拟被宿主回收 404
    assert await receipts.reconcile_once(ops) == 1
    assert await receipts.reconcile_once(ops) == 0
    assert ops.published_events[-1][1].job_id == "job-reaped"
    assert ops.published_events[-1][1].status == "failed"
    assert ops.published_events[-1][1].btih == btih2

    # 3) handler 内部已成功发过回执的 job_id，即便后续巡检再查到也不会重复发第二次
    fake.task_info_hash = btih3
    job_ok = Job()
    job_ok.job_id = ok_job_id
    await handle(job_ok, ok_data)
    count_after_handle = len(ops.published_events)
    assert ops.published_events[-1][1].job_id == ok_job_id
    assert ops.published_events[-1][1].status == "succeeded"

    ops.jobs_state[ok_job_id] = {"id": ok_job_id, "status": "succeeded", "input_data": ok_data}
    receipts.track(ok_job_id, ok_data)
    assert await receipts.reconcile_once(ops) == 0
    assert len(ops.published_events) == count_after_handle


async def test_scan_retry_succeeds_on_retry_and_exhaustion_marks_succeeded_with_scan_error(monkeypatch, db, caplog):
    """扫库遇到 115 额度等失败时按 60/300/600s 退避重试；重试成功则正常完成，耗尽后标记 succeeded_with_scan_error 并告警。"""
    quota_msg = "「MIGroll」今天的后台调用额度已用到 70%"

    # 1) 前 2 次扫库失败，第 3 次成功恢复
    fake_ok = Fake115()
    fake_ok.libraries = [library(6, "tv", "10", display_path="/影视/番剧/日番")]
    fake_ok.expected_add_dir_id = None
    fake_ok.landing = {"*": [fake_ok.file("801", "ep01.mkv", size=9000)]}
    client_ok, handle_ok, ops_ok = await setup(monkeypatch, fake_ok, override=6, scan_retry_attempts=3)
    ops_ok.expected_sidecar = "tvshow.nfo"
    ops_ok.scan_errors = [
        OpsError(429, "QUOTA_LIMIT", quota_msg),
        OpsError(429, "QUOTA_LIMIT", quota_msg),
    ]
    note = {
        "link": MAGNET, "title": "葬送的芙莉莲", "media_type": "tv",
        "directory_name": "葬送的芙莉莲 (2023)", "season": 1, "episode": 1, "library_id": 6,
    }
    async with client_ok:
        assert (await client_ok.post(URL, json=note)).status_code == 202
    data_ok = await queued_input(db)
    job_ok = Job()
    job_ok.job_id = "job-scan-recover"

    with pytest.raises(JobRetry) as r1:
        await handle_ok(job_ok, data_ok)
    assert r1.value.code == "SCAN_RETRY" and r1.value.delay_seconds == 60
    assert ops_ok.published_events == []

    with pytest.raises(JobRetry) as r2:
        await handle_ok(job_ok, data_ok)
    assert r2.value.code == "SCAN_RETRY" and r2.value.delay_seconds == 300
    assert ops_ok.published_events == []

    res_ok = await handle_ok(job_ok, data_ok)
    assert res_ok["scan_triggered"] is True
    assert "scan_error" not in res_ok
    assert [ev[0] for ev in ops_ok.published_events] == ["pan-deliver.delivery-finished"]
    assert ops_ok.published_events[0][1].status == "succeeded"

    # 2) 连续失败耗尽 scan_retry_attempts=3（退避 60 / 300 / 600s）→ succeeded_with_scan_error + ERROR 日志 + scan-failed 通知事件
    fake_ex = Fake115()
    fake_ex.libraries = [library(6, "tv", "10", display_path="/影视/番剧/日番")]
    fake_ex.expected_add_dir_id = None
    fake_ex.landing = {"*": [fake_ex.file("802", "ep02.mkv", size=9000)]}
    client_ex, handle_ex, ops_ex = await setup(monkeypatch, fake_ex, override=6, scan_retry_attempts=3)
    ops_ex.expected_sidecar = "tvshow.nfo"
    ops_ex.scan_errors = [OpsError(429, "QUOTA_LIMIT", quota_msg) for _ in range(4)]
    btih_ex = "d" * 40
    fake_ex.task_info_hash = btih_ex
    note_ex = note | {"link": f"magnet:?xt=urn:btih:{btih_ex}", "episode": 2, "directory_name": "扫库失败测试"}
    async with client_ex:
        assert (await client_ex.post(URL, json=note_ex)).status_code == 202
    async with db.session() as session:
        rows = (await session.execute(select(JobRow).order_by(JobRow.created_at))).scalars().all()
        data_ex = rows[-1].input_data
    job_ex = Job()
    job_ex.job_id = "job-scan-exhaust"

    for expected_delay in (60, 300, 600):
        with pytest.raises(JobRetry) as retry_err:
            await handle_ex(job_ex, data_ex)
        assert retry_err.value.code == "SCAN_RETRY"
        assert retry_err.value.delay_seconds == expected_delay

    with caplog.at_level("ERROR"):
        res_ex = await handle_ex(job_ex, data_ex)

    assert res_ex["status"] == "succeeded_with_scan_error"
    assert res_ex["scan_triggered"] is False
    assert quota_msg in res_ex["scan_error"]
    assert quota_msg in caplog.text
    event_names = [ev[0] for ev in ops_ex.published_events]
    assert "pan-deliver.scan-failed" in event_names
    assert "pan-deliver.delivery-finished" in event_names
    scan_evt = next(ev[1] for ev in ops_ex.published_events if ev[0] == "pan-deliver.scan-failed")
    assert scan_evt.job_id == "job-scan-exhaust"
    assert scan_evt.library_id == 6
    assert scan_evt.attempts == 4
    assert quota_msg in scan_evt.error
    fin_evt = next(ev[1] for ev in ops_ex.published_events if ev[0] == "pan-deliver.delivery-finished")
    assert fin_evt.status == "succeeded"


async def test_staging_cleaner_safety_rules_and_retention(monkeypatch, caplog):
    """残留暂存清扫只删 _pan-deliver-staging 下已终态、满保留期且确认空的 job_* 目录，其余一律跳过。"""
    fake = Fake115()
    fake.tree["0"] = [fake.folder("50", "_pan-deliver-staging")]
    fake.tree["50"] = [
        fake.folder("601", "job_done_old"),
        fake.folder("602", "job_cancel_old"),
        fake.folder("603", "job_fail_old"),
        fake.folder("604", "job_giveup_old"),
        fake.folder("605", "job_nonempty"),
        fake.folder("606", "job_active_running"),
        fake.folder("607", "job_active_queued"),
        fake.folder("608", "job_unknown_404"),
        fake.folder("609", "job_recent"),
        fake.folder("610", "job_other_type"),
        fake.folder("611", "not_a_job_dir"),
        fake.file("612", "job_plain_file"),
    ]
    for cid in ("601", "602", "603", "604", "606", "607", "608", "609", "610", "611"):
        fake.tree[cid] = []
    fake.tree["605"] = [fake.file("9001", "still_here.mkv")]

    _, handle, ops = await setup(
        monkeypatch, fake, override=6, cleanup_stale_staging=True, staging_retention_minutes=60,
    )
    cleaner = handle._staging_cleaner
    cleaner._delete_gap = 0.0

    # now = 2026-12-08T12:00:00Z
    now_ts = 1796731200.0
    old_iso = "2026-12-08T10:00:00+00:00"     # 2 小时前（> 60 分钟）
    recent_iso = "2026-12-08T11:50:00+00:00"  # 10 分钟前（< 60 分钟）
    ops.jobs_state = {
        "job_done_old": {"id": "job_done_old", "job_type": "pan-deliver:deliver", "status": "succeeded", "finished_at": old_iso},
        "job_cancel_old": {"id": "job_cancel_old", "job_type": "pan-deliver:deliver", "status": "cancelled", "finished_at": old_iso},
        "job_fail_old": {"id": "job_fail_old", "job_type": "pan-deliver:deliver", "status": "failed", "finished_at": old_iso},
        "job_giveup_old": {"id": "job_giveup_old", "job_type": "pan-deliver:deliver", "status": "give_up", "updated_at": old_iso},
        "job_nonempty": {"id": "job_nonempty", "job_type": "pan-deliver:deliver", "status": "succeeded", "finished_at": old_iso},
        "job_active_running": {"id": "job_active_running", "job_type": "pan-deliver:deliver", "status": "running", "updated_at": old_iso},
        "job_active_queued": {"id": "job_active_queued", "job_type": "pan-deliver:deliver", "status": "queued", "updated_at": old_iso},
        "job_recent": {"id": "job_recent", "job_type": "pan-deliver:deliver", "status": "succeeded", "finished_at": recent_iso},
        "job_other_type": {"id": "job_other_type", "job_type": "other:job", "status": "succeeded", "finished_at": old_iso},
        "not_a_job_dir": {"id": "not_a_job_dir", "job_type": "pan-deliver:deliver", "status": "succeeded", "finished_at": old_iso},
    }

    with caplog.at_level("INFO"):
        res = await cleaner.sweep_once(ops, now=now_ts)

    assert res == {"deleted": 4, "skipped": 8, "aborted": False, "backoff_seconds": 0.0}
    remaining = {e["n"] for e in fake.tree["50"]}
    assert remaining == {
        "job_nonempty",
        "job_active_running",
        "job_active_queued",
        "job_unknown_404",
        "job_recent",
        "job_other_type",
        "not_a_job_dir",
        "job_plain_file",
    }
    assert "job_nonempty" in caplog.text and "非空" in caplog.text
    assert "job_unknown_404" in caplog.text

    # 关闭 cleanup_stale_staging 开关时不删任何目录
    fake_off = Fake115()
    fake_off.tree["0"] = [fake_off.folder("50", "_pan-deliver-staging")]
    fake_off.tree["50"] = [fake_off.folder("701", "job_done_old")]
    fake_off.tree["701"] = []
    _, handle_off, ops_off = await setup(
        monkeypatch, fake_off, override=6, cleanup_stale_staging=False, staging_retention_minutes=0,
    )
    ops_off.jobs_state = {"job_done_old": {"id": "job_done_old", "job_type": "pan-deliver:deliver", "status": "succeeded", "finished_at": old_iso}}
    assert handle_off._staging_cleaner.is_due(now_ts + 99999) is False
    res_off = await handle_off._staging_cleaner.sweep_once(ops_off, now=now_ts)
    assert res_off["deleted"] == 0
    assert [e["n"] for e in fake_off.tree["50"]] == ["job_done_old"]


async def test_staging_cleaner_rate_limit_backoff_and_max_deletes_cap(monkeypatch, caplog):
    """每轮受最大删除上限约束；遇到 115 限频（HTTP 405/429）立即中止本轮并逐级退避，下轮恢复。"""
    fake = Fake115()
    fake.tree["0"] = [fake.folder("50", "_pan-deliver-staging")]
    old_iso = "2026-12-08T08:00:00+00:00"
    now_ts = 1796731200.0
    job_ids = [f"job_stale_{i:02d}" for i in range(1, 9)]
    fake.tree["50"] = [fake.folder(str(800 + i), jid) for i, jid in enumerate(job_ids, 1)]
    for i in range(1, 9):
        fake.tree[str(800 + i)] = []

    _, handle, ops = await setup(
        monkeypatch, fake, override=6, cleanup_stale_staging=True, staging_retention_minutes=60,
    )
    cleaner = handle._staging_cleaner
    cleaner._delete_gap = 0.0
    ops.jobs_state = {
        jid: {"id": jid, "job_type": "pan-deliver:deliver", "status": "succeeded", "finished_at": old_iso}
        for jid in job_ids
    }

    # 1) 删除数量上限（默认每轮最多 5 个）：8 个只删前 5 个，剩 3 个留待下轮
    r1 = await cleaner.sweep_once(ops, now=now_ts)
    assert r1 == {"deleted": 5, "skipped": 0, "aborted": False, "backoff_seconds": 0.0}
    assert len(fake.tree["50"]) == 3
    assert cleaner.is_due(now_ts + 599) is False
    assert cleaner.is_due(now_ts + 600) is True

    # 2) 第 2 轮：第 1 次删除成功，第 2 次撞 HTTP 405 限频 → 立即中止并退避 600s（不继续打第 3 个）
    fake.recycle_responses = [None, httpx.Response(405, text="rate limited")]
    t2 = now_ts + 600.0
    with caplog.at_level("WARNING"):
        r2 = await cleaner.sweep_once(ops, now=t2)
    assert r2 == {"deleted": 1, "skipped": 0, "aborted": True, "backoff_seconds": 600.0}
    assert len(fake.tree["50"]) == 2
    assert cleaner.consecutive_failures == 1
    assert cleaner.is_due(t2 + 599) is False
    assert cleaner.is_due(t2 + 600) is True
    assert "限频" in caplog.text

    # 3) 第 3 轮：连续撞 HTTP 429 → 退避升级到 1800s
    fake.recycle_responses = [httpx.Response(429, text="too many requests")]
    t3 = t2 + 600.0
    r3 = await cleaner.sweep_once(ops, now=t3)
    assert r3 == {"deleted": 0, "skipped": 0, "aborted": True, "backoff_seconds": 1800.0}
    assert cleaner.consecutive_failures == 2
    assert cleaner.is_due(t3 + 1799) is False
    assert cleaner.is_due(t3 + 1800) is True

    # 4) 退避期满后恢复：把剩余 2 个清干净并归零连续失败计数
    t4 = t3 + 1800.0
    r4 = await cleaner.sweep_once(ops, now=t4)
    assert r4 == {"deleted": 2, "skipped": 0, "aborted": False, "backoff_seconds": 0.0}
    assert fake.tree["50"] == []
    assert cleaner.consecutive_failures == 0
