"""活动页「观看」视角接口（/playback/activity、设备注销）的测试。

成员越权由 tests/api/test_member_auth.py 的守护测试兜底（本路由挂
require_admin 且不在成员白名单），这里只测管理员视角的数据装配。
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from movieclaw_api.core.config import get_settings
from movieclaw_api.services.auth import reset_auth_state
from movieclaw_api.settings.store import reset_setting_store
from movieclaw_db.crypto import reset_secret_box
from movieclaw_db.engine import get_database
from movieclaw_db.models import (
    JellyfinDevice,
    Library,
    LibraryFile,
    MediaItem,
    MediaMetadata,
    PlaybackLog,
    PlaybackMetric,
    PlaybackState,
)
from movieclaw_db.models.base import utcnow
from movieclaw_playback import activity
from movieclaw_playback.events import ClientInfo


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    reset_setting_store()
    reset_secret_box()
    reset_auth_state()
    activity.reset()

    from movieclaw_api.app import create_app

    app = create_app()
    with TestClient(app, headers={"Accept-Language": "zh-Hans"}) as c:
        c.post(
            "/api/v1/auth/bootstrap",
            json={"username": "admin", "password": "s3cret-pass"},
        )
        yield c

    activity.reset()
    reset_setting_store()
    reset_secret_box()
    reset_auth_state()
    get_settings.cache_clear()


async def test_empty_snapshot(client: TestClient) -> None:
    """全新实例：两段实时数据都为空，但结构完整。"""
    resp = client.get("/api/v1/playback/activity")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data == {
        "sessions": [],
        "downloads": [],
        "hidden_session_count": 0,
        "hidden_download_count": 0,
    }


async def test_assembles_sessions(client: TestClient) -> None:
    """实时会话补齐媒体信息与文件规格；持 Jellyfin 凭据的会话标为可注销。"""
    async with get_database().session() as session:
        movie = MediaItem(
            kind="movie",
            tmdb_id=27205,
            title="盗梦空间",
            original_title="Inception",
            year=2010,
            aliases=[],
        )
        library = Library(name="电影库", kind="movie", root_paths=["/media/movies"])
        session.add_all([movie, library])
        await session.commit()
        session.add(MediaMetadata(media_item_id=movie.id, runtime_minutes=148))
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=movie.id,
                file_path="/media/movies/inception.mkv",
                size_bytes=28_000_000_000,
                container="mkv",
                resolution="2160p",
                video_codec="hevc",
                hdr="HDR10",
                bit_rate=45_000_000,
                duration_seconds=8880,
                source="scanned",
            )
        )
        session.add(
            JellyfinDevice(
                member_id=0,
                token="tok-1",
                device_id="dev-1",
                client="Infuse",
                device_name="客厅 Apple TV",
                version="8.0",
                last_seen_at=utcnow(),
            )
        )
        session.add(
            JellyfinDevice(
                member_id=0,
                token="tok-2",
                device_id="dev-2",
                client="VidHub",
                device_name="卧室 iPad",
                version="2.0",
            )
        )
        session.add(
            PlaybackState(
                member_id=0,
                media_item_id=movie.id,
                position_ms=1_000_000,
                play_count=1,
                last_played_at=utcnow(),
            )
        )
        await session.commit()
        movie_id = movie.id
        library_id = library.id

    unit = (movie_id, 0, 0)
    info = ClientInfo(
        name="Infuse", device_name="客厅 Apple TV", device_id="dev-1", version="8.0"
    )
    activity.report_start("dev-1", member_id=0, client=info, unit=unit)
    activity.report_progress(
        "dev-1", member_id=0, client=info, unit=unit, position_ms=1_200_000, paused=False
    )

    resp = client.get("/api/v1/playback/activity")
    assert resp.status_code == 200
    data = resp.json()["data"]

    assert len(data["sessions"]) == 1
    live = data["sessions"][0]
    assert live["member_name"] == "admin"
    assert live["device_name"] == "客厅 Apple TV"
    # 持 Jellyfin 设备凭据的会话可以注销
    assert live["revocable"] is True
    assert live["media"]["title"] == "盗梦空间"
    assert live["media"]["browsable"] is True
    # 详情页落点与文件规格来自在位台账行
    assert live["media"]["library_id"] == library_id
    assert live["file"]["resolution"] == "2160p"
    assert live["file"]["hdr"] == "HDR10"
    assert live["position_ms"] == 1_200_000
    assert live["duration_ms"] == 148 * 60_000
    assert live["progress_percent"] == 14
    # 本地台账文件：即使还没看到字节也是本地直连（上报先于取流是常态），
    # 速率此刻不可测 → null，而不是伪造成 0
    assert live["play_method"] == "local"
    assert live["rate_bytes_per_second"] is None
    # 快照只装页面渲染的实时数据：不再随轮询带回设备清单与最近观看
    assert set(data) == {
        "sessions",
        "downloads",
        "hidden_session_count",
        "hidden_download_count",
    }


async def test_download_connections_aggregate_per_file(client: TestClient) -> None:
    """同设备同文件的多条 Range 连接聚合为一条：速率与字节求和，不刷屏。"""
    async with get_database().session() as session:
        movie = MediaItem(
            kind="movie",
            tmdb_id=603,
            title="黑客帝国",
            original_title="The Matrix",
            year=1999,
            aliases=[],
        )
        session.add(movie)
        await session.commit()
        movie_id = movie.id

    info = ClientInfo(name="VidHub", device_name="iPad", device_id="dev-9", version="2.0")
    meters = [
        activity.register_stream(
            device_id="dev-9",
            kind=activity.STREAM_KIND_DOWNLOAD,
            member_id=0,
            unit=(movie_id, 0, 0),
            file_id=7,
            file_name="matrix.mkv",
            size_bytes=20_000,
            client=info,
        )
        for _ in range(3)
    ]
    for meter in meters:
        meter.add(1_000)

    data = client.get("/api/v1/playback/activity").json()["data"]
    assert len(data["downloads"]) == 1
    download = data["downloads"][0]
    assert download["connections"] == 3
    assert download["bytes_sent"] == 3_000
    assert download["media"]["title"] == "黑客帝国"
    # 三条连接都从 0 开始，最远位置就是单条已传量；20_000 字节的 5%
    assert download["position_bytes"] == 1_000
    assert download["progress_percent"] == 5


async def test_session_bytes_sent_spans_reconnects(client: TestClient) -> None:
    """已传输 = 已结束连接的累计 + 在服务连接的实时增量，换连接不归零。"""
    async with get_database().session() as session:
        movie = MediaItem(
            kind="movie",
            tmdb_id=27205,
            title="盗梦空间",
            original_title="Inception",
            year=2010,
            aliases=[],
        )
        library = Library(name="电影", kind="movie", root_paths=["/media/movies"])
        session.add_all([movie, library])
        await session.commit()
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=movie.id,
                file_path="/media/movies/inception.mkv",
                source="scanned",
                size_bytes=100_000,
            )
        )
        await session.commit()
        movie_id = movie.id

    unit = (movie_id, 0, 0)
    info = ClientInfo(
        name="Infuse", device_name="客厅 Apple TV", device_id="dev-3", version="8.0"
    )
    activity.report_start("dev-3", member_id=0, client=info, unit=unit)

    def _open() -> activity.StreamMeter:
        return activity.register_stream(
            device_id="dev-3",
            kind=activity.STREAM_KIND_PLAY,
            member_id=0,
            unit=unit,
            file_id=None,
            file_name="inception.mkv",
            size_bytes=100_000,
            client=info,
        )

    # 前两条 Range 连接已经结束（播放器 seek / 续拉缓冲换的连接）
    for sent in (30_000, 20_000):
        finished = _open()
        finished.add(sent)
        activity.unregister_stream(finished)
    live = _open()
    live.add(5_000)

    data = client.get("/api/v1/playback/activity").json()["data"]
    view = data["sessions"][0]
    assert view["bytes_sent"] == 55_000
    # 连接数仍是"当下在服务的条数"，与累计字节是两个读数
    assert view["connections"] == 1


async def test_strm_session_reports_remote_play_method(client: TestClient) -> None:
    """strm 网盘条目走 302 直链、流量不经过服务器：标注 remote 而非伪造速率。"""
    async with get_database().session() as session:
        movie = MediaItem(
            kind="movie",
            tmdb_id=157336,
            title="星际穿越",
            original_title="Interstellar",
            year=2014,
            aliases=[],
        )
        library = Library(name="网盘库", kind="movie", root_paths=["/media/cloud"])
        session.add_all([movie, library])
        await session.commit()
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=movie.id,
                file_path="/media/cloud/interstellar.strm",
                source="scanned",
            )
        )
        await session.commit()
        movie_id = movie.id

    info = ClientInfo(
        name="Infuse", device_name="客厅 Apple TV", device_id="dev-5", version="8.0"
    )
    activity.report_start("dev-5", member_id=0, client=info, unit=(movie_id, 0, 0))

    data = client.get("/api/v1/playback/activity").json()["data"]
    assert len(data["sessions"]) == 1
    assert data["sessions"][0]["play_method"] == "remote"
    assert data["sessions"][0]["rate_bytes_per_second"] is None


async def test_relayed_strm_session_reports_server_delivery(client: TestClient, tmp_path) -> None:
    """网盘条目由服务端换封装 / 转码时，字节经服务器：标注 local 并给出处理方式。"""
    from movieclaw_api.services.playback.session import TranscodeSession, get_session_manager
    from movieclaw_playback.decide import (
        AudioPlan,
        PlaybackPlan,
        PlaybackTier,
        VideoPlan,
    )

    async with get_database().session() as session:
        movie = MediaItem(
            kind="movie", tmdb_id=27205, title="盗梦空间", original_title="Inception", year=2010,
            aliases=[],
        )  # fmt: skip
        library = Library(name="网盘库", kind="movie", root_paths=["/media/cloud"])
        session.add_all([movie, library])
        await session.commit()
        row = LibraryFile(
            library_id=library.id,
            media_item_id=movie.id,
            file_path="/media/cloud/inception.strm",
            source="scanned",
        )
        session.add(row)
        await session.commit()
        movie_id, file_id = movie.id, row.id

    plan = PlaybackPlan(
        tier=PlaybackTier.REMUX,
        file_id=file_id,
        container="hls-fmp4",
        video=VideoPlan(action="copy", codec="h264"),
        audio=AudioPlan(action="copy", track_ref="embedded:0"),
        reason="MKV 容器已重封装为 fMP4",
    )
    manager = get_session_manager()
    manager._sessions["relay"] = TranscodeSession(
        id="relay", file_id=file_id, member_id=0, tier=PlaybackTier.REMUX,
        directory=tmp_path / "relay", start_ms=0, plan=plan, device_id="dev-6", state="ready",
    )  # fmt: skip
    try:
        info = ClientInfo(name="网页", device_name="Chrome", device_id="dev-6", version="1")
        activity.report_start("dev-6", member_id=0, client=info, unit=(movie_id, 0, 0))
        view = client.get("/api/v1/playback/activity").json()["data"]["sessions"][0]
        assert view["play_method"] == "local"
        assert view["delivery"]["mode"] != "direct"
    finally:
        manager._sessions.pop("relay", None)


async def test_download_progress_counts_resume_offset(client: TestClient) -> None:
    """断点续传：进度从 Range 起点续算，不把已下好的部分算回 0。"""
    async with get_database().session() as session:
        movie = MediaItem(
            kind="movie",
            tmdb_id=49026,
            title="蝙蝠侠：黑暗骑士崛起",
            original_title="The Dark Knight Rises",
            year=2012,
            aliases=[],
        )
        session.add(movie)
        await session.commit()
        movie_id = movie.id

    info = ClientInfo(name="Infuse", device_name="Apple TV", device_id="dev-7", version="8.0")
    meter = activity.register_stream(
        device_id="dev-7",
        kind=activity.STREAM_KIND_DOWNLOAD,
        member_id=0,
        unit=(movie_id, 0, 0),
        file_id=3,
        file_name="tdkr.mkv",
        size_bytes=10_000,
        client=info,
        start_offset=8_000,
    )
    meter.add(1_000)

    download = client.get("/api/v1/playback/activity").json()["data"]["downloads"][0]
    assert download["position_bytes"] == 9_000
    assert download["progress_percent"] == 90
    # 本次连接只传了 1000 字节，与"下载到哪"是两个读数
    assert download["bytes_sent"] == 1_000


async def test_revoke_device_drops_credential_and_live_session(client: TestClient) -> None:
    """注销设备：删凭据行 + 结束实时会话；再次注销给 404。"""
    async with get_database().session() as session:
        movie = MediaItem(
            kind="movie",
            tmdb_id=155,
            title="蝙蝠侠：黑暗骑士",
            original_title="The Dark Knight",
            year=2008,
            aliases=[],
        )
        session.add(movie)
        session.add(
            JellyfinDevice(
                member_id=0,
                token="tok-revoke",
                device_id="dev-revoke",
                client="Infuse",
                device_name="书房电视",
                version="8.0",
                last_seen_at=utcnow(),
            )
        )
        await session.commit()
        movie_id = movie.id

    info = ClientInfo(
        name="Infuse", device_name="书房电视", device_id="dev-revoke", version="8.0"
    )
    activity.report_start("dev-revoke", member_id=0, client=info, unit=(movie_id, 0, 0))
    assert len(client.get("/api/v1/playback/activity").json()["data"]["sessions"]) == 1

    resp = client.delete("/api/v1/playback/devices/dev-revoke")
    assert resp.status_code == 200
    assert "书房电视" in resp.json()["message"]

    data = client.get("/api/v1/playback/activity").json()["data"]
    # 凭据行与实时会话同时消失，不留一台"已注销却还在播"的幽灵设备
    assert data["sessions"] == []

    # 凭据确实失效：该 token 不再能通过 Jellyfin 设备鉴权
    async with get_database().session() as session:
        remaining = (
            await session.execute(
                select(JellyfinDevice).where(JellyfinDevice.device_id == "dev-revoke")
            )
        ).scalar_one_or_none()
    assert remaining is None

    assert client.delete("/api/v1/playback/devices/dev-revoke").status_code == 404


async def _seed_movie_in_library(
    *, title: str, tmdb_id: int, library_name: str, admin_visible: bool = True
) -> tuple[int, int]:
    """播一部电影进一个库，返回 (media_item_id, library_id)。"""
    async with get_database().session() as session:
        movie = MediaItem(
            kind="movie",
            tmdb_id=tmdb_id,
            title=title,
            original_title=title,
            year=2010,
            aliases=[],
        )
        library = Library(
            name=library_name,
            kind="movie",
            root_paths=[f"/media/{tmdb_id}"],
            admin_visible=admin_visible,
        )
        session.add_all([movie, library])
        await session.commit()
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=movie.id,
                file_path=f"/media/{tmdb_id}/{tmdb_id}.mkv",
                source="scanned",
                size_bytes=1_000,
                duration_seconds=6_000,
            )
        )
        await session.commit()
        return movie.id, library.id


@pytest.mark.parametrize(
    ("user_agent", "client_name", "device_name"),
    [
        (
            "MovieClaw-iOS/0.1.0 (iPhone18,4; iOS 26.0; build 7) CFNetwork/3860 Darwin/26.0.0",
            "MovieClaw iOS",
            "iPhone · iOS 26.0",
        ),
        (
            "MovieClaw-tvOS/0.1.0 (AppleTV14,1; tvOS 26.0; build 7)",
            "MovieClaw Apple TV",
            "Apple TV · tvOS 26.0",
        ),
        (
            # Mac 的机型位是 uname 的 arm64，认不出型号：设备名统一叫「Mac」
            "MovieClaw-macOS/0.1.0 (arm64; macOS 26.0; build 7) CFNetwork/3860 Darwin/26.0.0",
            "MovieClaw Mac",
            "Mac · macOS 26.0",
        ),
        (
            "MovieClaw-Android/0.1.0 (Pixel 9; Android 16; build 7)",
            "MovieClaw Android",
            "Pixel 9 · Android 16",
        ),
        (
            # Android TV 是独立客户端（docs/design/androidtv-app.md），不能被认成手机版
            "MovieClaw-AndroidTV/0.1.0 (BRAVIA 4K VH2; Android 12; build 1)",
            "MovieClaw Android TV",
            "BRAVIA 4K VH2 · Android 12",
        ),
        (
            # 鸿蒙的 osFullName 是 OpenHarmony-x.x.x.x，对外统一展示为 HarmonyOS
            "MovieClaw-HarmonyOS/0.1.0 (VDE-AL10; OpenHarmony-7.0.0.111; build 1)",
            "MovieClaw HarmonyOS",
            "VDE-AL10 · HarmonyOS 7.0.0.111",
        ),
    ],
)
async def test_native_app_progress_is_labelled_by_platform(
    client: TestClient, user_agent: str, client_name: str, device_name: str
) -> None:
    """原生 App 与网页共用上报接口：按 User-Agent 认出平台，活动页记成对应的客户端名
    （「MovieClaw iOS / Apple TV / Mac / Android / HarmonyOS」）并带 App 版本，
    而不是「MovieClaw Web · 浏览器」。"""
    movie_id, _ = await _seed_movie_in_library(title="盗梦空间", tmdb_id=27205, library_name="电影")
    resp = client.post(
        "/api/v1/playback/progress",
        json={"media_item_id": movie_id, "event": "start", "device_id": "app-abc"},
        headers={"User-Agent": user_agent},
    )
    assert resp.status_code == 200, resp.text

    live = client.get("/api/v1/playback/activity").json()["data"]["sessions"][0]
    assert live["client"] == client_name
    assert live["device_name"] == device_name
    assert live["client_version"] == "0.1.0"


async def test_web_player_progress_feeds_live_session(client: TestClient) -> None:
    """网页播放器的上报走与 Jellyfin 同一条服务：开始后立刻出现在「正在播放」，
    带浏览器推导的设备名；停止后从实时视图消失、留在播放记录。

    播放挂在这次网页登录的登录设备名下（``ld-<n>``，docs/design/login-devices.md），
    所以活动页上可以「注销此设备」——改造前网页播放用浏览器自报的 id，与任何
    凭证都对不上，永远注销不了。"""
    movie_id, library_id = await _seed_movie_in_library(
        title="盗梦空间", tmdb_id=27205, library_name="电影"
    )
    ua = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1"}

    resp = client.post(
        "/api/v1/playback/progress",
        json={"media_item_id": movie_id, "event": "start", "device_id": "browser-a"},
        headers=ua,
    )
    assert resp.status_code == 200, resp.text
    client.post(
        "/api/v1/playback/progress",
        json={
            "media_item_id": movie_id,
            "event": "progress",
            "position_ms": 600_000,
            "paused": True,
            "device_id": "browser-a",
        },
        headers=ua,
    )

    data = client.get("/api/v1/playback/activity").json()["data"]
    assert len(data["sessions"]) == 1
    live = data["sessions"][0]
    assert live["device_id"].startswith("ld-")
    assert live["client"] == "MovieClaw Web"
    assert live["device_name"] == "Safari · iPhone"
    assert live["member_name"] == "admin"
    assert live["position_ms"] == 600_000
    assert live["paused"] is True
    # 网页登录是一台登录设备：可注销
    assert live["revocable"] is True
    assert live["media"]["library_id"] == library_id

    client.post(
        "/api/v1/playback/progress",
        json={
            "media_item_id": movie_id,
            "event": "stop",
            "position_ms": 700_000,
            "device_id": "browser-a",
        },
        headers=ua,
    )
    data = client.get("/api/v1/playback/activity").json()["data"]
    assert data["sessions"] == []
    history = client.get("/api/v1/playback/history").json()["data"]
    assert [e["media"]["title"] for e in history["entries"]] == ["盗梦空间"]
    assert history["entries"][0]["end_position_ms"] == 700_000


async def test_scope_folds_live_sessions_outside_browsable_range(client: TestClient) -> None:
    """默认口径：落在超管不可浏览的库里的正在播放 / 正在下载折叠成计数；
    「全部」口径全量展示，但范围外记录标 browsable=false。"""
    hidden_id, hidden_library = await _seed_movie_in_library(
        title="隐藏之作", tmdb_id=1, library_name="私密库", admin_visible=False
    )
    shown_id, _ = await _seed_movie_in_library(
        title="公开之作", tmdb_id=2, library_name="公开库"
    )
    info = ClientInfo(name="Infuse", device_name="Apple TV", device_id="dev-h", version="8.0")
    activity.report_start("dev-h", member_id=0, client=info, unit=(hidden_id, 0, 0))
    activity.report_start(
        "dev-s",
        member_id=0,
        client=ClientInfo(name="Infuse", device_name="iPad", device_id="dev-s", version="8.0"),
        unit=(shown_id, 0, 0),
    )
    activity.register_stream(
        device_id="dev-h",
        kind=activity.STREAM_KIND_DOWNLOAD,
        member_id=0,
        unit=(hidden_id, 0, 0),
        file_id=None,
        file_name="hidden.mkv",
        size_bytes=1_000,
        client=info,
    )

    data = client.get("/api/v1/playback/activity").json()["data"]
    assert [s["media"]["title"] for s in data["sessions"]] == ["公开之作"]
    assert data["downloads"] == []
    assert data["hidden_session_count"] == 1
    assert data["hidden_download_count"] == 1

    data = client.get("/api/v1/playback/activity", params={"scope": "all"}).json()["data"]
    titles = {s["media"]["title"]: s["media"] for s in data["sessions"]}
    assert set(titles) == {"隐藏之作", "公开之作"}
    assert titles["隐藏之作"]["browsable"] is False
    assert titles["隐藏之作"]["library_id"] == hidden_library
    assert titles["公开之作"]["browsable"] is True
    assert data["downloads"][0]["media"]["browsable"] is False
    assert data["hidden_session_count"] == 0
    assert data["hidden_download_count"] == 0


async def test_end_playback_drops_live_session_and_signals_the_player(client: TestClient) -> None:
    """「结束播放」：实时会话立即消失；拒绝窗口内心跳带回退出信号、不重建会话；
    用户亲手重新开始即解除。凭据与观看进度都不动。"""
    movie_id, _ = await _seed_movie_in_library(
        title="盗梦空间", tmdb_id=27205, library_name="电影"
    )
    body = {"media_item_id": movie_id, "device_id": "browser-a"}
    client.post("/api/v1/playback/progress", json={**body, "event": "start"})
    client.post(
        "/api/v1/playback/progress",
        json={**body, "event": "progress", "position_ms": 300_000},
    )
    sessions = client.get("/api/v1/playback/activity").json()["data"]["sessions"]
    assert len(sessions) == 1
    device_id = sessions[0]["device_id"]

    # 没在播的设备：404
    assert (
        client.post("/api/v1/playback/activity/sessions/web-0-nobody/end").status_code == 404
    )
    resp = client.post(f"/api/v1/playback/activity/sessions/{device_id}/end")
    assert resp.status_code == 200, resp.text
    assert "已结束" in resp.json()["message"]
    assert client.get("/api/v1/playback/activity").json()["data"]["sessions"] == []

    # 拒绝窗口内：心跳照常落进度，但带回退出信号，且实时会话不被重建
    beat = client.post(
        "/api/v1/playback/progress",
        json={**body, "event": "progress", "position_ms": 320_000},
    ).json()["data"]
    assert beat["ended_by_admin"] is True
    assert beat["position_ms"] == 320_000
    assert client.get("/api/v1/playback/activity").json()["data"]["sessions"] == []
    # 停止上报不算「还在播」，不带信号
    stop = client.post(
        "/api/v1/playback/progress",
        json={**body, "event": "stop", "position_ms": 330_000},
    ).json()["data"]
    assert stop["ended_by_admin"] is False

    # 用户亲手重新开始播放：窗口解除，会话回到活动页
    start = client.post("/api/v1/playback/progress", json={**body, "event": "start"}).json()[
        "data"
    ]
    assert start["ended_by_admin"] is False
    assert len(client.get("/api/v1/playback/activity").json()["data"]["sessions"]) == 1


@pytest.fixture
def clock(monkeypatch):
    """播放日志写侧的墙钟：观看时长按两次上报的间隔封顶，模拟播放要让时间真的走。"""
    from movieclaw_api.services.playback import watch

    state = {"now": utcnow()}
    monkeypatch.setattr(watch, "utcnow", lambda: state["now"])

    def advance(seconds: float) -> None:
        state["now"] += timedelta(seconds=seconds)

    return advance


async def test_playback_log_records_each_session_and_feeds_stats(
    client: TestClient, clock
) -> None:
    """播放日志：一场一行，观看时长按进度增量累加、seek 跳过的不算；
    统计与记录接口从它出。"""
    movie_id, library_id = await _seed_movie_in_library(
        title="盗梦空间", tmdb_id=27205, library_name="电影"
    )
    body = {"media_item_id": movie_id, "device_id": "browser-a"}
    ua = {"User-Agent": "Mozilla/5.0 (Macintosh) Chrome/120.0"}

    def report(event: str, position_ms: int | None = None) -> None:
        payload = {**body, "event": event}
        if position_ms is not None:
            payload["position_ms"] = position_ms
        client.post("/api/v1/playback/progress", json=payload, headers=ua)

    report("start")
    for second in range(10, 80, 10):  # 每 10 秒一次心跳，看了 70 秒
        clock(10)
        report("progress", second * 1_000)
    # 5 秒后往前拖了一个小时：只算这 5 秒（外加 2 秒网络余量），拖过去的不算
    clock(5)
    report("progress", 3_635_000)
    clock(5)
    report("stop", 3_640_000)
    # 同一设备紧接着再开一次同一部片：新开一行，进行中
    report("start")

    history = client.get("/api/v1/playback/history").json()["data"]
    assert history["hidden_count"] == 0
    assert len(history["entries"]) == 2
    latest, first = history["entries"]
    assert first["media"]["title"] == "盗梦空间"
    assert first["media"]["library_id"] == library_id
    assert first["member_name"] == "admin"
    assert first["client"] == "MovieClaw Web"
    assert first["device_name"] == "Chrome · macOS"
    assert first["ended_at"] is not None
    assert first["watched_ms"] == 70_000 + 7_000 + 5_000
    assert first["end_position_ms"] == 3_640_000
    assert first["completed"] is False
    assert latest["ended_at"] is None  # 新一场进行中
    assert latest["watched_ms"] == 0

    stats = client.get(
        "/api/v1/playback/stats/watch", params={"days": 7, "tz_offset": 480}
    ).json()["data"]
    assert stats["days"] == 7
    # 刚开的那一场还没看满一分钟，不算场次（播放记录里照列）
    assert stats["current"] == {
        "plays": 1, "watched_ms": 82_000, "completed": 0, "active_members": 1
    }
    # 日志刚开始记：上一周期没有数据，前端据此显示「暂无上一周期数据」而不是 0%
    assert stats["previous_available"] is False
    assert stats["previous"]["plays"] == 0
    assert len(stats["previous_by_day"]) == 8
    assert len(stats["by_hour"]) == 7 and all(len(r) == 24 for r in stats["by_hour"])
    assert sum(sum(r) for r in stats["by_hour"]) == 82_000
    assert stats["by_member"] == [
        {"member_id": 0, "member_name": "admin", "plays": 1, "watched_ms": 82_000, "completed": 0}
    ]
    assert stats["by_client"] == [{"client": "MovieClaw Web", "plays": 1, "watched_ms": 82_000}]
    assert len(stats["by_day"]) == 8  # 7 天窗口按日补齐，含今天
    assert sum(day["plays"] for day in stats["by_day"]) == 1
    assert max(day["members"] for day in stats["by_day"]) == 1
    # 网页播放没上报过质量指标：档位分解为空，不伪造「直连 2 场」
    assert stats["by_tier"] == []
    assert len(stats["top_titles"]) == 1
    assert stats["top_titles"][0]["media"]["title"] == "盗梦空间"
    assert stats["top_titles"][0]["plays"] == 1
    assert stats["top_titles"][0]["members"] == 1
    assert [r["media"]["title"] for r in stats["favorites"]] == ["盗梦空间"]
    assert stats["previous_favorites"] == []


async def test_watched_time_is_capped_by_wall_clock(client: TestClient, clock) -> None:
    """观看时长不会超过真实流逝的时间：两分钟以内的来回拖动不算观看；心跳疏的
    客户端（一段正常播放超过两分钟才报一次）也不会被整段当成 seek 丢掉。"""
    movie_id, _ = await _seed_movie_in_library(title="盗梦空间", tmdb_id=27205, library_name="电影")

    def report(device: str, event: str, position_ms: int | None = None) -> None:
        payload = {"media_item_id": movie_id, "device_id": device, "event": event}
        if position_ms is not None:
            payload["position_ms"] = position_ms
        client.post("/api/v1/playback/progress", json=payload)

    # 59 秒里来回拖 30 次进度条，每次跳 100 秒：旧规则记了 15 分钟
    report("scrub", "start")
    for i in range(30):
        clock(2)
        report("scrub", "progress", 100_000 if i % 2 == 0 else 0)
    report("scrub", "stop", 0)

    # 心跳疏的播放器：开播后 5 分钟才报一次位置，正常播放的 5 分钟全算
    report("sparse", "start")
    clock(300)
    report("sparse", "progress", 300_000)
    clock(200)
    report("sparse", "stop", 500_000)

    entries = client.get("/api/v1/playback/history").json()["data"]["entries"]
    # 15 次往前拖，每次只记 2 秒间隔 + 2 秒余量
    assert sorted(e["watched_ms"] for e in entries) == [15 * 4_000, 500_000]


async def test_stats_ignore_glance_plays(client: TestClient) -> None:
    """点开就退的不算一场：不计场次、不计人数，也不会把这部片顶上最受欢迎。"""
    glance_id, _ = await _seed_movie_in_library(title="点开就退", tmdb_id=1, library_name="电影")
    watched_id, _ = await _seed_movie_in_library(title="认真看完", tmdb_id=2, library_name="剧集")
    now = utcnow()

    def log(member: int, item: int, watched_ms: int, *, completed: bool = False) -> PlaybackLog:
        return PlaybackLog(
            member_id=member, media_item_id=item, kind="movie", title="x", device_id=f"d{member}",
            client="Infuse", started_at=now - timedelta(hours=1), last_seen_at=now,
            ended_at=now, watched_ms=watched_ms, completed=completed,
        )

    async with get_database().session() as session:
        for member in (1, 2, 3):
            session.add(log(member, glance_id, 2_000))
            session.add(log(member, glance_id, 0))
        session.add(log(1, watched_id, 7_200_000, completed=True))
        # 续播点在 88%：最后一场只看了 40 秒，但它把片子看完了，照样算一场
        session.add(log(2, watched_id, 40_000, completed=True))
        await session.commit()

    stats = client.get("/api/v1/playback/stats/watch", params={"days": 7}).json()["data"]
    assert stats["current"] == {
        "plays": 2, "watched_ms": 7_240_000, "completed": 2, "active_members": 2
    }
    assert [r["media"]["title"] for r in stats["favorites"]] == ["认真看完"]
    assert [r["media"]["title"] for r in stats["top_titles"]] == ["认真看完"]
    # 播放记录是日志，每一行照列
    assert len(client.get("/api/v1/playback/history").json()["data"]["entries"]) == 8


async def test_finished_is_judged_from_how_far_and_how_much_was_watched(
    client: TestClient,
) -> None:
    """「看完」按这一场播到哪、实际看了多少现算，不看写侧的「已看翻转」：重看到片尾
    算看完；从开头拖到片尾不算；看半小时就拖到结尾算一场但不算看完。"""
    movie_id, _ = await _seed_movie_in_library(title="盗梦空间", tmdb_id=27205, library_name="电影")
    now = utcnow()  # 片长 6000 秒，片尾区从 5400 秒开始

    def log(member: int, start: int, end: int, watched: int, *, flipped: bool) -> PlaybackLog:
        return PlaybackLog(
            member_id=member, media_item_id=movie_id, kind="movie", title="x",
            device_id=f"d{member}", client="Infuse", started_at=now - timedelta(hours=member),
            last_seen_at=now, ended_at=now, start_position_ms=start, end_position_ms=end,
            watched_ms=watched, completed=flipped,
        )

    async with get_database().session() as session:
        # 重看一部早已看过的片子到片尾：已看不会再翻转，但这一场就是看完了
        session.add(log(1, 0, 5_900_000, 5_800_000, flipped=False))
        # 续播点在片尾区前一点，只看了 40 秒就进了片尾：看完，不足一分钟也算一场
        session.add(log(2, 5_350_000, 5_420_000, 40_000, flipped=True))
        # 从开头直接拖到片尾：已看翻转了，但只看了 5 秒——不算看完，也不算一场
        session.add(log(3, 0, 5_990_000, 5_000, flipped=True))
        # 看了半小时就拖到结尾：算一场，不算看完
        session.add(log(4, 0, 5_950_000, 1_800_000, flipped=True))
        await session.commit()

    stats = client.get("/api/v1/playback/stats/watch", params={"days": 7}).json()["data"]
    assert stats["current"] == {
        "plays": 3, "watched_ms": 7_640_000, "completed": 2, "active_members": 3
    }
    assert {r["member_id"]: r["completed"] for r in stats["by_member"]} == {1: 1, 2: 1, 4: 0}
    # 播放记录的「看完」同一口径
    entries = client.get("/api/v1/playback/history").json()["data"]["entries"]
    assert {e["watched_ms"]: e["completed"] for e in entries} == {
        5_800_000: True, 40_000: True, 5_000: False, 1_800_000: False
    }


async def test_resumed_segments_merge_into_one_viewing(client: TestClient) -> None:
    """接着上一段续播的几行合成一场：场次、看完、一分钟门槛都按整场判；时长按每行的
    设备记。隔太久或看完后重看另起一场。"""
    movie_id, _ = await _seed_movie_in_library(title="盗梦空间", tmdb_id=27205, library_name="电影")
    base = utcnow() - timedelta(days=1)  # 片长 6000 秒，片尾区从 5400 秒开始

    def seg(minute: int, start: int, end: int, watched: int, client: str) -> PlaybackLog:
        at = base + timedelta(minutes=minute)
        return PlaybackLog(
            member_id=1, media_item_id=movie_id, kind="movie", title="x", device_id=client,
            client=client, started_at=at, last_seen_at=at + timedelta(milliseconds=watched),
            ended_at=at + timedelta(milliseconds=watched), start_position_ms=start,
            end_position_ms=end, watched_ms=watched,
        )

    async with get_database().session() as session:
        session.add_all(
            [
                # 第一场：手机看 40 秒，十分钟后电视上接着看 40 秒——两行各不足一分钟，合起来算一场
                seg(0, 0, 40_000, 40_000, "iPhone"),
                seg(10, 40_000, 80_000, 40_000, "Apple TV"),
                # 第二场：起点对不上上一行的终点（跳到了 5300 秒），另起一场，看进片尾算看完
                seg(20, 5_300_000, 5_500_000, 200_000, "Apple TV"),
                # 第三场：上一行之后 4 小时才在同一位置接着看，隔太久，另起一场
                seg(260, 5_500_000, 5_600_000, 100_000, "Apple TV"),
                # 看完后重看：续播点清零从头播，另起一场；停在 200 秒、只看了 50 秒
                seg(300, 0, 200_000, 50_000, "iPhone"),
                # 片头 5% 以内停下不留续播点，下一段从 0 开始也算接着看——两行各不足一分钟，
                # 合起来 90 秒算一场
                seg(310, 0, 40_000, 40_000, "iPhone"),
            ]
        )
        await session.commit()

    stats = client.get("/api/v1/playback/stats/watch", params={"days": 7}).json()["data"]
    assert stats["current"] == {
        "plays": 4, "watched_ms": 470_000, "completed": 2, "active_members": 1
    }
    # 场次记在开始看的设备上，时长记在实际播放的设备上
    assert {r["client"]: (r["plays"], r["watched_ms"]) for r in stats["by_client"]} == {
        "iPhone": (2, 130_000), "Apple TV": (2, 340_000)
    }
    assert stats["top_titles"][0]["plays"] == 4


async def test_watch_time_is_spread_over_the_hours_it_spans(client: TestClient) -> None:
    """一场 23:30 到 01:30 的观看：热力图摊到 23、0、1 点，按天摊到前后两天。"""
    movie_id, _ = await _seed_movie_in_library(title="盗梦空间", tmdb_id=27205, library_name="电影")
    tz = timedelta(hours=8)
    local_midnight = (utcnow() + tz).replace(hour=0, minute=0, second=0, microsecond=0)
    midnight = local_midnight - timedelta(days=1) - tz  # 昨天零点（UTC）
    async with get_database().session() as session:
        session.add(
            PlaybackLog(
                member_id=0, media_item_id=movie_id, title="x", device_id="d",
                started_at=midnight - timedelta(minutes=30),
                last_seen_at=midnight + timedelta(minutes=90),
                ended_at=midnight + timedelta(minutes=90),
                start_position_ms=0, end_position_ms=7_200_000, watched_ms=7_200_000,
            )
        )
        await session.commit()

    stats = client.get(
        "/api/v1/playback/stats/watch", params={"days": 7, "tz_offset": 480}
    ).json()["data"]
    before, after = (local_midnight - timedelta(days=2)), (local_midnight - timedelta(days=1))
    assert stats["by_hour"][before.weekday()][23] == 1_800_000
    assert stats["by_hour"][after.weekday()][0] == 3_600_000
    assert stats["by_hour"][after.weekday()][1] == 1_800_000
    by_day = {d["date"]: d for d in stats["by_day"]}
    assert by_day[before.strftime("%Y-%m-%d")]["watched_ms"] == 1_800_000
    assert by_day[before.strftime("%Y-%m-%d")]["plays"] == 1  # 场次记在开始的那天
    assert by_day[after.strftime("%Y-%m-%d")]["watched_ms"] == 5_400_000
    assert by_day[after.strftime("%Y-%m-%d")]["plays"] == 0
    assert sum(sum(r) for r in stats["by_hour"]) == stats["current"]["watched_ms"]


async def test_share_guests_count_time_but_not_members(client: TestClient) -> None:
    """分享访客（-1 哨兵）的观看时长照算，「活跃成员」只数家里的账号。"""
    movie_id, _ = await _seed_movie_in_library(title="盗梦空间", tmdb_id=27205, library_name="电影")
    now = utcnow()
    async with get_database().session() as session:
        for member in (0, -1):
            session.add(
                PlaybackLog(
                    member_id=member, media_item_id=movie_id, title="x", device_id=f"d{member}",
                    started_at=now - timedelta(hours=1), last_seen_at=now, ended_at=now,
                    watched_ms=600_000,
                )
            )
        await session.commit()

    stats = client.get("/api/v1/playback/stats/watch", params={"days": 7}).json()["data"]
    assert stats["current"]["plays"] == 2
    assert stats["current"]["watched_ms"] == 1_200_000
    assert stats["current"]["active_members"] == 1
    assert {r["member_name"] for r in stats["by_member"]} == {"admin", "分享访客"}


async def test_tier_breakdown_ignores_lab_runs_and_glances(client: TestClient) -> None:
    """按播放方式与场次同一口径：故障注入实验台的实验、不到一分钟的都不算。"""
    async with get_database().session() as session:
        session.add_all(
            [
                PlaybackMetric(member_id=0, tier=0, watched_ms=600_000, lab_scenario="faultlab:x"),
                PlaybackMetric(member_id=0, tier=0, watched_ms=3_000),
                PlaybackMetric(member_id=0, tier=3, watched_ms=600_000),
            ]
        )
        await session.commit()

    stats = client.get("/api/v1/playback/stats/watch", params={"days": 7}).json()["data"]
    assert stats["by_tier"] == [{"tier": 3, "label": "硬件转码", "plays": 1}]


async def test_previous_period_needs_full_log_coverage(client: TestClient) -> None:
    """日志只覆盖上一周期的一部分时不做对照，否则得出「+949%」这种假涨幅。"""
    movie_id, _ = await _seed_movie_in_library(title="盗梦空间", tmdb_id=27205, library_name="电影")
    now = utcnow()

    async def seed(ago: timedelta) -> None:
        async with get_database().session() as session:
            session.add(
                PlaybackLog(
                    member_id=0, media_item_id=movie_id, title="x", device_id="d",
                    started_at=now - ago, last_seen_at=now - ago, ended_at=now - ago,
                    watched_ms=600_000,
                )
            )
            await session.commit()

    await seed(timedelta(days=1))
    await seed(timedelta(days=10))  # 落在上一周期（8～14 天前）里，但之前没有日志
    stats = client.get("/api/v1/playback/stats/watch", params={"days": 7}).json()["data"]
    assert stats["previous"]["plays"] == 1
    assert stats["previous_available"] is False

    await seed(timedelta(days=20))  # 日志早于上一周期开头：上期完整
    stats = client.get("/api/v1/playback/stats/watch", params={"days": 7}).json()["data"]
    assert stats["previous_available"] is True
    # 钻取到某个成员：覆盖仍看全表，这个成员上期没看是真实的 0
    stats = client.get(
        "/api/v1/playback/stats/watch", params={"days": 7, "member_id": 5}
    ).json()["data"]
    assert stats["previous_available"] is True
    assert stats["previous"]["plays"] == 0


async def test_favorite_title_counts_members_not_hours(client: TestClient) -> None:
    """最受欢迎按看过的人数排：三个人各看一遍的电影胜过一个人刷了很久的剧。"""
    movie_id, _ = await _seed_movie_in_library(
        title="疯狂动物城", tmdb_id=269149, library_name="电影"
    )
    show_id, _ = await _seed_movie_in_library(title="长剧", tmdb_id=1396, library_name="剧集")
    now = utcnow()

    def log(member: int, item: int, watched_ms: int, *, ago: timedelta) -> PlaybackLog:
        return PlaybackLog(
            member_id=member, media_item_id=item, kind="movie", title="x", device_id=f"d{member}",
            client="Infuse", started_at=now - ago, last_seen_at=now - ago, ended_at=now - ago,
            watched_ms=watched_ms,
        )

    async with get_database().session() as session:
        for member in (1, 2, 3):
            session.add(log(member, movie_id, 3_600_000, ago=timedelta(days=1)))
        session.add(log(1, show_id, 36_000_000, ago=timedelta(days=2)))
        # 上一周期只有那部剧一个人在看
        session.add(log(1, show_id, 3_600_000, ago=timedelta(days=10)))
        await session.commit()

    stats = client.get("/api/v1/playback/stats/watch", params={"days": 7}).json()["data"]
    assert stats["top_titles"][0]["media"]["title"] == "长剧"  # 时长榜
    assert [r["media"]["title"] for r in stats["favorites"]] == ["疯狂动物城", "长剧"]  # 人气
    assert stats["favorites"][0]["members"] == 3
    assert [r["media"]["title"] for r in stats["previous_favorites"]] == ["长剧"]


async def test_playback_history_pages_by_cursor_without_duplicates(client: TestClient) -> None:
    """游标翻页：按 (started_at, id) 往前走，翻页期间新追加的记录不会让旧行重复出现。"""
    movie_id, _ = await _seed_movie_in_library(title="盗梦空间", tmdb_id=27205, library_name="电影")
    now = utcnow()
    async with get_database().session() as session:
        for i in range(5):
            session.add(
                PlaybackLog(
                    member_id=0,
                    media_item_id=movie_id,
                    kind="movie",
                    title="盗梦空间",
                    device_id="dev",
                    client="Infuse",
                    # 两行同一时刻，逼出 (started_at, id) 的复合游标
                    started_at=now - timedelta(hours=i // 2),
                    last_seen_at=now,
                    ended_at=now,
                    watched_ms=1_000 * (i + 1),
                )
            )
        await session.commit()

    first = client.get("/api/v1/playback/history", params={"limit": 2}).json()["data"]
    assert [e["watched_ms"] for e in first["entries"]] == [2_000, 1_000]
    assert first["has_more"] is True
    cursor = first["next_cursor"]
    assert cursor is not None

    # 翻页途中又开了一场：offset 翻页会把它挤进第二页并让第 2 行重复，游标不会
    async with get_database().session() as session:
        session.add(
            PlaybackLog(
                member_id=0, media_item_id=movie_id, kind="movie", title="盗梦空间",
                device_id="dev", client="Infuse", started_at=now + timedelta(minutes=1),
                last_seen_at=now, ended_at=now, watched_ms=99_000,
            )
        )
        await session.commit()

    second = client.get(
        "/api/v1/playback/history", params={"limit": 2, "before": cursor}
    ).json()["data"]
    assert [e["watched_ms"] for e in second["entries"]] == [4_000, 3_000]
    third = client.get(
        "/api/v1/playback/history", params={"limit": 2, "before": second["next_cursor"]}
    ).json()["data"]
    assert [e["watched_ms"] for e in third["entries"]] == [5_000]
    assert third["has_more"] is False
    assert third["next_cursor"] is None


async def test_playback_log_respects_visibility_scope(client: TestClient) -> None:
    """记录与作品榜里落在超管不可浏览库的片名按口径折叠；聚合数不折叠。"""
    hidden_id, _ = await _seed_movie_in_library(
        title="隐藏之作", tmdb_id=1, library_name="私密库", admin_visible=False
    )
    # 超管自己浏览不到这个库，网页端也播不了；这条记录来自成员用 Jellyfin
    # 客户端的播放，直接落一行日志
    async with get_database().session() as session:
        session.add(
            PlaybackLog(
                member_id=0,
                media_item_id=hidden_id,
                kind="movie",
                title="隐藏之作",
                device_id="dev-h",
                client="Infuse",
                device_name="Apple TV",
                ended_at=utcnow(),
                end_position_ms=60_000,
                watched_ms=60_000,
            )
        )
        await session.commit()

    history = client.get("/api/v1/playback/history").json()["data"]
    assert history["entries"] == []
    assert history["hidden_count"] == 1
    stats = client.get("/api/v1/playback/stats/watch", params={"days": 7}).json()["data"]
    assert stats["current"]["plays"] == 1
    assert stats["top_titles"] == []
    assert stats["hidden_title_count"] == 1

    history = client.get("/api/v1/playback/history", params={"scope": "all"}).json()["data"]
    assert [e["media"]["title"] for e in history["entries"]] == ["隐藏之作"]
    assert history["entries"][0]["media"]["browsable"] is False
    stats = client.get(
        "/api/v1/playback/stats/watch", params={"days": 7, "scope": "all"}
    ).json()["data"]
    assert stats["top_titles"][0]["media"]["title"] == "隐藏之作"
    assert stats["hidden_title_count"] == 0


async def test_revoke_device_keeps_watch_history(client: TestClient) -> None:
    """注销设备不动观看记录：进度按账号保存，与设备凭据无关。"""
    async with get_database().session() as session:
        movie = MediaItem(
            kind="movie",
            tmdb_id=680,
            title="低俗小说",
            original_title="Pulp Fiction",
            year=1994,
            aliases=[],
        )
        session.add(movie)
        session.add(
            JellyfinDevice(member_id=0, token="tok-x", device_id="dev-x", client="Infuse")
        )
        await session.commit()
        session.add(
            PlaybackState(
                member_id=0,
                media_item_id=movie.id,
                position_ms=900_000,
                play_count=1,
                last_played_at=utcnow(),
            )
        )
        await session.commit()

    assert client.delete("/api/v1/playback/devices/dev-x").status_code == 200
    async with get_database().session() as session:
        states = list(
            (
                await session.execute(
                    select(PlaybackState).where(PlaybackState.media_item_id == movie.id)
                )
            ).scalars()
        )
    assert len(states) == 1
    assert states[0].position_ms == 900_000


async def test_unit_contexts_fetch_only_the_played_units(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """长剧回归：补齐一场播放的集名/片长/台账只按 (条目, 季, 集) 精确取行。

    曾经按条目整表拉分集与台账，几部几百集的剧就把几千行（带简介、音轨字幕
    JSON）水合进 ORM，15 条播放记录的接口从 10 毫秒涨到 140 毫秒以上，且卡的是
    整个事件循环——活动页「最近播放」偶尔打开特别卡的根源。用每条查询取回的行数
    守住：一个单元只该取条目、档案、那一集的分集行与台账行各一行。
    """
    from movieclaw_api.services.playback_activity import _load_unit_contexts
    from movieclaw_db.models import MediaEpisode

    episodes = 40
    async with get_database().session() as session:
        show = MediaItem(
            kind="tv", tmdb_id=1396, title="长剧", original_title="Long Show", year=2008, aliases=[]
        )
        library = Library(name="剧集库", kind="tv", root_paths=["/media/tv"])
        session.add_all([show, library])
        await session.commit()
        session.add(MediaMetadata(media_item_id=show.id, runtime_minutes=45))
        for e in range(1, episodes + 1):
            session.add(
                MediaEpisode(
                    media_item_id=show.id,
                    season_number=1,
                    episode_number=e,
                    name=f"第 {e} 集",
                    runtime_minutes=40 + e,
                )
            )
            session.add(
                LibraryFile(
                    library_id=library.id,
                    media_item_id=show.id,
                    season_number=1,
                    episode_number=e,
                    file_path=f"/media/tv/S01E{e:02d}.mkv",
                    source="scanned",
                    duration_seconds=2_000 + e,
                )
            )
        await session.commit()
        show_id = show.id

    unit = (show_id, 1, 7)
    fetched: list[int] = []
    async with get_database().session() as session:
        execute = session.execute

        async def counting(*args, **kwargs):
            rows = (await execute(*args, **kwargs)).all()
            fetched.append(len(rows))
            return rows

        monkeypatch.setattr(session, "execute", counting)
        contexts = await _load_unit_contexts(session, {unit}, set())
    # 条目 + 档案 + 这一集的分集行 + 这一集的台账行，别的集一行都不该进来
    assert fetched == [1, 1, 1, 1]

    ctx = contexts[unit]
    assert ctx.episode_title == "第 7 集"
    assert ctx.duration_ms == 2_007 * 1000
    assert ctx.file is not None and ctx.file.file_path == "/media/tv/S01E07.mkv"


# ---------------------------------------------------------------------------
# 播放方式标识（活动页「直连 / 转码」）：按设备在跑的会话分类，口径同播放诊断面板
# ---------------------------------------------------------------------------


def _fake_transcode(video, audio, *, hw=None, remote=False, worker=None, file_id=1, created=0.0):
    from types import SimpleNamespace

    from movieclaw_playback.decide import PlaybackPlan, PlaybackTier

    plan = PlaybackPlan(
        tier=PlaybackTier.HARDWARE_TRANSCODE, file_id=file_id, container="hls-fmp4",
        video=video, audio=audio, reason="浏览器不支持 HEVC",
    )
    return SimpleNamespace(
        plan=plan, hw_backend=hw, remote=remote, remote_worker_id=worker,
        file_id=file_id, created_at=created, device_id="dev", state="ready",
    )


def test_delivery_direct_when_no_session_and_none_for_cloud_link() -> None:
    from movieclaw_api.services.playback_activity import _delivery_view

    direct = _delivery_view(None, streaming=True)
    assert (direct.mode, direct.label) == ("direct", "直连")
    assert _delivery_view(None, streaming=False) is None


def test_delivery_labels_transcode_by_where_it_runs() -> None:
    from movieclaw_api.services.playback_activity import _delivery_view
    from movieclaw_playback.decide import AudioPlan, VideoPlan

    video = VideoPlan(action="transcode", codec="h264", height=1080, bitrate_cap_bps=8_000_000)
    audio = AudioPlan(action="copy")
    remote_session = _fake_transcode(video, audio, hw="videotoolbox", remote=True, worker="studio")
    remote = _delivery_view(remote_session, streaming=True)
    assert (remote.mode, remote.label) == ("transcode", "远程转码")
    assert remote.target == "1080p · H.264 · 8 Mbps"
    assert remote.executor == "远程 Worker「studio」 · Apple 芯片（VideoToolbox）"
    assert remote.reason == "浏览器不支持 HEVC"

    hardware = _delivery_view(_fake_transcode(video, audio, hw="qsv"), streaming=True)
    assert (hardware.label, hardware.executor) == ("硬件转码", "NAS · Intel 核显（QSV）")

    software = _delivery_view(_fake_transcode(video, audio), streaming=True)
    assert (software.label, software.executor) == ("软件转码", "NAS · 软件编码（CPU）")


def test_delivery_remux_and_audio_only() -> None:
    from movieclaw_api.services.playback_activity import _delivery_view
    from movieclaw_playback.decide import AudioPlan, VideoPlan

    copy = VideoPlan(action="copy")
    audio_plan = AudioPlan(action="transcode", codec="aac", downmix=True)
    audio = _delivery_view(_fake_transcode(copy, audio_plan), streaming=True)
    assert (audio.mode, audio.label) == ("audio", "音频转码")
    assert audio.target == "音频 → AAC · 降混立体声"
    remux = _delivery_view(_fake_transcode(copy, AudioPlan(action="copy")), streaming=True)
    assert (remux.mode, remux.label, remux.target) == ("remux", "重封装", None)


def test_pick_transcode_prefers_playing_file_then_newest() -> None:
    from movieclaw_api.services.playback_activity import _pick_transcode
    from movieclaw_playback.decide import AudioPlan, VideoPlan

    copy, audio = VideoPlan(action="copy"), AudioPlan(action="copy")
    old_same = _fake_transcode(copy, audio, file_id=7, created=1.0)
    new_other = _fake_transcode(copy, audio, file_id=8, created=5.0)
    assert _pick_transcode([old_same, new_other], 7) is old_same
    assert _pick_transcode([old_same, new_other], 99) is new_other
    assert _pick_transcode([], 7) is None
