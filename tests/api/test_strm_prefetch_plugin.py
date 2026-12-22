"""网盘规格预探插件（docs/design/plugin-strm-prefetch.md §5）。

真实应用 + 随带插件：探测打桩（不碰网络），验证调度——

- 启动 / 改设置后补探全部待探条目，跳过的格式不探，任务中心显示插件给的名字；
- 开始播放让这一季接下来几集插队：只改整库补探的顺序，不另建任务；没有待探网盘文件的条目什么都不做；
- 停用取消它的任务、事件不再触发；卸载后回到首播现探；恢复后接着补探。
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from movieclaw_api.core.config import get_settings
from movieclaw_api.services import durable_events
from movieclaw_api.services.media_probe import MediaSpec
from movieclaw_api.services.playback import strm_probe

pytestmark = pytest.mark.strm_prefetch

ID = "strm-prefetch"
SPEC = MediaSpec("1080p", "h264", None, 8, 30, 4_000_000)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'prefetch.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SITE_CONFIGS_DIR", str(tmp_path / "site-configs"))
    monkeypatch.setenv("MOVIECLAW_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    durable_events.reset_state()
    probed: list[str] = []

    def fake_probe(url, *args, **kwargs):
        probed.append(url)
        return SPEC

    monkeypatch.setattr(strm_probe, "probe_media", fake_probe)
    yield tmp_path, probed
    durable_events.reset_state()
    get_settings.cache_clear()


def make_client():
    from movieclaw_api.api.deps import require_login
    from movieclaw_api.app import create_app
    from movieclaw_api.services.auth import Principal

    app = create_app()
    who = Principal(kind="admin", name="tester", is_admin=True)
    app.dependency_overrides[require_login] = lambda: who
    return app, TestClient(app)


def wait_for(predicate, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("等待超时")


async def seed(root, episodes: int) -> dict:
    from movieclaw_db.engine import get_database
    from movieclaw_db.models import FileSource, FileState, LibraryFile, MediaItem
    from movieclaw_db.repositories.library_repo import LibraryRepository

    root.mkdir(parents=True, exist_ok=True)
    async with get_database().session() as session:
        library = await LibraryRepository(session).create(
            name="网盘", kind="tv", root_paths=[str(root)]
        )
        show = MediaItem(
            kind="tv", tmdb_id=200, title="测试剧集", original_title="Show", year=2024, aliases=[]
        )
        session.add(show)
        await session.commit()
        files = {}
        for n in range(1, episodes + 1):
            strm = root / f"S01E{n:02d}.strm"
            strm.write_text(f"https://pan.example.com/e{n}.mkv\n", encoding="utf-8")
            row = LibraryFile(
                library_id=library.id,
                media_item_id=show.id,
                season_number=1,
                episode_number=n,
                file_path=str(strm),
                size_bytes=1,
                source=FileSource.SCANNED,
                state=FileState.IN_PLACE,
                container="strm",
            )
            session.add(row)
            await session.commit()
            files[n] = row.id
        ts = root / "S02E01.strm"
        ts.write_text("https://pan.example.com/s2e1.ts\n", encoding="utf-8")
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=show.id,
                season_number=2,
                episode_number=1,
                file_path=str(ts),
                size_bytes=1,
                source=FileSource.SCANNED,
                state=FileState.IN_PLACE,
                container="strm",
            )
        )
        await session.commit()
        return {"library": library.id, "show": show.id, "files": files}


async def _legacy_item_job(media_item_id: int) -> None:
    from movieclaw_api.services import jobs
    from movieclaw_db.engine import get_database

    async with get_database().session() as session:
        await jobs.create_job(
            session,
            job_type=f"{ID}:item",
            input_data={"media_item_id": media_item_id, "season": 1, "limit": 2},
            origin="plugin",
        )
    jobs.wake_job_dispatcher()


def start_playback(client: TestClient, show: int, episode: int) -> None:
    reply = client.post(
        "/api/v1/playback/progress",
        json={
            "media_item_id": show,
            "season_number": 1,
            "episode_number": episode,
            "event": "start",
            "position_ms": 0,
        },
    )
    assert reply.status_code == 200, reply.text


def jobs_of(client: TestClient, job_type: str) -> list[dict]:
    reply = client.get("/api/v1/jobs", params={"job_type": job_type, "limit": 100})
    assert reply.status_code == 200, reply.text
    return reply.json()["data"]["items"]


def configure(client: TestClient, **values) -> None:
    reply = client.put(f"/api/v1/app/plugins/{ID}/settings", json={"values": values})
    assert reply.status_code == 200, reply.text


def test_backfills_pending_files_and_skips_slow_formats(env) -> None:
    tmp, probed = env
    app, client = make_client()
    with client:
        fiber = app.state.kernel.fiber(ID)
        assert fiber.state.value == "active", fiber.error
        plugin = next(
            p for p in client.get("/api/v1/app/plugins").json()["data"]["plugins"] if p["id"] == ID
        )
        assert plugin["tier"] == "official" and plugin["removable"] is True

        ids = client.portal.call(lambda: seed(tmp / "media", 3))
        # 改设置会按新设置重启插件：启动时发现有待探的，排一轮补探
        configure(client, interval_seconds=0.5)
        wait_for(lambda: len(probed) == 3)
        wait_for(lambda: [j["status"] for j in jobs_of(client, f"{ID}:backfill")] == ["succeeded"])
        [job] = jobs_of(client, f"{ID}:backfill")
        assert job["job_type_label"] == "网盘规格预探"
        assert job["result"]["probed"] == 3
        assert not any(url.endswith(".ts") for url in probed), "ts 默认不预探"
        pending = client.get("/api/v1/library-strm/pending").json()["data"]
        assert [i["container"] for i in pending["items"]] == ["ts"]

        # 探完了（剩下的 ts 不预探）：打开详情、开始播放都不再排任务
        client.get(f"/api/v1/libraries/{ids['library']}/items/{ids['show']}")
        start_playback(client, ids["show"], 1)
        time.sleep(0.5)
        assert len(jobs_of(client, f"{ID}:backfill")) == 1
        assert jobs_of(client, f"{ID}:item") == []

        # 升级前排下的旧插队任务：有处理器认领，直接收尾，不卡成「请更新」
        client.portal.call(lambda: _legacy_item_job(ids["show"]))
        wait_for(lambda: [j["status"] for j in jobs_of(client, f"{ID}:item")] == ["succeeded"])


def test_playback_jumps_the_queue_for_the_next_episodes(env) -> None:
    tmp, probed = env
    app, client = make_client()
    with client:
        ids = client.portal.call(lambda: seed(tmp / "media", 6))
        # 整库补探新入库的在前：先探第 6 集，歇一个间隔；这时播第 3 集 → 第 4、5 集插到前面
        configure(client, interval_seconds=3, next_episodes=2)
        wait_for(lambda: len(probed) == 1)
        assert probed[0] == "https://pan.example.com/e6.mkv"
        # 重复上报、随后打开详情都只记插队请求，不建任务；详情的插队排在播放的下一集后面
        start_playback(client, ids["show"], 3)
        start_playback(client, ids["show"], 3)
        for _ in range(5):
            client.get(f"/api/v1/libraries/{ids['library']}/items/{ids['show']}")
        wait_for(lambda: len(probed) == 3)
        assert probed[1:] == ["https://pan.example.com/e4.mkv", "https://pan.example.com/e5.mkv"]
        assert jobs_of(client, f"{ID}:item") == []
        [backfill] = jobs_of(client, f"{ID}:backfill")
        assert backfill["status"] == "running"


def test_disable_uninstall_and_restore(env) -> None:
    tmp, probed = env
    app, client = make_client()
    with client:
        kernel = app.state.kernel
        ids = client.portal.call(lambda: seed(tmp / "media", 4))
        configure(client, interval_seconds=30)
        wait_for(lambda: len(probed) == 1)

        reply = client.put(f"/api/v1/app/plugins/{ID}/enabled", json={"enabled": False})
        assert reply.status_code == 200, reply.text
        wait_for(
            lambda: (
                [j["status"] for j in jobs_of(client, f"{ID}:backfill")]
                in (["cancelled"], ["cancelling"])
            )
        )
        # 停用后打开详情不再插队，也不再排补探
        client.get(f"/api/v1/libraries/{ids['library']}/items/{ids['show']}")
        time.sleep(0.3)
        assert len(jobs_of(client, f"{ID}:backfill")) == 1

        reply = client.delete(f"/api/v1/app/plugins/{ID}/bundled")
        assert reply.status_code == 200, reply.text
        assert kernel.fiber(ID) is None
        assert [r["id"] for r in client.get("/api/v1/app/plugins").json()["data"]["removed"]] == [
            ID
        ]

        # 恢复：接着补探剩下的
        configure_after = client.post(f"/api/v1/app/plugins/{ID}/bundled/restore")
        assert configure_after.status_code == 200, configure_after.text
        configure(client, interval_seconds=0.5)
        wait_for(lambda: len(set(probed)) == 4)


async def seed_extra_show(
    root, library_id: int, *, tmdb_id: int, prefix: str, episodes: int
) -> int:
    from movieclaw_db.engine import get_database
    from movieclaw_db.models import FileSource, FileState, LibraryFile, MediaItem

    async with get_database().session() as session:
        show = MediaItem(
            kind="tv",
            tmdb_id=tmdb_id,
            title=f"剧集-{prefix}",
            original_title=prefix,
            year=2024,
            aliases=[],
        )
        session.add(show)
        await session.commit()
        for n in range(1, episodes + 1):
            strm = root / f"{prefix}_S01E{n:02d}.strm"
            strm.write_text(f"https://pan.example.com/{prefix}_e{n}.mkv\n", encoding="utf-8")
            session.add(
                LibraryFile(
                    library_id=library_id,
                    media_item_id=show.id,
                    season_number=1,
                    episode_number=n,
                    file_path=str(strm),
                    size_bytes=1,
                    source=FileSource.SCANNED,
                    state=FileState.IN_PLACE,
                    container="strm",
                )
            )
        await session.commit()
        assert show.id is not None
        return show.id


def test_on_demand_only_skips_startup_and_files_added_and_full_mode_resumes(
    env, monkeypatch
) -> None:
    import movieclaw_api.services.library.scan as scan_mod

    monkeypatch.setattr(scan_mod, "probe_media", lambda *_a, **_k: None)
    tmp, probed = env
    app, client = make_client()
    with client:
        ids = client.portal.call(lambda: seed(tmp / "media", 3))
        configure(client, on_demand_only=True, interval_seconds=0.5)
        time.sleep(0.5)
        assert probed == []
        assert jobs_of(client, f"{ID}:backfill") == []

        # 扫描入账新 strm：按需模式不自动排整库补探
        new_strm = tmp / "media" / "新剧.S01E01.strm"
        new_strm.write_text("https://pan.example.com/new_e1.mkv\n", encoding="utf-8")
        client.portal.call(scan_mod.scan_library, ids["library"])
        time.sleep(0.5)
        assert probed == []
        assert jobs_of(client, f"{ID}:backfill") == []

        # 切回默认全量模式（on_demand_only=False）：全库待探（3 + 1 个 mkv）会被补完
        configure(client, on_demand_only=False, interval_seconds=0.5)
        wait_for(lambda: len(probed) == 4)
        wait_for(lambda: [j["status"] for j in jobs_of(client, f"{ID}:backfill")] == ["succeeded"])
        assert "https://pan.example.com/new_e1.mkv" in probed


def test_on_demand_only_view_and_playback_without_full_library_scan(env) -> None:
    pending_calls: list[str | None] = []

    tmp, probed = env
    app, client = make_client()

    @app.middleware("http")
    async def record_pending_calls(request, call_next):
        if request.url.path == "/api/v1/library-strm/pending":
            pending_calls.append(request.query_params.get("media_item_id"))
        return await call_next(request)

    with client:
        ids = client.portal.call(lambda: seed(tmp / "media", 6))
        other_show = client.portal.call(
            lambda: seed_extra_show(
                tmp / "media", ids["library"], tmdb_id=201, prefix="other", episodes=2
            )
        )
        # 默认 next_episodes=1、on_view_limit=1
        pending_calls.clear()
        configure(client, on_demand_only=True, interval_seconds=0.5)
        time.sleep(0.4)
        assert probed == []
        assert jobs_of(client, f"{ID}:backfill") == []
        assert pending_calls == []

        # 1) 打开详情页：只探 1 个文件（e1），探完立即收尾，不扫全库、不排下一轮
        reply = client.get(f"/api/v1/libraries/{ids['library']}/items/{ids['show']}")
        assert reply.status_code == 200, reply.text
        wait_for(lambda: [j["status"] for j in jobs_of(client, f"{ID}:backfill")] == ["succeeded"])
        assert probed == ["https://pan.example.com/e1.mkv"]
        assert jobs_of(client, f"{ID}:backfill")[0]["result"] == {
            "probed": 1,
            "failed": 0,
            "remaining": 0,
        }
        time.sleep(0.4)
        assert len(jobs_of(client, f"{ID}:backfill")) == 1
        assert probed == ["https://pan.example.com/e1.mkv"]

        # 2) 播第 2 集：只探第 3 集（不是第 3、4 集），探完立即收尾
        start_playback(client, ids["show"], 2)
        wait_for(
            lambda: (
                len(jobs_of(client, f"{ID}:backfill")) == 2
                and all(j["status"] == "succeeded" for j in jobs_of(client, f"{ID}:backfill"))
            )
        )
        assert probed == [
            "https://pan.example.com/e1.mkv",
            "https://pan.example.com/e3.mkv",
        ]

        # 3) 播第 3 集：再探第 4 集
        start_playback(client, ids["show"], 3)
        wait_for(
            lambda: (
                len(jobs_of(client, f"{ID}:backfill")) == 3
                and all(j["status"] == "succeeded" for j in jobs_of(client, f"{ID}:backfill"))
            )
        )
        assert probed == [
            "https://pan.example.com/e1.mkv",
            "https://pan.example.com/e3.mkv",
            "https://pan.example.com/e4.mkv",
        ]

        # 全程未发生过不带 media_item_id 的全库 pending 查询
        assert pending_calls and all(mid == str(ids["show"]) for mid in pending_calls)
        # 另一部剧与本剧未点到的集仍保持待探（3 个剩余 mkv + 1 个 ts + 另一部剧 2 个 mkv = 6）
        pending_other = client.get(
            "/api/v1/library-strm/pending", params={"media_item_id": other_show}
        ).json()["data"]
        assert pending_other["total"] == 2
        pending_main = client.get(
            "/api/v1/library-strm/pending", params={"media_item_id": ids["show"]}
        ).json()["data"]
        assert pending_main["total"] == 4


def test_next_episodes_and_on_view_limit_boundaries(env) -> None:
    tmp, probed = env
    app, client = make_client()
    with client:
        ids = client.portal.call(lambda: seed(tmp / "media", 8))
        show_b = client.portal.call(
            lambda: seed_extra_show(
                tmp / "media", ids["library"], tmdb_id=202, prefix="b", episodes=6
            )
        )

        # 配置边界校验：超出 1–5 / 1–10 拒绝
        for bad in (
            {"next_episodes": 0},
            {"next_episodes": 6},
            {"on_view_limit": 0},
            {"on_view_limit": 11},
        ):
            bad_reply = client.put(f"/api/v1/app/plugins/{ID}/settings", json={"values": bad})
            assert bad_reply.status_code in (400, 422), (bad, bad_reply.text)

        # on_view_limit=5, next_episodes=3
        configure(
            client,
            on_demand_only=True,
            interval_seconds=0.5,
            on_view_limit=5,
            next_episodes=3,
        )

        # 打开 Show A 详情：正好探前 5 集（e1..e5），然后立即收尾
        reply = client.get(f"/api/v1/libraries/{ids['library']}/items/{ids['show']}")
        assert reply.status_code == 200, reply.text
        wait_for(lambda: [j["status"] for j in jobs_of(client, f"{ID}:backfill")] == ["succeeded"])
        assert probed == [f"https://pan.example.com/e{n}.mkv" for n in range(1, 6)]

        # 播放 Show B 第 1 集（next_episodes=3）：正好探 b_e2..b_e4，b_e1/b_e5/b_e6 不碰
        start_playback(client, show_b, 1)
        wait_for(
            lambda: (
                len(jobs_of(client, f"{ID}:backfill")) == 2
                and all(j["status"] == "succeeded" for j in jobs_of(client, f"{ID}:backfill"))
            )
        )
        assert probed[5:] == [f"https://pan.example.com/b_e{n}.mkv" for n in (2, 3, 4)]

        pending_b = client.get(
            "/api/v1/library-strm/pending", params={"media_item_id": show_b}
        ).json()["data"]
        assert pending_b["total"] == 3


def test_on_demand_round_seconds_reschedules_only_when_jumps_remain(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from movieclaw_plugins.strm_prefetch import strm_prefetch as mod

    class FakeContext:
        def __init__(self, config: mod.Config) -> None:
            self.config = config
            self.spawned: list[str] = []

        def use(self, _key):
            return SimpleNamespace(scoped=lambda _ctx: SimpleNamespace())

        def task(self, coro, *, name: str):
            self.spawned.append(name)
            coro.close()

    class FakeJobContext:
        async def raise_if_cancelled(self) -> None:
            return None

        async def cancel_requested(self) -> bool:
            return False

        async def update_progress(self, **_kwargs) -> None:
            return None

    async def run() -> None:
        # 1) 跑满 ROUND_SECONDS 且插队仍有剩余：照旧排下一轮
        ctx1 = FakeContext(mod.Config(on_demand_only=True, interval_seconds=0.5))
        p1 = mod._Prefetch(ctx1)  # type: ignore[arg-type]
        files = [101, 102, 103]
        pending_filters: list[dict] = []

        async def fake_pending(limit: int, **filters):
            pending_filters.append(filters)
            items = [{"file_id": fid, "season": 1, "episode": i + 1} for i, fid in enumerate(files)]
            return {"items": items[:limit], "total": len(items), "next_cursor": None}

        async def fake_probe(file_id: int):
            files.remove(file_id)
            return {"status": "probed"}

        async def no_pause(_context):
            return None

        p1.pending = fake_pending  # type: ignore[method-assign]
        p1.probe = fake_probe  # type: ignore[method-assign]
        p1._pause = no_pause  # type: ignore[method-assign]
        p1.jumps = [mod._Jump(media_item_id=1, season=1, after_episode=None, remaining=3, rank=2)]

        # 第一次循环判断时间未超时，探完 1 个后第二次判断已到点
        ticks = iter([0.0, 0.1, mod.ROUND_SECONDS + 1.0])
        monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
        res1 = await p1._backfill_round(FakeJobContext())
        assert res1 == {"probed": 1, "failed": 0, "remaining": "more"}
        assert ctx1.spawned == ["next-round"]
        assert len(p1.jumps) == 1 and p1.jumps[0].remaining == 2
        assert all(f.get("media_item_id") == 1 for f in pending_filters)

        # 2) 跑满 ROUND_SECONDS 但插队刚好全部探完：不再排下一轮，直接收尾
        ctx2 = FakeContext(mod.Config(on_demand_only=True, interval_seconds=0.5))
        p2 = mod._Prefetch(ctx2)  # type: ignore[arg-type]
        files2 = [201]

        async def fake_pending2(limit: int, **filters):
            items = [{"file_id": fid, "season": 1, "episode": 1} for fid in files2]
            return {"items": items[:limit], "total": len(items), "next_cursor": None}

        async def fake_probe2(file_id: int):
            files2.remove(file_id)
            return {"status": "probed"}

        p2.pending = fake_pending2  # type: ignore[method-assign]
        p2.probe = fake_probe2  # type: ignore[method-assign]
        p2._pause = no_pause  # type: ignore[method-assign]
        p2.jumps = [mod._Jump(media_item_id=2, season=1, after_episode=None, remaining=1, rank=2)]

        ticks2 = iter([0.0, 0.1, mod.ROUND_SECONDS + 1.0])
        monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: next(ticks2)))
        res2 = await p2._backfill_round(FakeJobContext())
        assert res2 == {"probed": 1, "failed": 0, "remaining": 0}
        assert ctx2.spawned == []
        assert p2.jumps == []

        # 3) 插队队列本就为空：不查 pending、不排下一轮，立即返回
        ctx3 = FakeContext(mod.Config(on_demand_only=True, interval_seconds=0.5))
        p3 = mod._Prefetch(ctx3)  # type: ignore[arg-type]
        called = False

        async def fail_if_called(*_a, **_k):
            nonlocal called
            called = True
            return {"items": [], "total": 0, "next_cursor": None}

        p3.pending = fail_if_called  # type: ignore[method-assign]
        ticks3 = iter([0.0, 0.1])
        monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: next(ticks3)))
        res3 = await p3._backfill_round(FakeJobContext())
        assert res3 == {"probed": 0, "failed": 0, "remaining": 0}
        assert not called
        assert ctx3.spawned == []

    asyncio.run(run())


def test_next_jump_serializes_concurrent_jumps_without_losing_targets() -> None:
    import asyncio
    from types import SimpleNamespace

    from movieclaw_plugins.strm_prefetch import strm_prefetch as mod

    class FakeContext:
        def __init__(self) -> None:
            self.config = mod.Config(on_demand_only=True, interval_seconds=0.5)

        def use(self, _key):
            return SimpleNamespace(scoped=lambda _ctx: SimpleNamespace())

    async def run() -> None:
        # 1) _next_jump 正在 await pending 时切集：新插队不能被旧请求的 pop(0) 误删
        p1 = mod._Prefetch(FakeContext())  # type: ignore[arg-type]
        p1.running = True
        p1.jumps = [mod._Jump(media_item_id=1, season=1, after_episode=1, remaining=1, rank=0)]
        in_pending = asyncio.Event()
        release_pending = asyncio.Event()
        probed_ids: set[int] = set()

        async def fake_pending1(limit: int, *, cursor: str | None = None, **filters):
            if not in_pending.is_set():
                in_pending.set()
                await release_pending.wait()
            items = [
                {"file_id": ep, "season": 1, "episode": ep}
                for ep in range(1, 10)
                if ep not in probed_ids
            ]
            return {"items": items[:limit], "total": len(items), "next_cursor": None}

        p1.pending = fake_pending1  # type: ignore[method-assign]
        next_task = asyncio.create_task(p1._next_jump())
        await in_pending.wait()
        jump_task = asyncio.create_task(
            p1.jump(1, season=1, after_episode=5, limit=2, rank=mod.ON_PLAYBACK_RANK)
        )
        await asyncio.sleep(0)
        release_pending.set()
        first = await next_task
        await jump_task
        assert first == 2
        probed_ids.add(first)
        assert [(j.after_episode, j.remaining) for j in p1.jumps] == [(5, 2)]
        second = await p1._next_jump()
        assert second == 6
        probed_ids.add(second)
        third = await p1._next_jump()
        assert third == 7
        assert p1.jumps == []

        # 2) _next_jump 当前目标无待探集期间新插队到达：旧目标被丢弃后应立即服务新插队
        p2 = mod._Prefetch(FakeContext())  # type: ignore[arg-type]
        p2.running = True
        p2.jumps = [mod._Jump(media_item_id=1, season=1, after_episode=10, remaining=1, rank=0)]
        in_pending2 = asyncio.Event()
        release_pending2 = asyncio.Event()

        async def fake_pending2(limit: int, *, cursor: str | None = None, **filters):
            if filters.get("media_item_id") == 1:
                in_pending2.set()
                await release_pending2.wait()
                return {"items": [], "total": 0, "next_cursor": None}
            return {
                "items": [{"file_id": 202, "season": 1, "episode": 2}],
                "total": 1,
                "next_cursor": None,
            }

        p2.pending = fake_pending2  # type: ignore[method-assign]
        next_task2 = asyncio.create_task(p2._next_jump())
        await in_pending2.wait()
        jump_task2 = asyncio.create_task(
            p2.jump(2, season=1, after_episode=1, limit=1, rank=mod.ON_PLAYBACK_RANK)
        )
        await asyncio.sleep(0)
        release_pending2.set()
        picked = await next_task2
        await jump_task2
        assert picked == 202
        assert p2.jumps == []

        # 3) _next_jump 执行期间同 key 再次插队：新请求不能被旧对象消耗完后误删
        p3 = mod._Prefetch(FakeContext())  # type: ignore[arg-type]
        p3.running = True
        p3.jumps = [mod._Jump(media_item_id=1, season=1, after_episode=3, remaining=1, rank=0)]
        in_pending3 = asyncio.Event()
        release_pending3 = asyncio.Event()

        async def fake_pending3(limit: int, *, cursor: str | None = None, **filters):
            if not in_pending3.is_set():
                in_pending3.set()
                await release_pending3.wait()
            return {
                "items": [{"file_id": 4, "season": 1, "episode": 4}],
                "total": 1,
                "next_cursor": None,
            }

        p3.pending = fake_pending3  # type: ignore[method-assign]
        next_task3 = asyncio.create_task(p3._next_jump())
        await in_pending3.wait()
        jump_task3 = asyncio.create_task(
            p3.jump(1, season=1, after_episode=3, limit=2, rank=mod.ON_PLAYBACK_RANK)
        )
        await asyncio.sleep(0)
        release_pending3.set()
        assert await next_task3 == 4
        await jump_task3
        assert [(j.after_episode, j.remaining) for j in p3.jumps] == [(3, 2)]

        # 4) 补探未运行时连续触发切集：后触发的切集排在前面，不被先触发的慢查询覆盖
        p4 = mod._Prefetch(FakeContext())  # type: ignore[arg-type]
        p4.running = False
        backfill_calls = 0

        async def fake_pending4(limit: int, *, cursor: str | None = None, **filters):
            await asyncio.sleep(0.01)
            return {
                "items": [{"file_id": 1, "season": 1, "episode": 1}],
                "total": 1,
                "next_cursor": None,
            }

        async def fake_backfill4(*, after: str | None = None):
            nonlocal backfill_calls
            backfill_calls += 1

        p4.pending = fake_pending4  # type: ignore[method-assign]
        p4.backfill = fake_backfill4  # type: ignore[method-assign]
        t_ep1 = asyncio.create_task(
            p4.jump(1, season=1, after_episode=1, limit=1, rank=mod.ON_PLAYBACK_RANK)
        )
        t_ep5 = asyncio.create_task(
            p4.jump(1, season=1, after_episode=5, limit=1, rank=mod.ON_PLAYBACK_RANK)
        )
        await asyncio.gather(t_ep1, t_ep5)
        assert [j.after_episode for j in p4.jumps] == [5, 1]
        assert backfill_calls == 2

    asyncio.run(run())


def test_next_jump_paginates_beyond_200_episodes() -> None:
    import asyncio
    from types import SimpleNamespace

    from movieclaw_plugins.strm_prefetch import strm_prefetch as mod

    class FakeContext:
        def __init__(self) -> None:
            self.config = mod.Config(on_demand_only=True, interval_seconds=0.5)

        def use(self, _key):
            return SimpleNamespace(scoped=lambda _ctx: SimpleNamespace())

    async def run() -> None:
        p = mod._Prefetch(FakeContext())  # type: ignore[arg-type]
        # 模拟 450 集，且第 201..250 集位置夹着一页全被过滤掉的空页，验证 cursor 翻页与空页跳过
        probed: set[int] = set()
        seen_cursors: list[str | None] = []

        async def fake_call(operation: str, **arguments):
            assert operation == "library.strm.list-pending"
            assert arguments["limit"] == 200
            cursor = arguments.get("cursor")
            seen_cursors.append(cursor)
            if cursor is None:
                items = [
                    {"file_id": ep, "season": 1, "episode": ep}
                    for ep in range(1, 201)
                    if ep not in probed
                ]
                return {"items": items, "total": 450 - len(probed), "next_cursor": "200"}
            if cursor == "200":
                # 整页都是被跳过的容器：items 为空但仍有 next_cursor
                return {"items": [], "total": 450 - len(probed), "next_cursor": "250"}
            if cursor == "250":
                items = [
                    {"file_id": ep, "season": 1, "episode": ep}
                    for ep in range(201, 401)
                    if ep not in probed
                ]
                return {"items": items, "total": 450 - len(probed), "next_cursor": "450"}
            if cursor == "450":
                items = [
                    {"file_id": ep, "season": 1, "episode": ep}
                    for ep in range(401, 451)
                    if ep not in probed
                ]
                return {"items": items, "total": 450 - len(probed), "next_cursor": None}
            raise AssertionError(f"unexpected cursor: {cursor}")

        p.call = fake_call  # type: ignore[method-assign]
        p.jumps = [mod._Jump(media_item_id=1, season=1, after_episode=405, remaining=2, rank=0)]

        first = await p._next_jump()
        assert first == 406
        probed.add(first)
        assert seen_cursors == [None, "200", "250", "450"]

        second = await p._next_jump()
        assert second == 407
        probed.add(second)
        assert p.jumps == []

        # 播放最后一集（450）：完整翻到尾页后返回 None 并丢弃插队，不死循环
        p.jumps = [mod._Jump(media_item_id=1, season=1, after_episode=450, remaining=1, rank=0)]
        assert await p._next_jump() is None
        assert p.jumps == []

    asyncio.run(run())


def test_long_series_pagination_and_rapid_episode_switch_e2e(env) -> None:
    tmp, probed = env
    app, client = make_client()
    with client:
        ids = client.portal.call(lambda: seed(tmp / "media", 1))
        long_show = client.portal.call(
            lambda: seed_extra_show(
                tmp / "media", ids["library"], tmdb_id=203, prefix="long", episodes=215
            )
        )
        configure(client, on_demand_only=True, interval_seconds=0.5, next_episodes=2)

        # 1) 播放第 205 集（超过单页 200 集上限）：应翻页找到并预探第 206、207 集
        start_playback(client, long_show, 205)
        wait_for(lambda: [j["status"] for j in jobs_of(client, f"{ID}:backfill")] == ["succeeded"])
        assert probed == [
            "https://pan.example.com/long_e206.mkv",
            "https://pan.example.com/long_e207.mkv",
        ]

        # 2) 连续快速切集（208 -> 210 -> 212）：最终切集目标（213、214）不应丢失
        start_playback(client, long_show, 208)
        start_playback(client, long_show, 210)
        start_playback(client, long_show, 212)
        wait_for(
            lambda: (
                "https://pan.example.com/long_e213.mkv" in probed
                and "https://pan.example.com/long_e214.mkv" in probed
            )
        )
        wait_for(lambda: all(j["status"] == "succeeded" for j in jobs_of(client, f"{ID}:backfill")))
        assert "https://pan.example.com/long_e213.mkv" in probed
        assert "https://pan.example.com/long_e214.mkv" in probed
