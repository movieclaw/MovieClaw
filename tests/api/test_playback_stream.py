"""网页播放器取流端点测试（docs/design/web-player.md §4.7）。

覆盖的是 HTTP 边界上真正会出事的地方：**签名 token 的每一种不符**、
**路径穿越**、会话归属隔离、Range 直出、strm 重定向、并发拒绝、以及
「开会话 → 拉 playlist → 取分片 → 心跳 → 停止」的完整链路。

转码进程用假 ffmpeg（一段 python 脚本）替身，所以这些用例不需要系统里有
ffmpeg，也能进 CI 的默认门禁。真 ffmpeg 的验证在
``tests/playback/test_transcode_integration.py``。
"""

from __future__ import annotations

import asyncio
import errno
import itertools
import re
import threading
import time
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from movieclaw_api.api.routes import playback as routes_playback
from movieclaw_api.api.routes import transcode_worker as routes_transcode_worker
from movieclaw_api.api.routes.transcode_worker import put_transcode_artifact
from movieclaw_api.core.config import get_settings
from movieclaw_api.services import media_extract
from movieclaw_api.services.auth import reset_auth_state
from movieclaw_api.services.library.bluray import DISC_PLAYLIST_VERSION
from movieclaw_api.services.playback import session as session_mod
from movieclaw_api.services.playback.ffmpeg_args import (
    VAAPI_TONEMAP,
    TranscodeCommand,
    register_native_tonemap,
)
from movieclaw_api.services.playback.remote_signing import issue_remote_grant
from movieclaw_api.services.playback.remote_worker import get_remote_worker_registry
from movieclaw_api.services.playback.session import (
    get_session_manager,
    reset_session_manager,
)
from movieclaw_api.services.playback.signing import issue_stream_token, verify_stream_token
from movieclaw_api.settings.store import reset_setting_store
from movieclaw_db.crypto import reset_secret_box
from movieclaw_db.engine import get_database
from movieclaw_db.models import FileSource, FileState, LibraryFile, MediaItem
from movieclaw_db.repositories.library_repo import LibraryRepository
from movieclaw_playback.decide import AudioPlan, PlaybackPlan, PlaybackTier, VideoPlan
from movieclaw_playback.hls_vod import SegmentPlan
from movieclaw_playback.streaming import DisconnectAwareFileResponse

_PB = "/api/v1/playback"
_ADMIN = {"username": "admin", "password": "Sup3rSecret!"}

# 只能解 H.264+AAC 的浏览器
CAPABILITY = {
    "video": [{"codec": "h264"}],
    "audio": [{"codec": "aac"}],
    "containers": ["mp4", "hls-fmp4"],
}

FAKE_FFMPEG = """
import sys, time, pathlib
out = pathlib.Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("#EXTM3U\\n#EXT-X-VERSION:7\\n#EXT-X-MAP:URI=\\"init.mp4\\"\\n")
(out.parent / "init.mp4").write_bytes(b"INIT")
(out.parent / "seg00000.m4s").write_bytes(b"SEGMENT-DATA")
time.sleep(300)
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("MOVIECLAW_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("METADATA_DIR", str(tmp_path / "metadata"))
    monkeypatch.setenv("MOVIECLAW_TRANSCODE_DIR", str(tmp_path / "transcodes"))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("TMDB_API_KEY", "test-key-not-used")
    get_settings.cache_clear()
    reset_setting_store()
    reset_secret_box()
    reset_auth_state()
    reset_session_manager()

    # 假 ffmpeg：端点测试要验的是 HTTP 边界，不是转码内容
    def fake_build(
        plan, *, source_path, session_dir, start_ms=0, hw_backend=None, start_number=None,
        seek_pad_s=0.5,
    ):
        playlist = Path(session_dir) / "index.m3u8"
        return TranscodeCommand(
            argv=["python3", "-c", FAKE_FFMPEG, str(playlist)],
            playlist_path=playlist,
            init_path=Path(session_dir) / "init.mp4",
        )

    monkeypatch.setattr(session_mod, "build_hls_command", fake_build)
    # 硬件探测不能在测试里真去摸 /dev/dri
    monkeypatch.setattr(
        "movieclaw_api.api.routes.playback.available_backends", lambda: ()
    )
    # 关键帧探测：测试用的是几百字节的假媒体，ffprobe 读不出关键帧会返回 None，
    # 引擎据此保守降级到转码档——那是引擎的正确行为，但会让这些端点用例测不到
    # 直通路径。给它一个正常 GOP 的值。
    monkeypatch.setattr(
        "movieclaw_api.services.playback.plan.probe_keyframe_interval",
        lambda path, duration: 4.0,
    )

    from movieclaw_api.app import create_app

    with TestClient(create_app(), headers={"Accept-Language": "zh-Hans"}) as c:
        c.post("/api/v1/auth/bootstrap", json=_ADMIN)
        yield c

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
        get_session_manager().shutdown()
    )
    reset_session_manager()
    reset_setting_store()
    reset_secret_box()
    reset_auth_state()
    get_settings.cache_clear()


_seed_counter = itertools.count(1)


async def _seed(
    tmp_path: Path,
    *,
    container="mkv",
    codec="h264",
    strm=False,
    data: bytes | None = None,
    duration_seconds: int = 600,
    hdr: str | None = None,
    resolution: str = "1080p",
    strm_url: str = "https://pan.example.com/a.mkv",
    dv_profile: int | None = None,
    dv_bl_compatible: bool | None = None,
    bit_rate: int | None = None,
) -> int:
    """建库 + 建条目 + 落一个真实存在的文件，返回 library_file.id。

    每次调用建独立的库与文件（名字带序号）——同一用例里要播两部片时，
    库名与路径都不能撞。
    """
    n = next(_seed_counter)
    media_root = tmp_path / f"movies{n}"
    media_root.mkdir(exist_ok=True)
    name = f"movie{n}.strm" if strm else f"movie{n}.{container}"
    path = media_root / name
    path.write_text(f"{strm_url}\n") if strm else path.write_bytes(
        data if data is not None else b"FAKE-MEDIA-BYTES" * 64
    )
    async with get_database().session() as session:
        library = await LibraryRepository(session).create(
            name=f"电影库{n}", kind="movie", root_paths=[str(media_root)]
        )
        item = MediaItem(kind="movie", tmdb_id=n, title=f"示例{n}", original_title=f"Example{n}")
        session.add(item)
        await session.flush()
        row = LibraryFile(
            library_id=library.id,
            media_item_id=item.id,
            file_path=str(path),
            size_bytes=path.stat().st_size,
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            container=container,
            video_codec=codec,
            resolution=resolution,
            hdr=hdr,
            dv_profile=dv_profile,
            dv_bl_compatible=dv_bl_compatible,
            duration_seconds=duration_seconds,
            bit_rate=bit_rate,
            audio_streams=[{"codec": "aac", "channels": 2, "default": True}],
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row.id


def seed(client: TestClient, tmp_path: Path, **kwargs) -> int:
    return client.portal.call(partial(_seed, tmp_path, **kwargs))  # type: ignore[attr-defined]


def start_session(client: TestClient, file_id: int | None = None, **extra) -> dict:
    resp = client.post(
        f"{_PB}/sessions",
        json={"file_id": file_id, "capability": CAPABILITY, **extra},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def test_transcoded_session_master_codecs_are_explicit():
    session = SimpleNamespace(
        plan=PlaybackPlan(
            tier=PlaybackTier.HARDWARE_TRANSCODE,
            file_id=1,
            container="hls-fmp4",
            video=VideoPlan(action="transcode", codec="h264", height=1080),
            audio=AudioPlan(action="transcode", track_ref="embedded:0", codec="aac", channels=2),
        )
    )
    assert routes_playback._master_playlist_codecs(session) == "avc1.640029,mp4a.40.2"


def test_startup_trace_is_logged_as_one_readable_line():
    """App 首帧后报的起播分段：按时间先后排成一行，描述字段不混进计时点。"""
    line = routes_playback._startup_summary(
        {
            "engine": "mpv", "tier": 0, "original": True, "start_ms": 524_267,
            "media_item_id": 7180, "file_id": 24776,
            "首帧": 540, "出现": 30, "会话": 160, "决策": 120,
        }
    )
    assert line == (
        "mpv 档 0 原文件 · 出现 30 → 决策 120 → 会话 160 → 首帧 540 毫秒"
        "（条目 7180 · 文件 24776 · 起点 524 秒）"
    )


def test_master_codecs_are_omitted_when_source_audio_is_copied():
    session = SimpleNamespace(
        plan=PlaybackPlan(
            tier=PlaybackTier.HARDWARE_TRANSCODE,
            file_id=1,
            container="hls-fmp4",
            video=VideoPlan(action="transcode", codec="h264", height=1080),
            audio=AudioPlan(action="copy", track_ref="embedded:0", codec="aac"),
        )
    )
    assert routes_playback._master_playlist_codecs(session) is None


def test_decide_route_forwards_all_playback_preferences(client, tmp_path, monkeypatch):
    """预览决策与开会话必须收到同一组音轨、字幕和清晰度偏好。"""
    file_id = seed(client, tmp_path, container="mp4")
    plan = PlaybackPlan(
        tier=PlaybackTier.DIRECT_PLAY,
        file_id=file_id,
        container="mp4",
        video=VideoPlan(action="copy"),
        audio=AudioPlan(action="copy"),
    )
    file_call = {}

    async def fake_decide_for_file(*args, **kwargs):
        file_call.update(kwargs)
        return plan

    monkeypatch.setattr(
        routes_playback.playback_plan, "decide_for_file", fake_decide_for_file
    )
    response = client.post(
        f"{_PB}/decide",
        json={
            "file_id": file_id,
            "capability": CAPABILITY,
            "audio_track": "embedded:1",
            "subtitle_track": "embedded:0",
            "max_height": 720,
        },
    )
    assert response.status_code == 200, response.text
    assert file_call["preferred_audio"] == "embedded:1"
    assert file_call["preferred_subtitle"] == "embedded:0"
    assert file_call["max_height"] == 720

    unit_call = {}

    async def fake_library_files(*args, **kwargs):
        return []

    async def fake_decide_for_files(*args, **kwargs):
        unit_call.update(kwargs)
        return plan

    monkeypatch.setattr(
        routes_playback.playback_plan,
        "library_files_for_unit",
        fake_library_files,
    )
    monkeypatch.setattr(
        routes_playback.playback_plan,
        "decide_for_files",
        fake_decide_for_files,
    )
    response = client.post(
        f"{_PB}/decide",
        json={
            "media_item_id": 123,
            "capability": CAPABILITY,
            "audio_track": "embedded:1",
            "subtitle_track": "embedded:0",
            "max_height": 480,
        },
    )
    assert response.status_code == 200, response.text
    assert unit_call["preferred_audio"] == "embedded:1"
    assert unit_call["preferred_subtitle"] == "embedded:0"
    assert unit_call["max_height"] == 480


@pytest.fixture
def remote_workers_run_any_plan(monkeypatch):
    """决策层单测不连真 Worker：在线的远程后端都当作装得出这条链。远程能不能装由接单
    Worker 自己的申报决定（``remote_backend_can_run``，见 test_executor_isolation.py）。"""
    monkeypatch.setattr(
        routes_playback.playback_plan, "remote_backend_can_run", lambda _plan, _backend: True
    )


def test_execution_backend_uses_remote_when_local_backend_is_incompatible(
    remote_workers_run_any_plan,
):
    """PGS 烧录不能因 VAAPI 排在首位而错过可用的远程 VideoToolbox。"""
    decision = PlaybackPlan(
        tier=PlaybackTier.HARDWARE_TRANSCODE,
        file_id=1,
        container="hls-fmp4",
        video=VideoPlan(
            action="transcode", codec="h264", height=1080, burn_subtitle="embedded:0"
        ),
        audio=AudioPlan(action="copy"),
    )

    assert routes_playback.playback_plan.select_execution_backend(
        decision,
        available=("vaapi", "videotoolbox"),
        local_backends=("vaapi",),
        remote_video_available=True,
    ) == ("videotoolbox", True)


def _hw_plan(**overrides) -> PlaybackPlan:
    fields = dict(
        tier=PlaybackTier.HARDWARE_TRANSCODE,
        file_id=1,
        container="hls-fmp4",
        video=VideoPlan(action="transcode", codec="h264", height=1080),
        audio=AudioPlan(action="copy"),
    )
    fields.update(overrides)
    return PlaybackPlan(**fields)


def test_prefer_hevc_output_needs_every_condition(monkeypatch):
    """#1008：只把「已经定了硬件转码」的计划改成 HEVC，条件缺一不可。"""
    from movieclaw_api.services.playback import plan as plan_mod
    from movieclaw_api.services.playback.ffmpeg_args import register_hevc_encoder
    from movieclaw_playback.capability import ClientCapability, VideoSupport

    prefer = plan_mod.prefer_hevc_output
    hevc_client = ClientCapability(
        video=(VideoSupport("h264"), VideoSupport("hevc", max_height=1080)),
        containers=frozenset({"mp4", "hls-fmp4"}),
        hevc_transcode=True,
    )
    codec = lambda d: d.video.codec  # noqa: E731
    register_hevc_encoder("vaapi", ())
    try:
        assert codec(prefer(_hw_plan(), hevc_client, "vaapi", remote=False)) == "hevc"
        # 客户端没申报回退 / 解不了 HEVC / 高度不够
        old = ClientCapability(video=hevc_client.video, containers=hevc_client.containers)
        assert codec(prefer(_hw_plan(), old, "vaapi", remote=False)) == "h264"
        short = ClientCapability(
            video=(VideoSupport("hevc", max_height=720),), hevc_transcode=True
        )
        assert codec(prefer(_hw_plan(), short, "vaapi", remote=False)) == "h264"
        # TS 分片只给第三方播放器，留 H.264
        ts = _hw_plan(container="hls-ts")
        assert codec(prefer(ts, hevc_client, "vaapi", remote=False)) == "h264"
        # 软件档、直通档、没有执行者：不动
        soft = _hw_plan(tier=PlaybackTier.SOFTWARE_TRANSCODE)
        assert prefer(soft, hevc_client, None, remote=False) is soft
        copy = _hw_plan(tier=PlaybackTier.REMUX, video=VideoPlan(action="copy", codec="hevc"))
        assert prefer(copy, hevc_client, "vaapi", remote=False) is copy
        # 本机没自检过 HEVC 的显卡
        assert codec(prefer(_hw_plan(), hevc_client, "qsv", remote=False)) == "h264"
    finally:
        register_hevc_encoder("vaapi", None)
    # 远程转码器：在线的都带 HEVC 编码器才出
    monkeypatch.setattr(plan_mod, "remote_workers_have_encoder", lambda *_a: True)
    assert codec(prefer(_hw_plan(), hevc_client, "videotoolbox", remote=True)) == "hevc"
    monkeypatch.setattr(plan_mod, "remote_workers_have_encoder", lambda *_a: False)
    assert codec(prefer(_hw_plan(), hevc_client, "videotoolbox", remote=True)) == "h264"


@pytest.fixture
def probed_vaapi_hdr(controlled_hardware_probe):
    register_native_tonemap("vaapi", VAAPI_TONEMAP)
    yield
    register_native_tonemap("vaapi", None)


def test_profile_5_transcode_prefers_a_transcoder_whose_tonemap_reads_the_rpu(
    remote_workers_run_any_plan, probed_vaapi_hdr,
):
    """实验：P5 的 IPT 基础层要吃 RPU，VAAPI 的映射不认（出来整片发紫）一律不接：
    远程转码器在线就交给它；不在线时返回无执行者 → 路由降档走软件 tonemapx。
    不是 P5 的不受影响"""
    def p5(dolby_vision):
        return PlaybackPlan(
            tier=PlaybackTier.HARDWARE_TRANSCODE,
            file_id=1,
            container="hls-fmp4",
            video=VideoPlan(
                action="transcode", codec="h264", height=1080, tone_map=True,
                source_codec="hevc", source_bit_depth=10, dolby_vision=dolby_vision,
            ),
            audio=AudioPlan(action="copy"),
        )

    select = routes_playback.playback_plan.select_execution_backend
    both = dict(available=("vaapi", "videotoolbox"), local_backends=("vaapi",))
    assert select(p5("apply"), **both, remote_video_available=True) == ("videotoolbox", True)
    assert select(p5("apply"), **both, remote_video_available=False) == (None, False)
    assert select(p5(None), **both, remote_video_available=True) == ("vaapi", False)


def test_profile_5_caveat_only_when_a_rpu_blind_local_gpu_does_the_tone_map(probed_vaapi_hdr):
    """P5 落到 VAAPI / QSV：片能放但整片偏绿，诊断的判定理由要说清原因与出路。认得 RPU 的
    （Mac 转码器、自检到 tonemap_cuda 的 NVENC）、退回软件 tonemapx 的、远程执行的，都不该提示。"""
    from movieclaw_api.services.playback.ffmpeg_args import NVENC_TONEMAP, register_native_tonemap

    def plan_for(dolby_vision):
        return PlaybackPlan(
            tier=PlaybackTier.HARDWARE_TRANSCODE,
            file_id=1,
            container="hls-fmp4",
            video=VideoPlan(
                action="transcode", codec="h264", height=1080, tone_map=True,
                source_codec="hevc", source_bit_depth=10, dolby_vision=dolby_vision,
            ),
            audio=AudioPlan(action="copy"),
        )

    caveat = routes_playback.playback_plan.dolby_vision_caveat
    for blind in ("vaapi", "qsv"):
        text = caveat(plan_for("apply"), blind, use_remote=False)
        assert text and "杜比视界 P5" in text and "转码器" in text
    assert "VAAPI" in caveat(plan_for("apply"), "vaapi", use_remote=False)

    # 不是要吃 RPU 的片 / 没用硬件 / 远程执行
    assert caveat(plan_for(None), "vaapi", use_remote=False) is None
    assert caveat(plan_for("ignore"), "vaapi", use_remote=False) is None
    assert caveat(plan_for("apply"), None, use_remote=False) is None
    assert caveat(plan_for("apply"), "vaapi", use_remote=True) is None
    # 本机没有原生色调映射的后端走软件 tonemapx（认 RPU）
    assert caveat(plan_for("apply"), "videotoolbox", use_remote=False) is None
    assert caveat(plan_for("apply"), "nvenc", use_remote=False) is None
    register_native_tonemap("nvenc", NVENC_TONEMAP)  # 自检确认了的 tonemap_cuda 也认 RPU
    try:
        assert caveat(plan_for("apply"), "nvenc", use_remote=False) is None
    finally:
        register_native_tonemap("nvenc", None)


def test_profile_5_session_on_a_local_gpu_falls_to_software_consent(
    probed_vaapi_hdr, client, tmp_path, monkeypatch
):
    """实验：《空枪》（杜比视界 P5）在只有 VAAPI 的 NAS 上，VAAPI 不认 RPU 不再静默偏色，
    降档到软件转码（默认先弹同意；开启后 tier 4 + tonemapx 认 RPU）。普通 HDR10 仍走 VAAPI。"""
    from movieclaw_api.services.playback import hwprobe
    from movieclaw_api.services.playback import plan as plan_mod

    backends = lambda: ("vaapi",)  # noqa: E731
    monkeypatch.setattr(hwprobe, "available_backends", backends)
    monkeypatch.setattr(routes_playback, "available_backends", backends)
    monkeypatch.setattr(routes_playback, "available_local_backends", backends)
    monkeypatch.setattr(routes_playback, "remote_backends_available", lambda *_a, **_k: ())
    monkeypatch.setattr(plan_mod, "hardware_available", lambda: True)
    p5 = seed(
        client, tmp_path, container="mkv", codec="hevc", hdr="Dolby Vision",
        resolution="2160p", dv_profile=5, dv_bl_compatible=False,
    )
    hdr10 = seed(client, tmp_path, container="mkv", codec="hevc", hdr="HDR10", resolution="2160p")

    data = start_session(client, p5)
    assert data["decision"]["outcome"] == "consent", data["decision"]

    assert client.put(f"{_PB}/policy", json={"software_transcode_enabled": True}).status_code == 200
    data = start_session(client, p5)
    assert data["decision"]["outcome"] == "plan", data["decision"]
    assert data["decision"]["tier"] == int(PlaybackTier.SOFTWARE_TRANSCODE), data["decision"]
    assert data["hw_backend"] is None
    assert data["decision"]["video"]["tone_map"] is True

    plain = start_session(client, hdr10)
    assert plain["hw_backend"] == "vaapi"
    assert "杜比视界" not in plain["decision"]["reason"]


# ---------------------------------------------------------------------------
# #1174：手动选 PGS —— 网页自己画；烧录执行不了不能把片子变成错误页
# ---------------------------------------------------------------------------

# 能直放 4K HEVC + HDR 的客户端。老客户端：选中 PGS 就要烧录
_HDR_CLIENT = {
    "video": [{"codec": "h264"}, {"codec": "hevc"}],
    "audio": [{"codec": "aac"}],
    "containers": ["mp4", "hls-fmp4"],
    "hdr_passthrough": True,
}
# 网页：PGS 自己画
_OVERLAY_CLIENT = {**_HDR_CLIENT, "pgs_overlay": True}
_PGS_STREAMS = [
    {"codec": "hdmv_pgs_subtitle", "language": "chi", "default": True},
    {"codec": "hdmv_pgs_subtitle", "language": "eng"},
]


def _seed_pgs(client: TestClient, tmp_path: Path, **kwargs) -> tuple[int, int]:
    """带两条内封 PGS 的片子，返回 (file_id, media_item_id)。"""
    file_id = seed(client, tmp_path, **kwargs)

    async def attach() -> int:
        async with get_database().session() as session:
            row = await session.get(LibraryFile, file_id)
            row.subtitle_streams = _PGS_STREAMS
            await session.commit()
            return row.media_item_id

    return file_id, client.portal.call(attach)  # type: ignore[attr-defined]


def _only_backend(monkeypatch, name: str) -> None:
    from movieclaw_api.services.playback import hwprobe
    from movieclaw_api.services.playback import plan as plan_mod

    backends = lambda: (name,)  # noqa: E731
    monkeypatch.setattr(hwprobe, "available_backends", backends)
    monkeypatch.setattr(routes_playback, "available_backends", backends)
    monkeypatch.setattr(routes_playback, "available_local_backends", backends)
    monkeypatch.setattr(routes_playback, "remote_backends_available", lambda *_a, **_k: ())
    monkeypatch.setattr(plan_mod, "hardware_available", lambda: True)


def _remember_subtitle(client: TestClient, item_id: int, file_id: int, ref: str) -> None:
    response = client.post(
        f"{_PB}/progress",
        json={
            "media_item_id": item_id,
            "event": "stop",
            "position_ms": 60_000,
            "subtitle_track": ref,
            "file_id": file_id,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["subtitle_track"] == ref


def test_burn_that_cannot_run_keeps_a_playable_hdr_movie_playing(
    probed_vaapi_hdr, client, tmp_path, monkeypatch
):
    """只有 VAAPI：烧录执行不了，HDR 又不许软转，以前落成拒绝——正在放的片变错误页。"""
    _only_backend(monkeypatch, "vaapi")
    file_id, _ = _seed_pgs(client, tmp_path, codec="hevc", hdr="HDR10", resolution="2160p")

    data = start_session(client, file_id, capability=_HDR_CLIENT, subtitle_track="embedded:1")
    assert data["decision"]["outcome"] == "plan", data["decision"]
    assert data["decision"]["tier"] == int(PlaybackTier.REMUX)
    assert data["decision"]["video"]["action"] == "copy"
    assert data["decision"]["video"]["burn_subtitle"] is None

    decided = client.post(
        f"{_PB}/decide",
        json={"file_id": file_id, "capability": _HDR_CLIENT, "subtitle_track": "embedded:1"},
    ).json()["data"]
    assert decided["outcome"] == "plan", "决策接口与开会话同一口径"
    assert decided["video"]["burn_subtitle"] is None


def test_remembered_pgs_no_longer_locks_the_movie_out(
    probed_vaapi_hdr, client, tmp_path, monkeypatch
):
    """选择被记住后，以前再打开这部片也是错误页，错误页上又改不了字幕。"""
    _only_backend(monkeypatch, "vaapi")
    file_id, item_id = _seed_pgs(client, tmp_path, codec="hevc", hdr="HDR10", resolution="2160p")
    _remember_subtitle(client, item_id, file_id, "embedded:1")

    data = start_session(client, None, media_item_id=item_id, capability=_HDR_CLIENT)
    assert data["decision"]["outcome"] == "plan", data["decision"]
    assert data["decision"]["video"]["burn_subtitle"] is None
    assert data["watch"]["subtitle_track"] == "embedded:1", "记忆轨照样带回，客户端据此选中"


def test_dropping_a_burn_can_land_on_direct_play(probed_vaapi_hdr, client, tmp_path, monkeypatch):
    """撤掉烧录后可能回到档 0：要走直出那条路，不能给档 0 的计划起转码会话。"""
    _only_backend(monkeypatch, "vaapi")
    file_id, _ = _seed_pgs(
        client, tmp_path, container="mp4", codec="hevc", hdr="HDR10", resolution="2160p"
    )
    data = start_session(client, file_id, capability=_HDR_CLIENT, subtitle_track="embedded:1")
    assert data["decision"]["tier"] == int(PlaybackTier.DIRECT_PLAY), data["decision"]
    assert data["session_id"] is None
    assert f"/files/{file_id}/stream?token=" in data["stream_url"]


def test_sdr_burn_on_vaapi_still_falls_back_to_software_consent(client, tmp_path, monkeypatch):
    """只有 HDR 是死路。SDR 片烧录照旧走统一降档：软转没开就问同意，开了就软转。"""
    _only_backend(monkeypatch, "vaapi")
    file_id, _ = _seed_pgs(client, tmp_path, codec="hevc", resolution="2160p")

    body = {"file_id": file_id, "capability": _HDR_CLIENT, "subtitle_track": "embedded:1"}
    assert client.post(f"{_PB}/decide", json=body).json()["data"]["outcome"] == "consent"
    assert start_session(client, **body)["decision"]["outcome"] == "consent"

    assert client.put(f"{_PB}/policy", json={"software_transcode_enabled": True}).status_code == 200
    decided = client.post(f"{_PB}/decide", json=body).json()["data"]
    assert decided["tier"] == int(PlaybackTier.SOFTWARE_TRANSCODE), "问到的就是真实结果，不是硬件档"
    data = start_session(client, **body)
    assert data["decision"]["tier"] == int(PlaybackTier.SOFTWARE_TRANSCODE)
    assert data["decision"]["video"]["burn_subtitle"] == "embedded:1"
    assert data["hw_backend"] is None


def test_overlay_client_never_burns_from_selection_or_memory(
    probed_vaapi_hdr, client, tmp_path, monkeypatch
):
    _only_backend(monkeypatch, "nvenc")
    file_id, item_id = _seed_pgs(client, tmp_path, codec="hevc", hdr="HDR10", resolution="2160p")

    selected = start_session(
        client, file_id, capability=_OVERLAY_CLIENT, subtitle_track="embedded:1"
    )
    assert selected["decision"]["tier"] == int(PlaybackTier.REMUX)
    assert selected["decision"]["video"]["action"] == "copy"

    _remember_subtitle(client, item_id, file_id, "embedded:1")
    reopened = start_session(client, None, media_item_id=item_id, capability=_OVERLAY_CLIENT)
    assert reopened["decision"]["video"]["action"] == "copy", "记住的 PGS 不能让下次起播转码"
    assert reopened["decision"]["video"]["burn_subtitle"] is None
    assert reopened["watch"]["subtitle_track"] == "embedded:1"


def test_explicit_burn_runs_on_a_backend_that_can_take_software_frames(
    client, tmp_path, monkeypatch
):
    _only_backend(monkeypatch, "nvenc")
    file_id, _ = _seed_pgs(client, tmp_path, codec="hevc", resolution="2160p")
    body = {
        "file_id": file_id,
        "capability": _OVERLAY_CLIENT,
        "subtitle_track": "embedded:1",
        "burn_requested": True,
    }

    decided = client.post(f"{_PB}/decide", json=body).json()["data"]
    assert decided["tier"] == int(PlaybackTier.HARDWARE_TRANSCODE)
    assert decided["video"]["burn_subtitle"] == "embedded:1"

    data = start_session(client, **body)
    assert data["decision"]["video"]["burn_subtitle"] == "embedded:1"
    assert data["decision"]["video"]["height"] == 1080
    assert data["hw_backend"] == "nvenc"


def test_explicit_burn_that_cannot_run_reports_no_burn_in_the_plan(
    probed_vaapi_hdr, client, tmp_path, monkeypatch
):
    """网页靠计划里没有 burn_subtitle 判断「这台服务器压制不了」，正在放的片不受影响。"""
    _only_backend(monkeypatch, "vaapi")
    file_id, _ = _seed_pgs(client, tmp_path, codec="hevc", hdr="HDR10", resolution="2160p")
    decided = client.post(
        f"{_PB}/decide",
        json={
            "file_id": file_id,
            "capability": _OVERLAY_CLIENT,
            "subtitle_track": "embedded:1",
            "burn_requested": True,
        },
    ).json()["data"]
    assert decided["outcome"] == "plan"
    assert decided["video"]["action"] == "copy"
    assert decided["video"]["burn_subtitle"] is None


def _hold_remote_burn_slot(monkeypatch, file_id: int, *, frees_hardware: bool) -> str:
    """同一文件的旧会话占着唯一能烧录的远程 Worker。本机只有 VAAPI，烧不了 overlay。

    ``frees_hardware``：``stop_for_file`` 让出旧会话之后，远程才算空闲。否则让出
    也没有能烧录的后端（旧会话并不是那台转码器）。
    """
    from movieclaw_api.services.playback import hwprobe
    from movieclaw_api.services.playback import plan as plan_mod

    availability = {"value": False}

    def backends() -> tuple[str, ...]:
        if availability["value"]:
            return ("vaapi", "videotoolbox")
        return ("vaapi",)

    monkeypatch.setattr(hwprobe, "available_backends", backends)
    monkeypatch.setattr(routes_playback, "available_backends", backends)
    monkeypatch.setattr(routes_playback, "available_local_backends", lambda: ("vaapi",))
    monkeypatch.setattr(
        routes_playback,
        "remote_backends_available",
        lambda *_args, **_kwargs: ("videotoolbox",) if availability["value"] else (),
    )
    monkeypatch.setattr(plan_mod, "remote_backend_can_run", lambda _plan, _backend: True)
    monkeypatch.setattr(
        routes_playback,
        "effective_remote_transcode_config",
        lambda: SimpleNamespace(base_url="http://nas.local"),
    )

    manager = get_session_manager()
    old_id = "old-burn-session"
    old_directory = Path(get_settings().transcode_dir) / old_id
    old_directory.mkdir(parents=True, exist_ok=True)
    manager._sessions[old_id] = session_mod.TranscodeSession(
        id=old_id,
        file_id=file_id,
        member_id=0,
        tier=PlaybackTier.HARDWARE_TRANSCODE,
        directory=old_directory,
        start_ms=0,
        plan=PlaybackPlan(
            tier=PlaybackTier.HARDWARE_TRANSCODE,
            file_id=file_id,
            container="hls-fmp4",
            video=VideoPlan(action="transcode", codec="h264", height=1080),
            audio=AudioPlan(action="copy", track_ref=None),
            reason="测试",
        ),
        remote=True,
    )
    original_stop_for_file = manager.stop_for_file

    async def stop_and_release(file_id_value: int, member_id: int) -> int:
        replaced = await original_stop_for_file(file_id_value, member_id)
        if replaced and frees_hardware:
            availability["value"] = True
        return replaced

    monkeypatch.setattr(manager, "stop_for_file", stop_and_release)

    async def fake_spawn_remote(remote_session, _base_url: str) -> None:
        remote_session.state = "ready"
        remote_session.remote_worker_id = "mac-mini"

    monkeypatch.setattr(manager, "_spawn_remote", fake_spawn_remote)
    return old_id


def test_pgs_switch_reuses_remote_hardware_freed_by_the_old_session(client, tmp_path, monkeypatch):
    """旧会话占满唯一能烧录的远程名额：让出之后要从原始烧录请求重算。

    以前 ``_settle_burn`` 把档 3 记成失败，让出旧会话后的重算还带着它，空出来的
    VideoToolbox 不会再被考虑。HDR 因此被判拒绝，字幕被撤掉（#1187 评审）。
    """
    file_id, _ = _seed_pgs(client, tmp_path, codec="hevc", hdr="HDR10", resolution="2160p")
    old_id = _hold_remote_burn_slot(monkeypatch, file_id, frees_hardware=True)

    data = start_session(client, file_id, capability=_HDR_CLIENT, subtitle_track="embedded:1")
    assert data["decision"]["outcome"] == "plan", data["decision"]
    assert data["decision"]["tier"] == int(PlaybackTier.HARDWARE_TRANSCODE)
    assert data["decision"]["video"]["burn_subtitle"] == "embedded:1"
    assert data["hw_backend"] == "videotoolbox"
    assert get_session_manager().get(old_id) is None


def test_freed_remote_slot_skips_the_software_consent_prompt(client, tmp_path, monkeypatch):
    """软转没开、远程名额被自己的旧会话占着：让出后直接硬件烧录，不再问软转同意。"""
    file_id, _ = _seed_pgs(client, tmp_path, codec="hevc", resolution="1080p")
    _hold_remote_burn_slot(monkeypatch, file_id, frees_hardware=True)

    data = start_session(
        client,
        file_id,
        capability=_OVERLAY_CLIENT,
        subtitle_track="embedded:1",
        burn_requested=True,
    )
    assert data["decision"]["outcome"] == "plan", data["decision"]
    assert data["decision"]["tier"] == int(PlaybackTier.HARDWARE_TRANSCODE)
    assert data["decision"]["video"]["burn_subtitle"] == "embedded:1"
    assert data["hw_backend"] == "videotoolbox"


def test_explicit_burn_uses_remote_hardware_freed_by_the_old_session(client, tmp_path, monkeypatch):
    """软转开着时，占满的远程名额让出后不能留在 CPU 软转上。"""
    assert client.put(f"{_PB}/policy", json={"software_transcode_enabled": True}).status_code == 200
    file_id, _ = _seed_pgs(client, tmp_path, codec="hevc", resolution="1080p")
    _hold_remote_burn_slot(monkeypatch, file_id, frees_hardware=True)

    data = start_session(
        client,
        file_id,
        capability=_OVERLAY_CLIENT,
        subtitle_track="embedded:1",
        burn_requested=True,
    )
    assert data["decision"]["tier"] == int(PlaybackTier.HARDWARE_TRANSCODE), data["decision"]
    assert data["decision"]["video"]["burn_subtitle"] == "embedded:1"
    assert data["hw_backend"] == "videotoolbox"


def test_client_hardware_failure_is_not_cleared_when_the_old_session_stops(
    client, tmp_path, monkeypatch
):
    """客户端报上来的档 3 失败要留着。让出旧会话只丢掉这次临时加上的失败。"""
    assert client.put(f"{_PB}/policy", json={"software_transcode_enabled": True}).status_code == 200
    file_id, _ = _seed_pgs(client, tmp_path, codec="hevc", resolution="1080p")
    _hold_remote_burn_slot(monkeypatch, file_id, frees_hardware=True)

    data = start_session(
        client,
        file_id,
        capability=_OVERLAY_CLIENT,
        subtitle_track="embedded:1",
        burn_requested=True,
        failed_tiers=[int(PlaybackTier.HARDWARE_TRANSCODE)],
    )
    assert data["decision"]["tier"] == int(PlaybackTier.SOFTWARE_TRANSCODE), data["decision"]
    assert data["decision"]["video"]["burn_subtitle"] == "embedded:1"
    assert data["hw_backend"] is None


def test_releasing_a_session_that_does_not_free_hardware_still_drops_the_burn(
    probed_vaapi_hdr, client, tmp_path, monkeypatch
):
    """让出旧会话之后仍然没有能烧录的后端：HDR 撤掉烧录，片子照放，不能变错误页。"""
    file_id, _ = _seed_pgs(client, tmp_path, codec="hevc", hdr="HDR10", resolution="2160p")
    _hold_remote_burn_slot(monkeypatch, file_id, frees_hardware=False)

    data = start_session(client, file_id, capability=_HDR_CLIENT, subtitle_track="embedded:1")
    assert data["decision"]["outcome"] == "plan", data["decision"]
    assert data["decision"]["tier"] == int(PlaybackTier.REMUX)
    assert data["decision"]["video"]["action"] == "copy"
    assert data["decision"]["video"]["burn_subtitle"] is None
    assert data["session_id"] is not None


# ---------------------------------------------------------------------------
# 档 0：原文件直出
# ---------------------------------------------------------------------------


def test_direct_play_returns_signed_stream_url_without_session(client, tmp_path):
    """MP4+H264+AAC → 档 0，不起会话，直接给签名直出地址。"""
    file_id = seed(client, tmp_path, container="mp4")
    data = start_session(client, file_id)
    assert data["decision"]["outcome"] == "plan"
    assert data["decision"]["tier"] == 0
    assert data["session_id"] is None
    assert data["stream_url"].startswith(f"{_PB}/files/{file_id}/stream?token=")

    resp = client.get(data["stream_url"])
    assert resp.status_code == 200
    assert resp.content.startswith(b"FAKE-MEDIA-BYTES")


def test_direct_play_supports_range_requests(client, tmp_path):
    file_id = seed(client, tmp_path, container="mp4")
    url = start_session(client, file_id)["stream_url"]
    resp = client.get(url, headers={"Range": "bytes=0-15"})
    assert resp.status_code == 206
    assert resp.content == b"FAKE-MEDIA-BYTES"


def _attempt_row(client, attempt_id):
    from movieclaw_api.services.playback import qoe

    async def load():
        async with get_database().session() as session:
            return await qoe.get_attempt(session, attempt_id)

    return client.portal.call(load)  # type: ignore[attr-defined]


def test_session_with_attempt_id_records_start_and_returns_server_timing(client, tmp_path):
    """带播放编号开会话：响应头回传服务端耗时，后台记「已开始」，取流令牌带上编号
    （docs/design/playback-qoe.md §2）。"""
    file_id = seed(client, tmp_path, container="mp4")
    resp = client.post(
        f"{_PB}/sessions",
        json={"file_id": file_id, "capability": CAPABILITY, "attempt_id": "att-1", "client": "ios"},
    )
    assert resp.status_code == 200, resp.text
    timing = resp.headers["server-timing"]
    assert "total;dur=" in timing and "decide;dur=" in timing

    row = _attempt_row(client, "att-1")
    assert row is not None
    assert (row.status, row.tier, row.client, row.library_file_id) == ("started", 0, "ios", file_id)
    assert row.source_class == "1080p"
    assert row.detail["server"]["sessions"][0]["outcome"] == "plan"

    url = resp.json()["data"]["stream_url"]
    token = url.split("token=", 1)[1]
    grant = client.portal.call(verify_stream_token, token)  # type: ignore[attr-defined]
    assert grant is not None and grant.attempt_id == "att-1"


def test_session_without_attempt_id_records_nothing(client, tmp_path):
    file_id = seed(client, tmp_path, container="mp4")
    resp = client.post(f"{_PB}/sessions", json={"file_id": file_id, "capability": CAPABILITY})
    assert resp.status_code == 200
    assert "server-timing" in resp.headers  # 服务端耗时照样回传，只是不记录


def test_direct_play_requests_are_tallied_into_the_attempt(client, tmp_path):
    """原文件直出的 Range 请求按令牌里的编号计时，App 收尾时一次写进记录。"""
    file_id = seed(client, tmp_path, container="mp4")
    data = client.post(
        f"{_PB}/sessions",
        json={"file_id": file_id, "capability": CAPABILITY, "attempt_id": "att-2"},
    ).json()["data"]
    assert client.get(data["stream_url"], headers={"Range": "bytes=0-15"}).status_code == 206
    assert client.get(data["stream_url"], headers={"Range": "bytes=16-31"}).status_code == 206

    resp = client.post(
        f"{_PB}/metrics",
        json={
            "attempt_id": "att-2",
            "outcome": "watched",
            "tier": 0,
            "library_file_id": file_id,
            "client": "ios",
            "route": "loopback",
            "first_frame_ms": 640,
            "watched_ms": 30_000,
            "detail": {"seeks": [{"ms": 180, "buffered": True, "outcome": "landed"}]},
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == {"recorded": True, "undisturbed": True}

    row = _attempt_row(client, "att-2")
    assert row.status == "finished"
    assert row.ttff_ms == 640  # 旧的 /playback/stats 汇总照样有首帧
    serve = row.detail["server"]["serve"]
    assert serve["requests"] == 2
    assert serve["bytes"] == 32
    # 正常发完的响应不是「中途断开」（服务器发完后也会给一条 http.disconnect）
    assert serve["disconnects"] == 0

    stats = client.get(f"{_PB}/stats/qoe", params={"days": 7}).json()["data"]
    assert stats["overall"]["attempts"] == 1
    assert stats["overall"]["small_sample"] is True

    detail = client.get(f"{_PB}/attempts/att-2").json()["data"]
    assert detail["attempt_id"] == "att-2"
    assert detail["detail"]["server"]["serve"]["requests"] == 2
    assert client.get(f"{_PB}/attempts/nope").status_code == 404


def test_legacy_metric_report_still_works(client, tmp_path):
    """网页播放器的旧口径整行上报（不带编号）原样落库。"""
    resp = client.post(f"{_PB}/metrics", json={"tier": 1, "ttff_ms": 900, "watched_ms": 1000})
    assert resp.status_code == 200
    assert resp.json()["data"] == {"recorded": True}


def test_direct_play_releases_the_db_connection_before_streaming(client, tmp_path, monkeypatch):
    """直出流开始发字节时，这个请求已经不占数据库连接。

    直出播放器按 Range 长连接续拉，一条流能挂几十分钟；FastAPI 的 yield 依赖要等响应发完才收尾，
    若取流期间一直占着连接，十几条并发流就会耗尽连接池，整个服务的接口一起超时
    （2026-09-27 NAS 实测）。
    """
    from sqlalchemy import text

    file_id = seed(client, tmp_path, container="mp4")
    url = start_session(client, file_id)["stream_url"]
    request_sessions = []
    transaction_active: list[bool] = []
    original = routes_playback.DisconnectAwareFileResponse

    async def tracked_session():
        async for session in routes_playback.get_session():
            request_sessions.append(session)
            yield session

    monkeypatch.setitem(
        client.app.dependency_overrides, routes_playback.get_session, tracked_session
    )

    class ProbeResponse(original):
        async def __call__(self, scope, receive, send):
            assert len(request_sessions) == 1
            transaction_active.append(request_sessions[0].in_transaction())
            await super().__call__(scope, receive, send)

    # 后台任务可以合法占用别的连接；只检查这个取流请求是否已归还自己的连接。
    async def hold_background_connection():
        session = get_database().session()
        await session.execute(text("SELECT 1"))
        return session

    background = client.portal.call(hold_background_connection)
    monkeypatch.setattr(routes_playback, "DisconnectAwareFileResponse", ProbeResponse)
    try:
        resp = client.get(url, headers={"Range": "bytes=0-15"})
        assert resp.status_code == 206
        assert transaction_active == [False]
    finally:
        client.portal.call(background.close)


def test_strm_entry_redirects_to_cloud_url(client, tmp_path):
    """网盘条目能直出时取流 302 到网盘直链，字节不经服务器。"""
    file_id = seed(client, tmp_path, container="mp4", strm=True)
    data = start_session(client, file_id)
    assert data["session_id"] is None
    resp = client.get(data["stream_url"], follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == "https://pan.example.com/a.mkv"


def test_unprobed_strm_entry_still_redirects(client, tmp_path):
    """读不出规格的网盘条目（探测失败）乐观直连，与原来的行为一致。"""
    file_id = seed(client, tmp_path, container="strm", codec=None, strm=True)
    data = start_session(client, file_id)
    assert data["decision"]["tier"] == 0
    resp = client.get(data["stream_url"], follow_redirects=False)
    assert resp.status_code == 302


def test_probed_strm_mkv_remuxes_from_the_cloud_url(client, tmp_path, monkeypatch):
    """浏览器认不了的容器：服务端开换封装会话，ffmpeg 直接读网盘直链。"""
    builds = []

    def capture_build(plan, *, source_path, session_dir, input_options=(), **_kwargs):
        builds.append((source_path, list(input_options)))
        playlist = Path(session_dir) / "index.m3u8"
        return TranscodeCommand(
            argv=["python3", "-c", FAKE_FFMPEG, str(playlist)],
            playlist_path=playlist,
            init_path=Path(session_dir) / "init.mp4",
        )

    monkeypatch.setattr(session_mod, "build_hls_command", capture_build)
    # 虚构直链读不出 Cues：走会话相对模式，不去碰网络
    monkeypatch.setattr(routes_playback, "read_keyframe_index", lambda *_a, **_k: None)
    file_id = seed(client, tmp_path, container="mkv", strm=True)
    data = start_session(client, file_id)
    assert data["decision"]["tier"] == 1, data["decision"]
    assert data["session_id"]
    source, options = builds[0]
    assert source == "https://pan.example.com/a.mkv"
    assert "-protocol_whitelist" in options


# ---------------------------------------------------------------------------
# 签名 token：每一种不符都必须 404（不给探测者区分的机会）
# ---------------------------------------------------------------------------


def test_stream_without_token_is_rejected(client, tmp_path):
    file_id = seed(client, tmp_path, container="mp4")
    assert client.get(f"{_PB}/files/{file_id}/stream").status_code == 422


def test_tampered_token_is_rejected(client, tmp_path):
    file_id = seed(client, tmp_path, container="mp4")
    url = start_session(client, file_id)["stream_url"]
    assert client.get(url + "tampered").status_code == 404


def test_token_for_another_file_is_rejected(client, tmp_path):
    """token 绑定文件 id：拿到一个也只能取那一个文件。"""
    first = seed(client, tmp_path, container="mp4")
    other = tmp_path / "movies1" / "other.mp4"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(b"OTHER")
    async def _second():
        async with get_database().session() as session:
            # 复用第一条的库与条目——不能硬编码 id，seed 计数器跨用例递增
            origin = await session.get(LibraryFile, first)
            row = LibraryFile(
                library_id=origin.library_id, media_item_id=origin.media_item_id,
                file_path=str(other), size_bytes=5,
                source=FileSource.SCANNED, state=FileState.IN_PLACE,
                container="mp4", video_codec="h264", resolution="1080p",
                duration_seconds=600,
                audio_streams=[{"codec": "aac", "channels": 2, "default": True}],
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return row.id

    second = client.portal.call(_second)
    token = start_session(client, first)["stream_url"].split("token=")[1]
    assert client.get(f"{_PB}/files/{second}/stream?token={token}").status_code == 404


def test_expired_token_is_rejected(client, tmp_path):
    file_id = seed(client, tmp_path, container="mp4")
    token = client.portal.call(
        partial(issue_stream_token, member_id=0, file_id=file_id, session_id=None,
                ttl_seconds=-1)
    )
    assert client.get(f"{_PB}/files/{file_id}/stream?token={token}").status_code == 404


# ---------------------------------------------------------------------------
# 转码会话全链路
# ---------------------------------------------------------------------------


def test_session_lifecycle_playlist_segment_ping_stop(client, tmp_path):
    """MKV 容器 → 档 1 remux，起会话后 playlist / 分片 / 心跳 / 停止全通。"""
    file_id = seed(client, tmp_path, container="mkv")
    data = start_session(client, file_id)
    assert data["decision"]["tier"] == 1
    session_id = data["session_id"]
    assert session_id

    playlist = client.get(data["stream_url"])
    assert playlist.status_code == 200
    assert playlist.text.startswith("#EXTM3U")
    assert playlist.headers["cache-control"] == "no-store"

    token = data["stream_url"].split("token=")[1]
    segment = client.get(f"{_PB}/sessions/{session_id}/seg00000.m4s?token={token}")
    assert segment.status_code == 200
    assert segment.content == b"SEGMENT-DATA"
    init = client.get(f"{_PB}/sessions/{session_id}/init.mp4?token={token}")
    assert init.status_code == 200

    assert client.post(f"{_PB}/sessions/{session_id}/ping").status_code == 200
    assert client.delete(f"{_PB}/sessions/{session_id}").status_code == 200
    # 停掉之后 playlist 与心跳都应 404
    assert client.get(data["stream_url"]).status_code == 404
    assert client.post(f"{_PB}/sessions/{session_id}/ping").status_code == 404


def test_ping_reports_a_locally_failed_session_so_the_client_steps_down(client, tmp_path):
    """回归 issue #763：本机转码起步即退出、会话被判死后，心跳要把「失败」告诉客户端，
    并且 init.mp4 不再每次干等 15 秒——否则播放器对着死会话缓冲好几分钟也不降档。
    远程 Worker 断线不算本机失败：那是连接问题，照旧交给客户端同档重连。"""
    file_id = seed(client, tmp_path, container="mkv")
    data = start_session(client, file_id)
    session_id = data["session_id"]
    token = data["stream_url"].split("token=")[1]

    healthy = client.post(f"{_PB}/sessions/{session_id}/ping").json()["data"]
    assert healthy == {"alive": True, "failed": False, "error": None}

    session = get_session_manager().get(session_id)
    (session.directory / "init.mp4").unlink(missing_ok=True)
    session.state = "failed"
    session.error = "转码进程起步即退出、一段都没产出：Function not implemented"
    failed = client.post(f"{_PB}/sessions/{session_id}/ping").json()["data"]
    assert failed["alive"] is True
    assert failed["failed"] is True
    assert "Function not implemented" in failed["error"]

    started = time.monotonic()
    init = client.get(f"{_PB}/sessions/{session_id}/init.mp4?token={token}")
    assert init.status_code == 404
    assert time.monotonic() - started < 2.0

    session.remote = True
    remote = client.post(f"{_PB}/sessions/{session_id}/ping").json()["data"]
    assert remote["failed"] is False
    session.remote = False


def test_full_decode_client_gets_the_original_file_without_a_session(client, tmp_path):
    """App 的自研引擎申报全解码（universal）：MKV 也直接给档 0 原文件地址，不建换封装会话、
    不拉起 ffmpeg——原来要先起一路 remux（冷启动还要采样关键帧）再被客户端丢掉。"""
    file_id = seed(client, tmp_path, container="mkv")
    data = start_session(client, file_id, capability={**CAPABILITY, "universal": True})
    assert data["decision"]["tier"] == 0
    assert data["session_id"] is None
    assert data["stream_url"].startswith(f"{_PB}/files/{file_id}/stream?token=")
    assert client.get(data["stream_url"]).status_code == 200


def test_full_decode_mkv_session_carries_the_cached_video_cues(client, tmp_path, monkeypatch):
    """MKV 精简索引（playback-qoe.md §9.12）：缓存里有就随会话下发，没有就不带；
    两次都交给后台排队（生成这一集或下一集），开会话本身不等它。"""
    from movieclaw_api.services.playback import video_cues

    scheduled: list[int] = []
    monkeypatch.setattr(video_cues, "schedule", lambda file: scheduled.append(file.id))
    monkeypatch.setattr(video_cues, "cached", lambda file_id, path: None)
    file_id = seed(client, tmp_path, container="mkv")
    capability = {**CAPABILITY, "universal": True}
    assert start_session(client, file_id, capability=capability)["matroska_cues"] is None

    cues = video_cues.VideoCues(
        cues_offset=4096, data=bytes.fromhex("1C53BB6B") + b"\x80", original_bytes=900_000
    )
    monkeypatch.setattr(video_cues, "cached", lambda fid, path: cues if fid == file_id else None)
    data = start_session(client, file_id, capability=capability)
    assert data["matroska_cues"] == {"offset": 4096, "data": "HFO7a4A=", "original_bytes": 900_000}
    assert scheduled == [file_id, file_id]


def _item_id_of(client: TestClient, file_id: int) -> int:
    async def _lookup():
        async with get_database().session() as session:
            return (await session.get(LibraryFile, file_id)).media_item_id

    return client.portal.call(_lookup)


def test_direct_play_bytes_are_metered_for_the_browser_session(client, tmp_path):
    """档 0 直出：取流字节记到活动页上这台浏览器的会话名下（与 Jellyfin 同一套登记）。"""
    from movieclaw_playback import activity

    activity.reset()
    file_id = seed(client, tmp_path, container="mp4")
    item_id = _item_id_of(client, file_id)
    client.post(
        f"{_PB}/progress",
        json={"media_item_id": item_id, "event": "start", "device_id": "browser-x"},
    )
    data = start_session(client, file_id, device_id="browser-x")
    assert data["decision"]["tier"] == 0
    resp = client.get(data["stream_url"])
    assert resp.status_code == 200

    live = client.get(f"{_PB}/activity").json()["data"]["sessions"]
    assert len(live) == 1
    # 已登录的网页会话：播放挂在这次登录的登录设备名下（docs/design/login-devices.md）
    assert live[0]["device_id"].startswith("ld-")
    assert live[0]["play_method"] == "local"
    # 连接已结束，字节结转进会话累计
    assert live[0]["bytes_sent"] == len(resp.content)
    assert live[0]["connections"] == 0
    activity.reset()


def test_hls_segments_are_metered_per_session_and_released_on_stop(client, tmp_path):
    """转码会话共用一条计量器：分片字节累加，会话停止后计量器回收。"""
    from movieclaw_playback import activity

    activity.reset()
    file_id = seed(client, tmp_path, container="mkv")
    data = start_session(client, file_id, device_id="browser-y")
    session_id = data["session_id"]
    token = data["stream_url"].split("token=")[1]
    segment = client.get(f"{_PB}/sessions/{session_id}/seg00000.m4s?token={token}")
    assert segment.status_code == 200
    client.get(f"{_PB}/sessions/{session_id}/init.mp4?token={token}")

    _, meters = activity.snapshot()
    assert len(meters) == 1
    assert meters[0].device_id.startswith("ld-")
    assert meters[0].kind == activity.STREAM_KIND_PLAY
    assert meters[0].bytes_sent == len(b"SEGMENT-DATA") + len(b"INIT")

    assert client.delete(f"{_PB}/sessions/{session_id}").status_code == 200
    _, meters = activity.snapshot()
    assert meters == []


def test_admin_end_playback_blocks_streams_and_new_sessions(client, tmp_path):
    """管理员结束播放后：直出取流与分片都拒绝、转码会话被停、开新会话被拒——
    否则播放器换条连接或把 404 当超时重开，结束就等于没结束。"""
    from movieclaw_playback import activity

    activity.reset()
    direct = seed(client, tmp_path, container="mp4")
    remux = seed(client, tmp_path, container="mkv")
    direct_url = start_session(client, direct, device_id="browser-z")["stream_url"]
    hls = start_session(client, remux, device_id="browser-z")
    token = hls["stream_url"].split("token=")[1]
    assert client.get(direct_url).status_code == 200
    # 让活动页认得这台浏览器在播，管理员才有东西可结束
    client.post(
        f"{_PB}/progress",
        json={
            "media_item_id": _item_id_of(client, remux),
            "event": "start",
            "device_id": "browser-z",
        },
    )

    device_id = client.get(f"{_PB}/activity").json()["data"]["sessions"][0]["device_id"]
    resp = client.post(f"{_PB}/activity/sessions/{device_id}/end")
    assert resp.status_code == 200, resp.text

    assert client.get(direct_url).status_code == 404
    assert (
        client.get(f"{_PB}/sessions/{hls['session_id']}/seg00000.m4s?token={token}").status_code
        == 404
    )
    assert client.post(f"{_PB}/sessions/{hls['session_id']}/ping").status_code == 404
    refused = client.post(
        f"{_PB}/sessions",
        json={"file_id": direct, "capability": CAPABILITY, "device_id": "browser-z"},
    )
    assert refused.status_code == 409
    assert "管理员已结束" in refused.json()["message"]
    # 别的浏览器（另一次登录，是另一台登录设备）不受影响
    other = TestClient(client.app)
    assert other.post("/api/v1/auth/login", json=_ADMIN).status_code == 200
    assert start_session(other, direct, device_id="browser-other")["stream_url"]
    activity.reset()


def test_legacy_token_without_device_streams_without_metering(client, tmp_path):
    """升级前签出的 token 没有设备标识：照常取流，不登记活动。"""
    from movieclaw_playback import activity

    activity.reset()
    file_id = seed(client, tmp_path, container="mp4")
    token = client.portal.call(
        partial(issue_stream_token, member_id=0, file_id=file_id, session_id=None)
    )
    resp = client.get(f"{_PB}/files/{file_id}/stream?token={token}")
    assert resp.status_code == 200
    assert activity.snapshot() == ([], [])


def test_remote_only_backend_is_never_sent_to_local_ffmpeg(client, tmp_path, monkeypatch):
    """远程能力短暂不可用时，未授权的软件转码不能被静默启动。"""
    from movieclaw_api.services.playback import hwprobe

    monkeypatch.setattr(hwprobe, "available_backends", lambda: ("videotoolbox",))
    monkeypatch.setattr(routes_playback, "available_backends", lambda: ("videotoolbox",))
    monkeypatch.setattr(routes_playback, "available_local_backends", lambda: ())
    monkeypatch.setattr(routes_playback, "remote_backends_available", lambda *_, **__: ())

    file_id = seed(client, tmp_path, container="mkv", codec="hevc")
    response = client.post(
        f"{_PB}/sessions", json={"file_id": file_id, "capability": CAPABILITY}
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["decision"]["outcome"] == "consent"
    assert data["session_id"] is None
    assert get_session_manager().active() == []


def test_quality_switch_releases_remote_worker_before_final_decision(
    client, tmp_path, monkeypatch
):
    """同一 Worker 只有一个槽位时，连续切画质仍应保持远程硬件转码。"""
    from movieclaw_api.services.playback import hwprobe

    availability = {"value": False}

    def remote_available(*_args: object, **_kwargs: object) -> tuple[str, ...]:
        return ("videotoolbox",) if availability["value"] else ()

    monkeypatch.setattr(
        hwprobe,
        "available_backends",
        lambda: ("videotoolbox",) if availability["value"] else (),
    )
    monkeypatch.setattr(
        routes_playback,
        "available_backends",
        lambda: ("videotoolbox",) if availability["value"] else (),
    )
    monkeypatch.setattr(routes_playback, "available_local_backends", lambda: ())
    monkeypatch.setattr(routes_playback, "remote_backends_available", remote_available)
    monkeypatch.setattr(
        routes_playback.playback_plan, "remote_backend_can_run", lambda _plan, _backend: True
    )
    monkeypatch.setattr(
        routes_playback,
        "effective_remote_transcode_config",
        lambda: SimpleNamespace(base_url="http://nas.local"),
    )

    policy = client.put(
        f"{_PB}/policy", json={"software_transcode_enabled": True}
    )
    assert policy.status_code == 200, policy.text

    file_id = seed(client, tmp_path, container="mkv", codec="hevc")
    manager = get_session_manager()
    old_id = "old-remote-session"
    old_directory = Path(get_settings().transcode_dir) / old_id
    old_directory.mkdir(parents=True, exist_ok=True)
    old_plan = PlaybackPlan(
        tier=PlaybackTier.HARDWARE_TRANSCODE,
        file_id=file_id,
        container="hls-fmp4",
        video=VideoPlan(action="transcode", codec="h264", height=1080),
        audio=AudioPlan(action="copy", track_ref=None),
        reason="测试",
    )
    manager._sessions[old_id] = session_mod.TranscodeSession(
        id=old_id,
        file_id=file_id,
        member_id=0,
        tier=PlaybackTier.HARDWARE_TRANSCODE,
        directory=old_directory,
        start_ms=0,
        plan=old_plan,
        remote=True,
    )

    original_stop_for_file = manager.stop_for_file

    async def stop_and_release(file_id_value: int, member_id: int) -> int:
        replaced = await original_stop_for_file(file_id_value, member_id)
        if replaced:
            availability["value"] = True
        return replaced

    monkeypatch.setattr(manager, "stop_for_file", stop_and_release)

    async def fake_spawn_remote(remote_session, _base_url: str) -> None:
        remote_session.state = "ready"
        remote_session.remote_worker_id = "mac-mini"
        # 模拟这次新会话占用唯一的 Worker 槽位，下一次切换必须先停它。
        availability["value"] = False

    monkeypatch.setattr(manager, "_spawn_remote", fake_spawn_remote)

    for max_height in (720, 480):
        data = start_session(client, file_id, max_height=max_height)
        assert data["decision"]["tier"] == int(PlaybackTier.HARDWARE_TRANSCODE)
        assert data["hw_backend"] == "videotoolbox"
        current = manager.get(data["session_id"])
        assert current is not None
        assert current.remote is True
        assert current.hw_backend == "videotoolbox"


def test_reopening_a_tone_mapped_title_frees_its_own_worker_slot_first(
    client, tmp_path, monkeypatch
):
    """杜比视界只能靠远程 Worker 色调映射：换字幕 / 换音轨重开会话时，这位成员自己的旧会话
    正占着唯一的槽位。不能判成「转码器正忙」把自己挡住（Android TV 实测换 PGS 字幕落错误页），
    要先让出来再决策。"""
    from movieclaw_api.services.playback import hwprobe
    from movieclaw_api.services.playback import plan as plan_mod

    availability = {"value": False}
    backends = lambda: ("videotoolbox",) if availability["value"] else ()  # noqa: E731
    monkeypatch.setattr(hwprobe, "available_backends", backends)
    monkeypatch.setattr(routes_playback, "available_backends", backends)
    monkeypatch.setattr(routes_playback, "available_local_backends", lambda: ())
    monkeypatch.setattr(
        routes_playback,
        "remote_backends_available",
        lambda *_a, **_k: ("videotoolbox",) if availability["value"] else (),
    )
    monkeypatch.setattr(plan_mod, "hardware_available", lambda: availability["value"])
    monkeypatch.setattr(plan_mod, "any_remote_worker_busy", lambda: not availability["value"])
    monkeypatch.setattr(plan_mod, "remote_backend_can_run", lambda _plan, _backend: True)
    monkeypatch.setattr(
        routes_playback,
        "effective_remote_transcode_config",
        lambda: SimpleNamespace(base_url="http://nas.local"),
    )
    assert client.put(f"{_PB}/policy", json={"software_transcode_enabled": True}).status_code == 200
    file_id = seed(
        client, tmp_path, container="mkv", codec="hevc", hdr="Dolby Vision", resolution="2160p"
    )
    manager = get_session_manager()
    old_id = "old-tonemap-session"
    old_directory = Path(get_settings().transcode_dir) / old_id
    old_directory.mkdir(parents=True, exist_ok=True)
    manager._sessions[old_id] = session_mod.TranscodeSession(
        id=old_id,
        file_id=file_id,
        member_id=0,
        tier=PlaybackTier.HARDWARE_TRANSCODE,
        directory=old_directory,
        start_ms=0,
        plan=PlaybackPlan(
            tier=PlaybackTier.HARDWARE_TRANSCODE,
            file_id=file_id,
            container="hls-fmp4",
            video=VideoPlan(action="transcode", codec="h264", height=2160),
            audio=AudioPlan(action="copy", track_ref=None),
            reason="测试",
        ),
        remote=True,
    )
    original_stop_for_file = manager.stop_for_file

    async def stop_and_release(file_id_value: int, member_id: int) -> int:
        replaced = await original_stop_for_file(file_id_value, member_id)
        if replaced:
            availability["value"] = True
        return replaced

    monkeypatch.setattr(manager, "stop_for_file", stop_and_release)

    async def fake_spawn_remote(remote_session, _base_url: str) -> None:
        remote_session.state = "ready"
        remote_session.remote_worker_id = "mac-mini"

    monkeypatch.setattr(manager, "_spawn_remote", fake_spawn_remote)

    # 电视能解 HEVC、显示不了杜比视界：走到「要色调映射」那一道
    hevc_tv = {**CAPABILITY, "video": [{"codec": "h264"}, {"codec": "hevc"}]}
    data = start_session(client, file_id, capability=hevc_tv, subtitle_track="embedded:0")
    assert data["decision"]["outcome"] == "plan", data["decision"]
    assert data["decision"]["tier"] == int(PlaybackTier.HARDWARE_TRANSCODE)
    assert manager.get(old_id) is None


def test_init_segment_waits_until_fully_written(client, tmp_path, monkeypatch):
    """回归（2026-08-25 真机事故，iPhone 烧录必现「解码失败」）：ffmpeg 起转
    就创建 init.mp4，但 avio 缓冲让它长期 0 字节（实测 ~5 秒，比首个分片还
    晚落盘）。只等「文件存在」会把 0 字节的 init 以 immutable 缓存喂给
    AVPlayer——整个会话被毒缓存钉死。路由必须等到非空且写稳才下发。"""
    late_init = """
import sys, time, pathlib
out = pathlib.Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("#EXTM3U\\n#EXT-X-VERSION:7\\n")
init = out.parent / "init.mp4"
init.touch()  # 存在但 0 字节——avio 缓冲未落盘的形态
(out.parent / "seg00000.m4s").write_bytes(b"SEG")
time.sleep(0.4)
init.write_bytes(b"REAL-INIT")  # 迟到的落盘
time.sleep(300)
"""

    def late_build(
        plan, *, source_path, session_dir, start_ms=0, hw_backend=None, start_number=None,
        seek_pad_s=0.5,
    ):
        playlist = Path(session_dir) / "index.m3u8"
        return TranscodeCommand(
            argv=["python3", "-c", late_init, str(playlist)],
            playlist_path=playlist,
            init_path=Path(session_dir) / "init.mp4",
        )

    monkeypatch.setattr(session_mod, "build_hls_command", late_build)
    file_id = seed(client, tmp_path, container="mkv")
    data = start_session(client, file_id)
    token = data["stream_url"].split("token=")[1]
    init = client.get(f"{_PB}/sessions/{data['session_id']}/init.mp4?token={token}")
    assert init.status_code == 200
    assert init.content == b"REAL-INIT"  # 绝不能把 0 字节的半成品发出去


def test_session_start_ms_is_echoed_for_timeline_mapping(client, tmp_path):
    """会话时间轴恒从 0 起，start_ms 是前端换算回文件时间的唯一依据。"""
    file_id = seed(client, tmp_path, container="mkv")
    data = start_session(client, file_id, start_ms=90_000)
    assert data["start_ms"] == 90_000


def test_seeking_replaces_the_previous_session_for_the_same_file(client, tmp_path):
    """连拖进度条不能堆出一串 ffmpeg（§4.4）。"""
    file_id = seed(client, tmp_path, container="mkv")
    first = start_session(client, file_id)["session_id"]
    second = start_session(client, file_id, start_ms=60_000)["session_id"]
    assert first != second
    assert client.post(f"{_PB}/sessions/{first}/ping").status_code == 404
    assert client.post(f"{_PB}/sessions/{second}/ping").status_code == 200


def test_concurrency_limit_returns_503_with_chinese_message(client, tmp_path, monkeypatch):
    """资源耗尽是 503 而不是 4xx——不是客户端的错，稍后重试就能好。

    并发上限已不是配置项（按机器规格自动推导，limits.py），测试直接钉住
    路由模块里的常量。
    """
    monkeypatch.setattr(routes_playback, "MAX_REMUX_CONCURRENCY", 1)
    ids = [seed(client, tmp_path, container="mkv") for _ in range(2)]
    start_session(client, ids[0])
    resp = client.post(
        f"{_PB}/sessions", json={"file_id": ids[1], "capability": CAPABILITY}
    )
    assert resp.status_code == 503, resp.text
    message = resp.json()["message"]
    assert "上限" in message or "已满" in message
    assert "1/1" in message  # 告诉用户当前占用，而不是干巴巴一句「满了」


def test_disc_image_session_is_planned_on_the_main_title_duration(client, tmp_path, monkeypatch):
    """光盘镜像起播：ffmpeg 经 subfile 读镜像上的正片区间；分片按盘内主播放列表的片长排，
    不按台账（ffprobe 对整个镜像估的，NAS 实测一集 DVD 记成 4 秒，开播几秒就弹「下一集」）。"""
    from tests.api.test_iso_source import _bluray_image

    calls: list[dict] = []

    def fake_build(plan, *, source_path, session_dir, **kw):
        calls.append({"source_path": source_path, **kw})
        playlist = Path(session_dir) / "index.m3u8"
        return TranscodeCommand(
            argv=["python3", "-c", FAKE_FFMPEG, str(playlist)],
            playlist_path=playlist,
            init_path=Path(session_dir) / "init.mp4",
        )

    monkeypatch.setattr(session_mod, "build_hls_command", fake_build)
    image, _, _ = _bluray_image(metadata=False)
    file_id = seed(client, tmp_path, container="iso", data=image, duration_seconds=4)
    data = start_session(client, file_id)
    assert data["decision"]["tier"] == 1, data["decision"]
    call = calls[-1]
    assert call.get("input_format") == "concat"
    assert call.get("protocol_whitelist") == "file,subfile,concat"
    assert "file 'subfile,,start," in Path(call["source_path"]).read_text(encoding="utf-8")
    (session,) = session_mod.get_session_manager().active()
    assert session.segment_plan is not None
    assert session.segment_plan.duration_s == pytest.approx(900)


def test_stored_disc_image_durations_are_healed_from_the_main_title(client, tmp_path):
    """存量 ISO 的台账片长（ffprobe 对镜像估的）换成盘内正片时长：它是「看到哪算看完」的
    分母，记成 4 秒的那集一开播就被判成看完。读不出盘内结构的镜像保持原样。"""
    from tests.api.test_iso_source import _bluray_image

    from movieclaw_api.services.library.disc_image_durations import heal_disc_image_durations
    from movieclaw_api.services.playback import iso_source

    iso_source.clear_cache()
    image, _, _ = _bluray_image(metadata=False)
    wrong = seed(client, tmp_path, container="iso", data=image, duration_seconds=4)
    unreadable = seed(client, tmp_path, container="iso", duration_seconds=4)

    assert client.portal.call(heal_disc_image_durations) == 1
    assert client.portal.call(heal_disc_image_durations) == 0  # 幂等：校准过的不再改

    async def durations():
        async with get_database().session() as session:
            rows = [await session.get(LibraryFile, i) for i in (wrong, unreadable)]
            return [row.duration_seconds for row in rows]

    assert client.portal.call(durations) == [900, 4]


def test_incomplete_disc_image_does_not_heal_persistent_duration(client, tmp_path, monkeypatch):
    from tests.api.test_iso_source import _image_with_a_smaller_copy

    from movieclaw_api.services.library.disc_image_durations import heal_disc_image_durations
    from movieclaw_api.services.playback import iso_source

    file_id = seed(
        client,
        tmp_path,
        container="iso",
        data=_image_with_a_smaller_copy(metadata=False),
        duration_seconds=4,
    )
    original = iso_source.parse_mpls_playlist

    def incomplete(data, *, path=Path("unknown.mpls")):
        if path.name == "00013.mpls":
            raise iso_source.MplsParseError("temporary short read")
        return original(data, path=path)

    iso_source.clear_cache()
    monkeypatch.setattr(iso_source, "parse_mpls_playlist", incomplete)
    assert client.portal.call(heal_disc_image_durations) == 0

    async def duration():
        async with get_database().session() as session:
            return (await session.get(LibraryFile, file_id)).duration_seconds

    assert client.portal.call(duration) == 4


def test_failed_disc_image_fingerprint_blocks_duration_reparse(client, tmp_path, monkeypatch):
    """主片审计已稳定失败且镜像未变时，随后片长校准不能在同次或下次启动又读整盘。"""
    from tests.api.test_iso_source import _bluray_image

    import movieclaw_api.services.library.disc_image_durations as durations_mod
    from movieclaw_api.services.library.bluray import disc_playlist_failure_record
    from movieclaw_api.services.library.disc_image_durations import heal_disc_image_durations

    image, _, _ = _bluray_image(metadata=False)
    file_id = seed(client, tmp_path, container="iso", data=image, duration_seconds=4)

    async def mark_failed():
        async with get_database().session() as session:
            row = await session.get(LibraryFile, file_id)
            assert row is not None
            row.disc_playlist = disc_playlist_failure_record(None, Path(row.file_path))
            await session.commit()

    client.portal.call(mark_failed)

    def unexpected_read(_path):
        raise AssertionError("失败指纹未变时不应再次读取 ISO")

    monkeypatch.setattr(durations_mod, "iso_disc_source", unexpected_read)
    assert client.portal.call(heal_disc_image_durations) == 0


def test_stored_disc_image_bit_rates_are_healed_without_reprobing(client, tmp_path, monkeypatch):
    """存量 ISO 的台账码率（ffprobe 算的，NAS 实测高出上千倍、也有低到二十分之一的）随片长自愈一起
    换成盘内正片的平均码率，不跑 ffprobe。读不出盘内结构的记未知；片库没挂上、还没探测过的不动。
    起播接口回给客户端的片源码率跟着变对。"""
    from tests.api.test_iso_source import _bluray_image

    from movieclaw_api.services import media_probe
    from movieclaw_api.services.library.disc_image_durations import heal_disc_image_durations
    from movieclaw_api.services.playback import iso_source

    def no_subprocess(args, **_kwargs):
        raise AssertionError(f"自愈不该跑子进程：{args}")

    iso_source.clear_cache()
    image, first, second = _bluray_image(metadata=False)
    title_rate = round((len(first) + len(second)) * 8 / 900)
    too_high = seed(
        client, tmp_path, container="iso", data=image, duration_seconds=900,
        bit_rate=45_750_061_748,
    )  # fmt: skip
    too_low = seed(
        client, tmp_path, container="iso", data=image, duration_seconds=4, bit_rate=2_000_000
    )
    missing = seed(client, tmp_path, container="iso", data=image, duration_seconds=900)
    correct = seed(
        client, tmp_path, container="iso", data=image, duration_seconds=900, bit_rate=title_rate
    )
    unreadable = seed(client, tmp_path, container="iso", bit_rate=5_746_829, duration_seconds=4)
    never_probed = seed(client, tmp_path, container="iso", data=image, duration_seconds=900)
    offline = seed(
        client, tmp_path, container="iso", data=image, duration_seconds=900, bit_rate=6_480_594_006
    )

    async def prepare():
        async with get_database().session() as session:
            (await session.get(LibraryFile, never_probed)).audio_streams = None
            Path((await session.get(LibraryFile, offline)).file_path).unlink()
            await session.commit()

    client.portal.call(prepare)
    with monkeypatch.context() as patch:
        patch.setattr(media_probe.subprocess, "run", no_subprocess)
        # too_high、too_low、missing、unreadable 四行要改；correct 本来就对
        assert client.portal.call(heal_disc_image_durations) == 4
        assert client.portal.call(heal_disc_image_durations) == 0  # 幂等：校准过的不再改

    async def rates():
        async with get_database().session() as session:
            ids = (too_high, too_low, missing, correct, unreadable, never_probed, offline)
            return [(await session.get(LibraryFile, i)).bit_rate for i in ids]

    assert client.portal.call(rates) == [
        title_rate,  # 高得离谱的
        title_rate,  # 低得离谱的（片长也一起校准）
        title_rate,  # ffprobe 没给码率的
        title_rate,
        None,  # 读不出盘内结构
        None,  # 还没探测过：留给探测（码率有值即算「实测过」，自愈不能抢先）
        6_480_594_006,  # 片库没挂上：下次启动再说
    ]

    def fake_build(plan, *, source_path, session_dir, **kw):
        playlist = Path(session_dir) / "index.m3u8"
        return TranscodeCommand(
            argv=["python3", "-c", FAKE_FFMPEG, str(playlist)],
            playlist_path=playlist,
            init_path=Path(session_dir) / "init.mp4",
        )

    monkeypatch.setattr(session_mod, "build_hls_command", fake_build)
    assert start_session(client, too_high)["source"]["bit_rate"] == title_rate


def test_stored_dolby_vision_files_get_their_profile_backfilled(client, tmp_path, monkeypatch):
    """dv_profile 是后加的列：存量杜比视界文件启动后补记（只读文件头），读不出的留空、不乱填"""
    from movieclaw_api.services.library import dolby_vision_backfill as backfill
    from movieclaw_api.services.media_probe import VideoColor

    p5 = seed(client, tmp_path, codec="hevc", hdr="Dolby Vision")
    unreadable = seed(client, tmp_path, codec="hevc", hdr="Dolby Vision")
    sdr = seed(client, tmp_path, codec="hevc")
    probed: list[str] = []

    def fake_color(path, *, fallback_hdr=None):
        # 按 id 顺序读：第一个是 P5，第二个读不出 DOVI 配置记录
        probed.append(str(path))
        if len(probed) == 1:
            return VideoColor(hdr="Dolby Vision", dv_profile=5, dv_backward_compatible=False)
        return VideoColor(hdr=fallback_hdr)

    monkeypatch.setattr(backfill, "video_color_for", fake_color)
    assert client.portal.call(backfill.backfill_dolby_vision_profiles) == 1
    assert len(probed) == 2  # SDR 文件不读

    async def profiles():
        async with get_database().session() as session:
            rows = [await session.get(LibraryFile, i) for i in (p5, unreadable, sdr)]
            return [(row.dv_profile, row.dv_bl_compatible) for row in rows]

    assert client.portal.call(profiles) == [(5, False), (None, None), (None, None)]


def test_mislabeled_dolby_vision_rows_are_reclassified_to_their_base_layer(
    client, tmp_path, monkeypatch
):
    """入库时按杜比视界记了账、记录却与码流矛盾的旧行：启动后改按基础层记账。
    候选只有「不兼容基础层却有色彩标注」的行——真 P5 的色彩标注为空，一个都不读"""
    from movieclaw_api.services.library import dolby_vision_backfill as backfill
    from movieclaw_api.services.media_probe import VideoColor

    async def mark(file_id, **values):
        async with get_database().session() as session:
            row = await session.get(LibraryFile, file_id)
            for key, value in values.items():
                setattr(row, key, value)
            await session.commit()

    hybrid = seed(client, tmp_path, codec="hevc", hdr="Dolby Vision")
    genuine = seed(client, tmp_path, codec="hevc", hdr="Dolby Vision")
    p5 = {"dv_profile": 5, "dv_bl_compatible": False}
    client.portal.call(partial(mark, hybrid, **p5, color_space="BT.2020"))
    client.portal.call(partial(mark, genuine, **p5, color_space=None))
    probed: list[str] = []

    def fake_color(path, *, fallback_hdr=None):
        probed.append(str(path))
        return VideoColor(hdr="HDR10", dv_profile=5, dv_backward_compatible=False)

    monkeypatch.setattr(backfill, "video_color_for", fake_color)
    assert client.portal.call(backfill.backfill_dolby_vision_profiles) == 1
    assert len(probed) == 1  # 真 P5 不读

    async def labels():
        async with get_database().session() as session:
            rows = [await session.get(LibraryFile, i) for i in (hybrid, genuine)]
            return [(row.hdr, row.dv_profile) for row in rows]

    assert client.portal.call(labels) == [("HDR10", 5), ("Dolby Vision", 5)]


def test_tv_app_starting_another_file_frees_its_stale_session(client, tmp_path, monkeypatch):
    """电视被强杀没来得及结束播放：同一台电视开下一部片时旧会话当场让出名额，
    不会被「已满」挡住（浏览器可以多开标签页，见上一条，不这么处理）。"""
    monkeypatch.setattr(routes_playback, "MAX_REMUX_CONCURRENCY", 1)
    ids = [seed(client, tmp_path, container="mkv") for _ in range(2)]
    grant = client.post(
        "/api/v1/auth/device/authorize",
        json={"client_type": "androidtv", "client_name": "客厅 BRAVIA"},
    ).json()["data"]
    approved = client.post(f"/api/v1/auth/devices/requests/{grant['user_code']}/approve")
    assert approved.status_code == 200, approved.text
    token = client.post(
        "/api/v1/auth/device/token", json={"device_code": grant["device_code"]}
    ).json()["data"]["token"]
    tv = {"Authorization": f"Bearer {token}"}
    client.cookies.clear()  # 之后以电视的身份请求（Cookie 优先于 Bearer）

    for file_id in ids:
        resp = client.post(
            f"{_PB}/sessions", json={"file_id": file_id, "capability": CAPABILITY}, headers=tv
        )
        assert resp.status_code == 200, resp.text
    assert [s.file_id for s in session_mod.get_session_manager().active()] == [ids[1]]


def test_low_disk_space_returns_503(client, tmp_path, monkeypatch):
    """盘要满了就别再转了——转码分片与 SQLite 同卷，写满会让数据库也写不进去，
    整个应用不可用。这是「宁可播不了，也不能把应用搞挂」。"""
    monkeypatch.setattr(
        session_mod.shutil, "disk_usage",
        lambda _p: type("U", (), {"total": 0, "used": 0, "free": 64 * 1024**2})(),
    )
    file_id = seed(client, tmp_path, container="mkv")
    resp = client.post(
        f"{_PB}/sessions", json={"file_id": file_id, "capability": CAPABILITY}
    )
    assert resp.status_code == 503, resp.text
    assert "磁盘剩余空间不足" in resp.json()["message"]


# ---------------------------------------------------------------------------
# 路径穿越：文件名来自 URL，必须白名单
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "../../../etc/passwd",
        "..%2f..%2fetc%2fpasswd",
        "index.m3u8.bak",
        "seg0.m4s",
        "evil.sh",
        "init.mp4.evil",
    ],
)
def test_segment_names_outside_the_whitelist_are_rejected(client, tmp_path, name):
    file_id = seed(client, tmp_path, container="mkv")
    data = start_session(client, file_id)
    token = data["stream_url"].split("token=")[1]
    resp = client.get(
        f"{_PB}/sessions/{data['session_id']}/{name}?token={token}",
        follow_redirects=False,
    )
    assert resp.status_code in (307, 404), resp.text
    if resp.status_code == 307:
        # httpx 会把 ../ 规范化掉，跟随后仍必须打不到东西
        assert client.get(resp.headers["location"]).status_code in (401, 404, 405)


def test_session_token_cannot_be_used_on_another_session(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    data = start_session(client, file_id)
    token = data["stream_url"].split("token=")[1]
    assert client.get(f"{_PB}/sessions/other-session/index.m3u8?token={token}").status_code == 404


def test_plain_file_token_cannot_fetch_session_segments(client, tmp_path):
    """档 0 的 token 不带 session_id，不能拿去取分片。"""
    file_id = seed(client, tmp_path, container="mkv")
    data = start_session(client, file_id)
    bare = client.portal.call(
        partial(issue_stream_token, member_id=0, file_id=file_id, session_id=None)
    )
    resp = client.get(f"{_PB}/sessions/{data['session_id']}/init.mp4?token={bare}")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 未登录与归属
# ---------------------------------------------------------------------------


def test_starting_a_session_requires_login(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    client.cookies.clear()
    resp = client.post(f"{_PB}/sessions", json={"file_id": file_id, "capability": CAPABILITY})
    assert resp.status_code in (401, 403)


def test_unknown_file_is_not_found(client):
    resp = client.post(f"{_PB}/sessions", json={"file_id": 99999, "capability": CAPABILITY})
    assert resp.status_code == 404


def test_request_without_target_is_rejected(client):
    resp = client.post(f"{_PB}/sessions", json={"capability": CAPABILITY})
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# PGS 位图字幕：.sup 走二进制直出，绝不进文本管线
# ---------------------------------------------------------------------------


def test_pgs_subtitle_served_as_binary_sup(client, tmp_path, monkeypatch):
    """.sup 是二进制位图流（含非法 UTF-8 字节）：必须逐字节原样下发。
    走文本管线（按编码解码再编码）会把它毁掉——libbitsub 直接解析失败。"""
    from movieclaw_playback.subtitles import SubtitleRef

    file_id = seed(client, tmp_path)
    # 含 0xFF/0x00 的假位图数据：任何「按文本解码」的路径都会在这里露馅
    raw = b"PG" + bytes(range(256)) * 4
    sup = tmp_path / "extracted.sup"
    sup.write_bytes(raw)
    async def fake_extract(file, index):
        return SubtitleRef(path=sup, format="sup")

    monkeypatch.setattr(
        "movieclaw_api.api.routes.playback.extract_embedded_subtitle_async",
        fake_extract,
    )
    token = client.portal.call(
        partial(issue_stream_token, member_id=0, file_id=file_id, session_id=None)
    )
    resp = client.get(f"{_PB}/files/{file_id}/subtitles?track=embedded:0&token={token}")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/octet-stream")
    assert resp.content == raw


def test_disc_pgs_subtitle_is_extracted_from_the_main_playlist(client, tmp_path, monkeypatch):
    """原盘的台账路径是目录：字幕接口曾直接 404，网页上默认选中 PGS 时静默没字幕。"""
    raw = b"PG" + bytes(range(256)) * 4
    disc = tmp_path / "某原盘" / "BDMV"
    (disc / "STREAM").mkdir(parents=True)
    (disc / "STREAM" / "00001.m2ts").write_bytes(b"m2ts")
    file_id = seed(client, tmp_path)

    async def to_disc() -> None:
        async with get_database().session() as session:
            row = await session.get(LibraryFile, file_id)
            row.file_path = str(disc.parent)
            row.container = "bluray"
            row.subtitle_streams = [{"codec": "hdmv_pgs_subtitle"}]
            row.disc_playlist = {
                "version": DISC_PLAYLIST_VERSION,
                "name": "00001.mpls",
                "clips": [{"id": "00001", "in": 0, "out": 45_000 * 60}],
            }
            await session.commit()

    client.portal.call(to_disc)
    inputs: list[str] = []

    class Done:
        pid = None
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_exec(*argv, **_kwargs):
        inputs.append(Path(argv[argv.index("-i") + 1]).read_text(encoding="utf-8"))
        Path(argv[-1]).write_bytes(raw)
        return Done()

    monkeypatch.setattr(media_extract.shutil, "which", lambda _n: "/fake/ffmpeg")
    monkeypatch.setattr(media_extract.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(media_extract, "cache_dir", lambda: tmp_path / "subs-cache")
    # 盘目录的解析不受单文件轮询等待窗口限制，即使新版网页带上 poll。
    monkeypatch.setattr(routes_playback, "_PGS_POLL_WAIT_SECONDS", 0)
    token = client.portal.call(
        partial(issue_stream_token, member_id=0, file_id=file_id, session_id=None)
    )

    resp = client.get(f"{_PB}/files/{file_id}/subtitles?track=embedded:0&token={token}&poll=true")

    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/octet-stream")
    assert resp.content == raw
    assert f"file '{disc}/STREAM/00001.m2ts'" in inputs[0]


def test_pgs_polling_reuses_cold_extraction_across_track_switch(client, tmp_path, monkeypatch):
    file_id = seed(client, tmp_path, container="m2ts")
    tracks = [b"PG" + bytes([i, 255]) for i in range(2)]
    monkeypatch.setattr(routes_playback, "_PGS_POLL_WAIT_SECONDS", 0.15)
    monkeypatch.setattr(media_extract.shutil, "which", lambda _name: "/fake/ffmpeg")
    monkeypatch.setattr(media_extract, "cache_dir", lambda: tmp_path / "subs-cache")
    commands = []

    async def set_tracks():
        async with get_database().session() as session:
            file = await session.get(LibraryFile, file_id)
            file.subtitle_streams = [{"codec": "hdmv_pgs_subtitle"} for _ in tracks]
            await session.commit()
        return asyncio.Event()

    release = client.portal.call(set_tracks)

    class SlowFFmpeg:
        returncode = 0

        async def communicate(self):
            await release.wait()
            for path, raw in zip(commands[0], tracks, strict=True):
                path.write_bytes(raw)
            return b"", b""

    async def start_ffmpeg(*argv, **_kwargs):
        commands.append([Path(arg) for arg in argv if arg.endswith(".sup")])
        return SlowFFmpeg()

    monkeypatch.setattr(media_extract.asyncio, "create_subprocess_exec", start_ffmpeg)
    token = client.portal.call(
        partial(issue_stream_token, member_id=0, file_id=file_id, session_id=None)
    )
    url = f"{_PB}/files/{file_id}/subtitles"
    params = {"token": token, "poll": "true"}
    try:
        for index in (0, 1):
            response = client.get(url, params={**params, "track": f"embedded:{index}"})
            assert response.status_code == 202
            assert response.headers["cache-control"] == "no-store"
            assert response.content == b""
        assert len(commands) == 1
    finally:
        client.portal.call(release.set)

    # 完成后可以一次取到刚换上的轨，也可以按原协议读取缓存。
    monkeypatch.setattr(routes_playback, "_PGS_POLL_WAIT_SECONDS", 2)
    for index in (1, 0):
        params = {"token": token, "track": f"embedded:{index}"}
        if index == 1:
            params["poll"] = "true"
        response = client.get(url, params=params)
        assert response.status_code == 200
        assert response.content == tracks[index]
    assert len(commands) == 1


def test_pgs_polling_keeps_remote_source_on_the_blocking_path(client, tmp_path, monkeypatch):
    file_id = seed(client, tmp_path, strm=True)
    monkeypatch.setattr(routes_playback, "_PGS_POLL_WAIT_SECONDS", 0)

    async def set_tracks():
        async with get_database().session() as session:
            file = await session.get(LibraryFile, file_id)
            file.subtitle_streams = [{"codec": "hdmv_pgs_subtitle"}]
            await session.commit()

    async def failed_extract(_file, _index):
        await asyncio.sleep(0)
        return None

    client.portal.call(set_tracks)
    monkeypatch.setattr(routes_playback, "extract_embedded_subtitle_async", failed_extract)
    token = client.portal.call(
        partial(issue_stream_token, member_id=0, file_id=file_id, session_id=None)
    )
    response = client.get(
        f"{_PB}/files/{file_id}/subtitles?track=embedded:0&token={token}&poll=true"
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_embedded_subtitle_disconnect_cancels_extraction_without_asgi_cancel(
    monkeypatch,
):
    """客户端断开只产生受控的内部信号，不能把正常取消冒泡成 Uvicorn 错误。"""
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def hanging_extract(_file, _index):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    class DisconnectedRequest:
        async def is_disconnected(self):
            return True

    monkeypatch.setattr(
        routes_playback, "extract_embedded_subtitle_async", hanging_extract
    )
    awaitable = routes_playback._extract_subtitle_until_disconnect(
        DisconnectedRequest(), object(), 0
    )
    with pytest.raises(routes_playback._SubtitleClientDisconnected):
        await awaitable
    assert started.is_set()
    assert cancelled.is_set()


def test_abandoned_embedded_subtitle_request_returns_no_content(client, tmp_path, monkeypatch):
    """路由边界吞掉内部断开信号，真实服务端取消仍不被误报为 500。"""
    file_id = seed(client, tmp_path)

    async def disconnected_extract(_request, _file, _index):
        raise routes_playback._SubtitleClientDisconnected

    monkeypatch.setattr(
        routes_playback, "_extract_subtitle_until_disconnect", disconnected_extract
    )
    token = client.portal.call(
        partial(issue_stream_token, member_id=0, file_id=file_id, session_id=None)
    )
    resp = client.get(f"{_PB}/files/{file_id}/subtitles?track=embedded:0&token={token}")
    assert resp.status_code == 204


# ---------------------------------------------------------------------------
# 外置 macOS Worker 数据面
# ---------------------------------------------------------------------------


def _install_remote_session(client: TestClient, tmp_path: Path, file_id: int) -> dict[str, str]:
    """只装配一个远程会话，专测 Worker 的 HTTPS 源/产物边界。"""
    session_id = "remote-session-test"
    attempt_id = "remote-attempt-test"
    directory = Path(get_settings().transcode_dir) / session_id
    directory.mkdir(parents=True, exist_ok=True)
    plan = PlaybackPlan(
        tier=PlaybackTier.HARDWARE_TRANSCODE,
        file_id=file_id,
        container="hls-fmp4",
        video=VideoPlan(action="transcode", codec="h264", height=1080),
        audio=AudioPlan(action="copy", track_ref=None),
        reason="测试",
    )
    remote = session_mod.TranscodeSession(
        id=session_id,
        file_id=file_id,
        member_id=0,
        tier=PlaybackTier.HARDWARE_TRANSCODE,
        directory=directory,
        start_ms=0,
        plan=plan,
        remote=True,
        remote_job_id=attempt_id,
    )
    manager = get_session_manager()
    manager._sessions[session_id] = remote
    source = client.portal.call(
        partial(issue_remote_grant, session_id=session_id, file_id=file_id, kind="source")
    )
    artifact = client.portal.call(
        partial(
            issue_remote_grant,
            session_id=session_id,
            file_id=file_id,
            kind="artifact",
            attempt_id=attempt_id,
        )
    )
    return {"session_id": session_id, "source": source, "artifact": artifact}


def test_remote_source_supports_range_without_mounting_nas(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    response = client.get(
        f"/api/v1/transcode-worker/sessions/{grants['session_id']}/source?token={grants['source']}",
        headers={"Range": "bytes=0-15"},
    )
    assert response.status_code == 206
    assert response.content == b"FAKE-MEDIA-BYTES"
    assert response.headers["accept-ranges"] == "bytes"


def test_remote_source_redirects_strm_to_the_cloud_url(client, tmp_path):
    """网盘条目交给远程 Worker 时，取源跳转到网盘直链：Worker 直接从网盘取，不经 NAS。"""
    file_id = seed(client, tmp_path, container="mkv", strm=True)
    grants = _install_remote_session(client, tmp_path, file_id)
    response = client.get(
        f"/api/v1/transcode-worker/sessions/{grants['session_id']}/source?token={grants['source']}",
        headers={"Range": "bytes=0-15"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == "https://pan.example.com/a.mkv"


# ---------------------------------------------------------------------------
# 内网直链由服务端转发（streaming.strm_needs_relay）
# ---------------------------------------------------------------------------

_LAN_BYTES = bytes(range(256)) * 64


@pytest.fixture
def lan_drive():
    """回环地址上的仿网盘：只认 Range，``/missing`` 回 404。"""
    seen: list[tuple[str, str | None]] = []
    agents: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            pass

        def do_GET(self) -> None:  # noqa: N802
            seen.append((self.path, self.headers.get("Range")))
            agents.append(self.headers.get("User-Agent"))
            if self.path.startswith("/missing"):
                self.send_error(404)
                return
            match = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
            start = int(match.group(1)) if match else 0
            end = int(match.group(2)) if match and match.group(2) else len(_LAN_BYTES) - 1
            body = _LAN_BYTES[start : end + 1]
            self.send_response(206 if match else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Accept-Ranges", "bytes")
            if match:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(_LAN_BYTES)}")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}", seen=seen, agents=agents)
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize(
    ("url", "relay"),
    [
        ("http://127.0.0.1:5244/d/a.mkv", True),
        ("http://192.168.1.10:5244/d/a.mkv", True),
        ("http://alist:5244/d/a.mkv", True),
        ("http://nas.local/d/a.mkv", True),
        ("http://100.101.102.103/d/a.mkv", True),
        ("http://[::1]:5244/d/a.mkv", True),
        ("https://pan.example.com/a.mkv", False),
        ("https://8.8.8.8/a.mkv", False),
        ("rtsp://192.168.1.10/live", False),
    ],
)
def test_relay_rule_only_targets_addresses_players_cannot_reach(url, relay):
    from movieclaw_playback.streaming import strm_needs_relay

    assert strm_needs_relay(url) is relay


def test_lan_strm_is_relayed_with_range(client, tmp_path, lan_drive):
    """回环 / 内网直链不 302（播放器连不上），服务端按 Range 原样转发；上游 404 透传。"""
    lan = f"{lan_drive.url}/d/a.mp4"
    file_id = seed(client, tmp_path, container="mp4", strm=True, strm_url=lan)
    url = start_session(client, file_id)["stream_url"]
    resp = client.get(url, headers={"Range": "bytes=100-199"}, follow_redirects=False)
    assert resp.status_code == 206
    assert resp.content == _LAN_BYTES[100:200]
    assert resp.headers["content-range"] == f"bytes 100-199/{len(_LAN_BYTES)}"
    assert lan_drive.seen[-1] == ("/d/a.mp4", "bytes=100-199")

    gone = seed(client, tmp_path, container="mp4", strm=True, strm_url=f"{lan_drive.url}/missing")
    assert client.get(start_session(client, gone)["stream_url"]).status_code == 404


def test_lan_strm_probe_and_relay_share_open_deadline(client, tmp_path, monkeypatch):
    import httpx

    from movieclaw_playback import streaming

    requests = []

    async def slow_origin(request):
        requests.append(request.headers.get("range"))
        if len(requests) == 1:
            await asyncio.sleep(0.1)
            return httpx.Response(200)
        if len(requests) == 2:
            await asyncio.sleep(0.06)
            raise httpx.ConnectError("connection reset")
        await asyncio.sleep(0.25)
        return httpx.Response(200, content=b"late media")

    monkeypatch.setattr(streaming, "REDIRECT_CHAIN_TIMEOUT", 0.3)
    monkeypatch.setattr(
        streaming,
        "_make_relay_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(slow_origin)),
    )
    file_id = seed(
        client, tmp_path, container="mp4", strm=True, strm_url="http://127.0.0.1/slow.mp4"
    )
    response = client.get(
        start_session(client, file_id)["stream_url"], headers={"Range": "bytes=100-199"}
    )
    assert requests == ["bytes=0-0", "bytes=100-199", "bytes=100-199"]
    assert response.status_code == 503
    assert response.headers["retry-after"] == "2"


def test_strm_request_headers_are_forwarded_by_the_relay(client, tmp_path, lan_drive):
    """strm 里写了 User-Agent：一律服务端转发，上游收到的是 strm 指定的头。"""
    lan = f"{lan_drive.url}/d/a.mp4|User-Agent=115Browser%2F27"
    file_id = seed(client, tmp_path, container="mp4", strm=True, strm_url=lan)
    resp = client.get(start_session(client, file_id)["stream_url"], headers={"Range": "bytes=0-9"})
    assert resp.status_code == 206 and resp.content == _LAN_BYTES[:10]
    assert lan_drive.agents[-1] == "115Browser/27"


def test_remote_worker_source_relays_lan_strm(client, tmp_path, lan_drive):
    """回环直链在 Worker 那台机器上不是同一个地址：NAS 转发，不 302。"""
    lan = f"{lan_drive.url}/d/a.mkv"
    file_id = seed(client, tmp_path, container="mkv", strm=True, strm_url=lan)
    grants = _install_remote_session(client, tmp_path, file_id)
    response = client.get(
        f"/api/v1/transcode-worker/sessions/{grants['session_id']}/source?token={grants['source']}",
        headers={"Range": "bytes=0-15"},
        follow_redirects=False,
    )
    assert response.status_code == 206
    assert response.content == _LAN_BYTES[:16]


def test_remote_disc_source_is_an_ffconcat_of_clip_urls(client, tmp_path):
    """原盘给 Worker 的源是 ffconcat 清单：各段是相对地址（按清单自己的地址解析，
    反向代理子路径也对得上），沿用同一个令牌，每段自带断线续读参数。"""
    file_id = client.portal.call(partial(_seed_disc, tmp_path))
    grants = _install_remote_session(client, tmp_path, file_id)
    base = f"/api/v1/transcode-worker/sessions/{grants['session_id']}"
    response = client.get(f"{base}/source.ffconcat?token={grants['source']}")
    assert response.status_code == 200
    token = quote(grants["source"], safe="")
    assert response.text.splitlines() == [
        "ffconcat version 1.0",
        f"file 'clips/0?token={token}'",
        "option rw_timeout 30000000",
        "option reconnect 1",
        "option reconnect_on_network_error 1",
        "option reconnect_delay_max 15",
        "inpoint 0.000000",
        "outpoint 300.000000",
        "duration 300.000000",
        f"file 'clips/1?token={token}'",
        "option rw_timeout 30000000",
        "option reconnect 1",
        "option reconnect_on_network_error 1",
        "option reconnect_delay_max 15",
        "inpoint 0.000000",
        "outpoint 300.000000",
        "duration 300.000000",
    ]


def test_remote_disc_clip_supports_range_and_rejects_bad_requests(client, tmp_path):
    file_id = client.portal.call(partial(_seed_disc, tmp_path))
    grants = _install_remote_session(client, tmp_path, file_id)
    base = f"/api/v1/transcode-worker/sessions/{grants['session_id']}"
    response = client.get(
        f"{base}/clips/1?token={grants['source']}", headers={"Range": "bytes=0-3"}
    )
    assert response.status_code == 206
    assert response.content == b"M2TS"
    assert response.headers["accept-ranges"] == "bytes"
    assert client.get(f"{base}/clips/2?token={grants['source']}").status_code == 404  # 越界
    # 错令牌、拿产物令牌冒充源令牌：与取源接口同一个验签入口，401
    assert client.get(f"{base}/clips/0?token=tampered").status_code == 401
    assert client.get(f"{base}/clips/0?token={grants['artifact']}").status_code == 401
    # 原盘是目录，没有单一源文件：旧的取源地址直接说明，不当成「文件不在磁盘上」
    assert client.get(f"{base}/source?token={grants['source']}").status_code == 404


def test_remote_poster_serves_the_small_card_of_this_jobs_item(client, tmp_path):
    """转码器面板的任务卡片海报：用这次任务的取源令牌换海报墙同源的小图。"""
    import io

    from PIL import Image

    from movieclaw_api.services import media_scrape
    from movieclaw_db.models import MediaMetadata
    from movieclaw_db.models.base import utcnow

    file_id = seed(client, tmp_path, container="mkv")

    async def _add_poster() -> None:
        async with get_database().session() as session:
            row = await session.get(LibraryFile, file_id)
            rel = f"{row.media_item_id}/poster.jpg"
            target = media_scrape.assets_root_resolved() / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (600, 900), "red").save(target, "JPEG")
            session.add(
                MediaMetadata(media_item_id=row.media_item_id, poster_file=rel, scraped_at=utcnow())
            )
            await session.commit()

    grants = _install_remote_session(client, tmp_path, file_id)
    base = f"/api/v1/transcode-worker/sessions/{grants['session_id']}"
    # 还没有海报：404，面板保留占位图标
    assert client.get(f"{base}/poster?token={grants['source']}").status_code == 404

    client.portal.call(_add_poster)
    response = client.get(f"{base}/poster?token={grants['source']}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/webp"
    image = Image.open(io.BytesIO(response.content))
    assert image.width <= 328  # poster-card 预设，不把原图整张发给转码器
    # 令牌不对（包括拿产物令牌冒充）：与取源接口同一个验签入口
    assert client.get(f"{base}/poster?token=tampered").status_code == 401
    assert client.get(f"{base}/poster?token={grants['artifact']}").status_code == 401


def test_remote_artifact_upload_is_atomic_and_attempt_scoped(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    session_id = grants["session_id"]
    endpoint = f"/api/v1/transcode-worker/sessions/{session_id}/artifacts/seg00000.m4s"
    target = Path(get_settings().transcode_dir) / session_id / "seg00000.m4s"
    target.write_bytes(b"OLD")

    uploaded = client.put(f"{endpoint}?token={grants['artifact']}", content=b"NEW-SEGMENT")
    assert uploaded.status_code == 201
    assert target.read_bytes() == b"NEW-SEGMENT"

    stale = client.portal.call(
        partial(
            issue_remote_grant,
            session_id=session_id,
            file_id=file_id,
            kind="artifact",
            attempt_id="old-attempt",
        )
    )
    rejected = client.put(f"{endpoint}?token={stale}", content=b"STALE")
    assert rejected.status_code == 404
    assert target.read_bytes() == b"NEW-SEGMENT"


def _request_that_disconnects_after_body(
    body: bytes, *, declared_length: int
) -> Request:
    """模拟代理在请求体后关闭连接，覆盖 ffmpeg HLS PUT 的异常边界。"""
    messages = iter(
        [
            {
                "type": "http.request",
                "body": body,
                "more_body": True,
            },
            {"type": "http.disconnect"},
        ]
    )

    async def receive() -> dict:
        return next(messages)

    path = "/api/v1/transcode-worker/sessions/remote-session-test/artifacts/live.m3u8"
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "PUT",
            "scheme": "https",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [(b"content-length", str(declared_length).encode())],
            "client": ("worker", 1234),
            "server": ("nas", 443),
            "root_path": "",
        },
        receive,
    )


def test_remote_artifact_upload_keeps_complete_body_on_client_disconnect(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    body = b"#EXTM3U\n#EXT-X-VERSION:7\n"
    request = _request_that_disconnects_after_body(body, declared_length=len(body))

    response = client.portal.call(
        partial(
            put_transcode_artifact,
            session_id=grants["session_id"],
            name="live.m3u8",
            request=request,
            token=grants["artifact"],
        )
    )

    target = Path(get_settings().transcode_dir) / grants["session_id"] / "live.m3u8"
    assert response.status_code == 201
    assert target.read_bytes() == body
    assert not list(target.parent.glob("*.upload"))


def _request_with_chunked_body(body: bytes) -> Request:
    """模拟 FFmpeg HLS 的 chunked PUT，覆盖无 Content-Length 的正常结束。"""
    midpoint = max(1, len(body) // 2)
    messages = iter(
        [
            {
                "type": "http.request",
                "body": body[:midpoint],
                "more_body": True,
            },
            {
                "type": "http.request",
                "body": body[midpoint:],
                "more_body": True,
            },
            {"type": "http.request", "body": b"", "more_body": False},
        ]
    )

    async def receive() -> dict:
        return next(messages)

    path = "/api/v1/transcode-worker/sessions/remote-session-test/artifacts/live.m3u8"
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "PUT",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [(b"transfer-encoding", b"chunked")],
            "client": ("worker", 1234),
            "server": ("nas", 80),
            "root_path": "",
        },
        receive,
    )


def test_remote_artifact_upload_accepts_complete_chunked_body(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    body = b'#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n'
    request = _request_with_chunked_body(body)

    response = client.portal.call(
        partial(
            put_transcode_artifact,
            session_id=grants["session_id"],
            name="live.m3u8",
            request=request,
            token=grants["artifact"],
        )
    )

    target = Path(get_settings().transcode_dir) / grants["session_id"] / "live.m3u8"
    assert response.status_code == 201
    assert target.read_bytes() == body
    assert not list(target.parent.glob("*.upload"))


def test_remote_artifact_upload_discards_partial_body_on_client_disconnect(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    body = b"partial-playlist"
    request = _request_that_disconnects_after_body(body, declared_length=len(body) + 1)

    response = client.portal.call(
        partial(
            put_transcode_artifact,
            session_id=grants["session_id"],
            name="live.m3u8",
            request=request,
            token=grants["artifact"],
        )
    )

    target = Path(get_settings().transcode_dir) / grants["session_id"] / "live.m3u8"
    assert response.status_code == 499
    assert not target.exists()
    assert not list(target.parent.glob("*.upload"))
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    assert session.remote_failed_segments == set()
    assert session.remote_uploads[-1].status == 499


def test_remote_artifact_segment_client_disconnect_is_not_booked_as_failure(client, tmp_path):
    """回归（issue #286）：分片上传被客户端掐断（多半是 NAS 自己 force-stop
    旧轮次造成的）只留诊断记录，不进补片台账，否则会触发无限补片重启。"""
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    body = b"half-a-segment"
    request = _request_that_disconnects_after_body(body, declared_length=len(body) + 1)

    response = client.portal.call(
        partial(
            put_transcode_artifact,
            session_id=grants["session_id"],
            name="seg00003.m4s",
            request=request,
            token=grants["artifact"],
        )
    )

    assert response.status_code == 499
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    assert session.remote_failed_segments == set()
    assert session.remote_uploads[-1].name == "seg00003.m4s"
    assert session.remote_uploads[-1].status == 499


def test_remote_artifact_rejected_segment_is_booked_for_retry(client, tmp_path, monkeypatch):
    """NAS 明确拒收（413）仍然记进补片台账——补片机制是为这类真实失败准备的。"""
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    monkeypatch.setattr(
        routes_transcode_worker,
        "effective_remote_transcode_config",
        lambda: SimpleNamespace(max_artifact_bytes=8),
    )
    request = _request_with_chunked_body(b"x" * 32)

    with pytest.raises(HTTPException) as excinfo:
        client.portal.call(
            partial(
                put_transcode_artifact,
                session_id=grants["session_id"],
                name="seg00004.m4s",
                request=request,
                token=grants["artifact"],
            )
        )

    assert excinfo.value.status_code == 413
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    assert session.remote_failed_segments == {4}


def test_playback_diagnostics_reports_remote_execution_and_upload_gap(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    session.remote_worker_id = "mac-mini"
    session.hw_backend = "videotoolbox"
    session.segment_plan = SegmentPlan(
        boundaries=tuple(float(i * 4) for i in range(10)), duration_s=40.0
    )
    session.head_segment = 3
    session.completed_segments = {3}
    session.pending_segments[5] = 1
    session.last_requested_segment = 5
    session.last_requested_at_ms = 2_000
    session.last_served_segment = 4
    # 旧的并行请求可能晚于当前请求完成，不能让它把诊断游标退回 4。
    session.last_served_at_ms = 3_000
    session.last_segment_wait_ms = 2300
    session.last_segment_status = 404
    session.error = "source=https://nas.example/stream?token=secret"
    # 500 = NAS 写盘失败这类真实失败，进补片台账；499（客户端中断）自
    # issue #286 起只留诊断记录，不进台账。
    for name, status in (
        ("seg00002.m4s", 500),
        ("seg00004.m4s", 500),
        ("seg00005.m4s", 500),
        ("seg00005.m4s", 499),
    ):
        session.record_remote_upload(
            name,
            status=status,
            received_bytes=123,
            content_length=456,
            transfer_encoding="chunked",
        )
    token = client.portal.call(
        partial(
            issue_stream_token,
            member_id=0,
            file_id=file_id,
            session_id=grants["session_id"],
        )
    )

    response = client.get(
        f"{_PB}/sessions/{grants['session_id']}/diagnostics?token={token}"
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["processing_mode"] == "remote-hardware"
    assert data["execution_location"] == "remote_worker"
    assert data["backend"] == "videotoolbox"
    assert data["encoder"] == "h264_videotoolbox"
    assert data["worker_id"] == "mac-mini"
    assert data["worker_online"] is False
    assert data["highest_produced_segment"] == 3
    assert data["failed_segments"] == [5]
    assert data["historical_failed_segments"] == [2, 4]
    assert data["recent_uploads"][0]["name"] == "seg00005.m4s"
    assert data["recent_uploads"][0]["status"] == 499
    assert "secret" not in data["session_error"]


def test_playback_diagnostics_reports_remote_ffmpeg_failure_details(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    registry = get_remote_worker_registry()
    registry._job_states["remote-attempt-test"] = {
        "type": "job.failed",
        "job_id": "remote-attempt-test",
        "exit_code": 187,
        "error": "ffmpeg 退出码：187",
        "stderr_tail": "HTTP 输出失败 token=secret",
    }
    try:
        token = client.portal.call(
            partial(
                issue_stream_token,
                member_id=0,
                file_id=file_id,
                session_id=grants["session_id"],
            )
        )
        response = client.get(
            f"{_PB}/sessions/{grants['session_id']}/diagnostics?token={token}"
        )
    finally:
        registry._job_states.pop("remote-attempt-test", None)

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["job_exit_code"] == 187
    assert data["job_error"] == "ffmpeg 退出码：187"
    assert "token=<redacted>" in data["job_stderr_tail"]


def test_remote_artifact_upload_maps_disk_quota_to_507(
    client, tmp_path, monkeypatch
):
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)

    def fail_replace(_source, _target):
        raise OSError(errno.EDQUOT, "Disc quota exceeded")

    monkeypatch.setattr(routes_transcode_worker.os, "replace", fail_replace)
    response = client.put(
        f"/api/v1/transcode-worker/sessions/{grants['session_id']}/artifacts/init.mp4"
        f"?token={grants['artifact']}",
        content=b"INIT",
    )

    assert response.status_code == 507
    assert response.json()["code"] == "INSUFFICIENT_STORAGE"
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    assert session.remote_uploads[-1].status == 500


def test_remote_artifact_upload_rejects_oversized_body(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    configured = client.put(
        "/api/v1/transcode-worker/config",
        json={
            "enabled": False,
            "max_artifact_bytes": 3,
        },
    )
    assert configured.status_code == 200

    response = client.put(
        f"/api/v1/transcode-worker/sessions/{grants['session_id']}/artifacts/init.mp4"
        f"?token={grants['artifact']}",
        content=b"TOO-LONG",
    )
    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"


def test_remote_artifact_upload_rejects_finished_job(client, tmp_path):
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    registry = get_remote_worker_registry()
    registry._job_states["remote-attempt-test"] = {"type": "job.failed"}
    try:
        response = client.put(
            f"/api/v1/transcode-worker/sessions/{grants['session_id']}/artifacts/init.mp4"
            f"?token={grants['artifact']}",
            content=b"STALE",
        )
        assert response.status_code == 404
    finally:
        registry._job_states.pop("remote-attempt-test", None)


def _mpls_bytes(*items: tuple[str, int, int]) -> bytes:
    body = bytearray(b"\0\0" + len(items).to_bytes(2, "big") + b"\0\0")
    for clip_id, in_time, out_time in items:
        core = (
            clip_id.encode("ascii")
            + b"M2TS"
            + b"\0\0"
            + b"\0"
            + in_time.to_bytes(4, "big")
            + out_time.to_bytes(4, "big")
        )
        body += len(core).to_bytes(2, "big") + core
    header = bytearray(b"MPLS0100" + (20).to_bytes(4, "big") + b"\0" * 8)
    return bytes(header + len(body).to_bytes(4, "big") + body)


_DISC_NATIVE = {**CAPABILITY, "universal": True, "disc_image": True, "disc_folder": True}


def test_disc_capable_player_gets_the_folder_listing_and_clip_bytes(client, tmp_path):
    """多剪辑原盘对能读目录的播放器（自研引擎）目录直推：会话给目录清单地址与主播放列表名，
    清单里每个文件自带取流地址，按 Range 出字节——不建会话、不起 ffmpeg（disc-direct-play.md）。"""
    file_id = client.portal.call(partial(_seed_disc, tmp_path))
    data = start_session(client, file_id, capability=_DISC_NATIVE)
    assert data["decision"]["tier"] == 0 and data["session_id"] is None
    assert data["decision"]["disc"] == "folder"
    assert data["decision"]["disc_playlist"] == "00001.mpls"
    assert data["stream_url"].startswith(f"{_PB}/files/{file_id}/disc?token=")

    # 引擎的读取器不带登录凭据，只凭地址里的签名 token（与原文件直出同一个公开取流区）
    client.cookies.clear()
    listing = client.get(data["stream_url"])
    assert listing.status_code == 200, listing.text
    body = listing.json()["data"]
    assert body["playlist"] == "00001.mpls"
    files = {f["path"]: f for f in body["files"]}
    assert set(files) == {
        "BDMV/PLAYLIST/00001.mpls",
        "BDMV/CLIPINF/00001.clpi",
        "BDMV/CLIPINF/00002.clpi",
        "BDMV/STREAM/00001.m2ts",
        "BDMV/STREAM/00002.m2ts",
    }
    clip = files["BDMV/STREAM/00001.m2ts"]
    assert clip["size"] == 256
    part = client.get(clip["url"], headers={"Range": "bytes=0-3"})
    assert part.status_code == 206 and part.content == b"M2TS"


def test_disc_folder_only_serves_whitelisted_files_of_this_disc(client, tmp_path):
    """目录取流是路径穿越的防线：只认白名单里、清单中真实存在的文件；别的文件的令牌不通用。"""
    file_id = client.portal.call(partial(_seed_disc, tmp_path))
    other_id = client.portal.call(partial(_seed_disc, tmp_path))
    data = start_session(client, file_id, capability=_DISC_NATIVE)
    token = data["stream_url"].split("token=", 1)[1]
    base = f"{_PB}/files/{file_id}/disc"
    bad = (
        "BDMV/STREAM/..%2FPLAYLIST/00001.mpls",
        "BDMV/META/DL/bdmt_eng.xml",
        "BDMV/STREAM/99999.m2ts",
    )
    for rel in bad:
        assert client.get(f"{base}/{rel}?token={token}").status_code == 404, rel
    assert client.get(f"{_PB}/files/{other_id}/disc?token={token}").status_code == 404
    assert client.get(f"{base}/BDMV/STREAM/00001.m2ts?token=forged").status_code == 404


def test_disc_with_upper_case_stream_names_is_served(client, tmp_path):
    """扩展名是 .M2TS 的盘：区分大小写的 NAS 上按小写拼路径就是 404。清单保留盘上的真实名字，
    取文件大小写不敏感；单剪辑直出与 concat 用的剪辑路径也按实际目录项解析。"""
    from movieclaw_api.services.playback.disc_source import disc_source_for_file

    file_id = client.portal.call(partial(_seed_disc, tmp_path))

    async def _rename():
        async with get_database().session() as session:
            row = await session.get(LibraryFile, file_id)
            stream = Path(row.file_path) / "BDMV" / "STREAM"
            for clip in ("00001", "00002"):
                (stream / f"{clip}.m2ts").rename(stream / f"{clip}.M2TS")
            return row

    row = client.portal.call(_rename)
    names = [c.path.name for c in disc_source_for_file(row).clips]
    assert names == ["00001.M2TS", "00002.M2TS"]
    data = start_session(client, file_id, capability=_DISC_NATIVE)
    paths = [f["path"] for f in client.get(data["stream_url"]).json()["data"]["files"]]
    assert "BDMV/STREAM/00001.M2TS" in paths
    token = data["stream_url"].split("token=", 1)[1]
    response = client.get(f"{_PB}/files/{file_id}/disc/BDMV/STREAM/00001.m2ts?token={token}")
    assert response.status_code == 200 and response.content == b"M2TS" * 64


_BLURAY_CLIPS = {**CAPABILITY, "local_tracks": True, "bluray_clips": True}


def test_bluray_clip_player_gets_the_clip_manifest_and_clip_bytes(client, tmp_path):
    """按剪辑清单播放的播放器（Android 统一引擎）：会话给档 0、交付方式 clips，清单里是服务端
    选的主片——各段的取流地址、IN/OUT、CLPI 入口点表——与各轨的编号；剪辑按 Range 出原字节，
    不建会话、不起 ffmpeg（disc-clip-play.md）。"""
    file_id = client.portal.call(partial(_seed_disc, tmp_path))
    data = start_session(client, file_id, capability=_BLURAY_CLIPS)
    assert data["decision"]["tier"] == 0 and data["decision"]["disc"] == "clips"
    assert data["decision"]["disc_playlist"] == "00001.mpls"
    token = data["stream_url"].split("token=", 1)[1]

    # 引擎的读取器不带登录凭据，只凭签名 token
    client.cookies.clear()
    manifest = client.get(f"{_PB}/files/{file_id}/bluray?token={token}")
    assert manifest.status_code == 200, manifest.text
    body = manifest.json()["data"]
    assert body["playlist"] == "00001.mpls"
    assert [(c["in_time"], c["out_time"]) for c in body["clips"]] == [(0, 45_000 * 300)] * 2
    first = body["clips"][0]
    assert len(first["entry_pts"]) == len(first["entry_spn"]) == 75
    # EP_map 的 PTS 丢了低 8 位（约 5.7 毫秒），关键帧照样落在它之后
    assert first["entry_pts"][0] == 0 and 0 <= 45_000 * 4 - first["entry_pts"][1] < 256
    assert body["audio"] == [
        {"ref": "embedded:0", "pid": None, "codec": "aac", "language": None, "channels": 2}
    ]
    part = client.get(first["url"], headers={"Range": "bytes=0-3"})
    assert part.status_code == 206 and part.content == b"M2TS"
    assert client.get(f"{_PB}/files/{file_id}/bluray/2?token={token}").status_code == 404
    assert client.get(f"{_PB}/files/{file_id}/bluray?token=forged").status_code == 404


def test_bluray_image_clips_are_served_from_their_extents_in_the_image(client, tmp_path):
    """蓝光镜像：清单与原盘目录同一形态，剪辑由服务端把镜像上的区间拼成独立文件供出。"""
    from tests.api.test_iso_source import _bluray_image

    image, first, second = _bluray_image(metadata=False)
    file_id = seed(client, tmp_path, container="iso", data=image)
    data = start_session(client, file_id, capability=_BLURAY_CLIPS)
    assert data["decision"]["tier"] == 0 and data["decision"]["disc"] == "clips"
    token = data["stream_url"].split("token=", 1)[1]
    body = client.get(f"{_PB}/files/{file_id}/bluray?token={token}").json()["data"]
    assert body["playlist"] == "00800.mpls"
    for clip, payload in zip(body["clips"], (first, second), strict=True):
        whole = client.get(clip["url"])
        assert whole.status_code == 200 and whole.content == payload
    tail = client.get(body["clips"][0]["url"], headers={"Range": f"bytes={len(first) - 4}-"})
    assert tail.status_code == 206 and tail.content == first[-4:]


def test_dvd_folder_has_no_bluray_clip_manifest(client, tmp_path):
    file_id = client.portal.call(partial(_seed_dvd_folder, tmp_path))
    data = start_session(client, file_id, capability=_DISC_NATIVE)
    token = data["stream_url"].split("token=", 1)[1]
    assert client.get(f"{_PB}/files/{file_id}/bluray?token={token}").status_code == 404


async def _seed_dvd_folder(tmp_path: Path) -> int:
    """落一个最小的 DVD 目录：菜单与一个标题集的信息文件、两段节目流，外加一个不该直推的文件。"""
    n = next(_seed_counter)
    disc = tmp_path / f"dvds{n}" / "Old Movie (1979)"
    video_ts = disc / "VIDEO_TS"
    video_ts.mkdir(parents=True)
    for name in ("VIDEO_TS.IFO", "VIDEO_TS.BUP", "VTS_01_0.IFO", "VTS_01_0.BUP"):
        (video_ts / name).write_bytes(b"DVDVIDEO" * 8)
    (video_ts / "VTS_01_1.VOB").write_bytes(b"VOB1" * 64)
    (video_ts / "VTS_01_2.VOB").write_bytes(b"VOB2" * 32)
    (video_ts / "notes.txt").write_bytes(b"x")
    async with get_database().session() as session:
        library = await LibraryRepository(session).create(
            name=f"DVD 库{n}", kind="movie", root_paths=[str(disc.parent)]
        )
        item = MediaItem(kind="movie", tmdb_id=7000 + n, title=f"DVD{n}", original_title=f"DVD{n}")
        session.add(item)
        await session.flush()
        row = LibraryFile(
            library_id=library.id,
            media_item_id=item.id,
            file_path=str(disc),
            size_bytes=4096,
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            container="dvd",
            video_codec="mpeg2video",
            resolution="480p",
            duration_seconds=5400,
            audio_streams=[{"codec": "ac3", "channels": 6, "default": True}],
        )
        session.add(row)
        await session.commit()
        return row.id


def test_dvd_folder_is_pushed_as_a_folder_listing(client, tmp_path):
    """DVD 目录对能读目录的播放器（自研引擎）目录直推：清单只列 VIDEO_TS 里的 IFO / BUP / VOB，
    按 Range 出字节。原来落到「原文件直连」，取的是个文件夹，一律 404、App 只好降级。"""
    file_id = client.portal.call(partial(_seed_dvd_folder, tmp_path))
    data = start_session(client, file_id, capability=_DISC_NATIVE)
    assert data["decision"]["tier"] == 0 and data["decision"]["disc"] == "folder"
    assert data["decision"]["disc_playlist"] is None
    assert data["stream_url"].startswith(f"{_PB}/files/{file_id}/disc?token=")

    client.cookies.clear()
    listing = client.get(data["stream_url"])
    assert listing.status_code == 200, listing.text
    files = {f["path"]: f for f in listing.json()["data"]["files"]}
    assert set(files) == {
        "VIDEO_TS/VIDEO_TS.IFO",
        "VIDEO_TS/VIDEO_TS.BUP",
        "VIDEO_TS/VTS_01_0.IFO",
        "VIDEO_TS/VTS_01_0.BUP",
        "VIDEO_TS/VTS_01_1.VOB",
        "VIDEO_TS/VTS_01_2.VOB",
    }
    vob = files["VIDEO_TS/VTS_01_2.VOB"]
    assert vob["size"] == 128
    part = client.get(vob["url"], headers={"Range": "bytes=0-3"})
    assert part.status_code == 206 and part.content == b"VOB2"
    token = data["stream_url"].split("token=", 1)[1]
    base = f"{_PB}/files/{file_id}/disc"
    assert client.get(f"{base}/VIDEO_TS/notes.txt?token={token}").status_code == 404


def test_iso_is_streamed_as_raw_bytes_and_explained_to_browsers(client, tmp_path):
    """ISO：全解码播放器拿到原字节直推（引擎用 bytes=0-0 取总长），申报了能读镜像的标 disc=image；
    指望服务端换封装的浏览器拿到明确的「放不了」，而不是开会话后 404。"""
    file_id = seed(client, tmp_path, container="iso", codec=None)
    data = start_session(client, file_id, capability=_DISC_NATIVE)
    assert data["decision"]["tier"] == 0 and data["decision"]["disc"] == "image"
    assert data["stream_url"].startswith(f"{_PB}/files/{file_id}/stream?token=")
    head = client.get(data["stream_url"], headers={"Range": "bytes=0-0"})
    assert head.status_code == 206
    assert head.headers["content-range"] == "bytes 0-0/1024"

    browser = start_session(client, file_id)
    assert browser["decision"]["outcome"] == "rejected"
    assert "ISO" in browser["decision"]["reason"]


async def _seed_disc(tmp_path: Path) -> int:
    """落一张两段剪辑的最小原盘（H.264，让 H.264-only 的浏览器能走 remux）。"""
    from tests.api.test_bluray_clpi import _clpi_with_ep_map

    from movieclaw_api.services.library.bluray import disc_playlist_record, read_main_playlist

    n = next(_seed_counter)
    disc = tmp_path / f"discs{n}" / "Movie (2020)"
    (disc / "BDMV" / "PLAYLIST").mkdir(parents=True)
    (disc / "BDMV" / "STREAM").mkdir()
    (disc / "BDMV" / "CLIPINF").mkdir()
    for clip in ("00001", "00002"):
        (disc / "BDMV" / "STREAM" / f"{clip}.m2ts").write_bytes(b"M2TS" * 64)
        # 每 4 秒一个关键帧的 EP_map：决策能走 remux，VOD 分片规划能算出来
        (disc / "BDMV" / "CLIPINF" / f"{clip}.clpi").write_bytes(
            _clpi_with_ep_map({0x1011: [45_000 * 4 * k for k in range(75)]})
        )
    (disc / "BDMV" / "PLAYLIST" / "00001.mpls").write_bytes(
        _mpls_bytes(("00001", 0, 45_000 * 300), ("00002", 0, 45_000 * 300))
    )
    async with get_database().session() as session:
        library = await LibraryRepository(session).create(
            name=f"原盘库{n}", kind="movie", root_paths=[str(disc.parent)]
        )
        item = MediaItem(
            kind="movie", tmdb_id=5000 + n, title=f"原盘{n}", original_title=f"Disc{n}"
        )
        session.add(item)
        await session.flush()
        row = LibraryFile(
            library_id=library.id,
            media_item_id=item.id,
            file_path=str(disc),
            size_bytes=4096,
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            container="bluray",
            video_codec="h264",
            resolution="1080p",
            duration_seconds=600,
            audio_streams=[{"codec": "aac", "channels": 2, "default": True}],
            disc_playlist=disc_playlist_record(read_main_playlist(disc)),
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row.id


def test_disc_session_feeds_ffmpeg_a_concat_list(client, tmp_path, monkeypatch):
    """原盘（disc-playback.md §3.4）：网页播放器起会话时 ffmpeg 的输入是会话目录里的
    concat 清单（-f concat），不是原盘目录；关键帧表来自 CLPI，时间轴是播放列表时间。"""
    calls: list[dict] = []

    def fake_build(
        plan, *, source_path, session_dir, start_ms=0, hw_backend=None, start_number=None, **kw
    ):
        calls.append({"source_path": source_path, "start_number": start_number, **kw})
        playlist = Path(session_dir) / "index.m3u8"
        return TranscodeCommand(
            argv=["python3", "-c", FAKE_FFMPEG, str(playlist)],
            playlist_path=playlist,
            init_path=Path(session_dir) / "init.mp4",
        )

    monkeypatch.setattr(session_mod, "build_hls_command", fake_build)
    file_id = client.portal.call(partial(_seed_disc, tmp_path))
    data = start_session(client, file_id)
    assert data["decision"]["tier"] == 1, data["decision"]
    assert data["session_id"]
    call = calls[-1]
    assert call.get("input_format") == "concat"
    assert call["source_path"].endswith("/source.concat")
    text = Path(call["source_path"]).read_text(encoding="utf-8")
    assert text.count("\nfile '") == 2 and "inpoint 0.000000" in text
    # CLPI 关键帧表可用 → VOD 预生成分片，时间轴是播放列表（文件）绝对时间
    assert call["start_number"] == 0
    assert data["timeline"] == "file"
    assert client.get(data["stream_url"]).status_code == 200
    assert client.delete(f"{_PB}/sessions/{data['session_id']}").status_code == 200


def _progressive_session(client: TestClient, tmp_path: Path) -> tuple[dict[str, str], Path]:
    """边产出边送的远程会话（docs/design/transcode-latency.md §5）。"""
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    session.progressive = True
    grants["file_id"] = str(file_id)
    endpoint = f"/api/v1/transcode-worker/sessions/{grants['session_id']}/artifacts/seg00003.m4s"
    return grants, Path(endpoint)


def test_progressive_parts_append_in_order_and_land_atomically(client, tmp_path):
    grants, endpoint = _progressive_session(client, tmp_path)
    token = grants["artifact"]
    directory = Path(get_settings().transcode_dir) / grants["session_id"]
    target = directory / "seg00003.m4s"
    partial_path = directory / ".seg00003.m4s.partial"

    assert client.put(f"{endpoint}?token={token}&part=0", content=b"AAA").status_code == 201
    assert partial_path.read_bytes() == b"AAA"
    assert not target.exists(), "没收齐之前不能出现正式分片"
    # 重传已经收下的块：幂等，不写重
    assert client.put(f"{endpoint}?token={token}&part=0", content=b"AAA").status_code == 201
    # 跳块：中间丢了一块，回 409 让 Worker 改整段重传
    assert client.put(f"{endpoint}?token={token}&part=2", content=b"CCC").status_code == 409
    assert client.put(f"{endpoint}?token={token}&part=1", content=b"BBB").status_code == 201
    final = client.put(f"{endpoint}?token={token}&part=2&final=1", content=b"")
    assert final.status_code == 201

    assert target.read_bytes() == b"AAABBB"
    assert not partial_path.exists()
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    assert session.remote_uploads[-1].status == 201
    assert session.remote_uploads[-1].received_bytes == 6
    assert 3 not in session.partials
    events = [entry["ev"] for entry in session.timeline]
    assert "frag" in events and "landed" in events


def test_progressive_parts_are_refused_for_whole_segment_sessions(client, tmp_path):
    grants, endpoint = _progressive_session(client, tmp_path)
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    session.progressive = False
    response = client.put(f"{endpoint}?token={grants['artifact']}&part=0", content=b"AAA")
    assert response.status_code == 404


def test_progressive_restart_rewrites_the_segment_from_part_zero(client, tmp_path):
    """seek 重启后新一轮从第 0 块重写同一个分片：旧的作废，跟着它下发的连接随之中断。"""
    grants, endpoint = _progressive_session(client, tmp_path)
    first = client.put(f"{endpoint}?token={grants['artifact']}&part=0", content=b"OLD")
    assert first.status_code == 201
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    old = session.partials[3]

    session.remote_job_id = "next-attempt"
    fresh = client.portal.call(
        partial(
            issue_remote_grant,
            session_id=grants["session_id"],
            file_id=int(grants["file_id"]),
            kind="artifact",
            attempt_id="next-attempt",
        )
    )
    # 新一轮不从第 0 块开始不认
    assert client.put(f"{endpoint}?token={fresh}&part=1", content=b"X").status_code == 409
    assert client.put(f"{endpoint}?token={fresh}&part=0", content=b"NEW").status_code == 201
    assert old.failed
    directory = Path(get_settings().transcode_dir) / grants["session_id"]
    assert (directory / ".seg00003.m4s.partial").read_bytes() == b"NEW"
    # 上一轮的迟到块：令牌轮次对不上，直接拒
    late = client.put(f"{endpoint}?token={grants['artifact']}&part=1", content=b"LATE")
    assert late.status_code == 404


def test_progressive_part_cut_mid_body_is_rolled_back(client, tmp_path):
    """一块没收完连接就断了：截回这一块之前，Worker 重传时不会写重。"""
    grants, endpoint = _progressive_session(client, tmp_path)
    token = grants["artifact"]
    assert client.put(f"{endpoint}?token={token}&part=0", content=b"AAA").status_code == 201
    request = _request_that_disconnects_after_body(b"half", declared_length=10)
    request.scope["query_string"] = b"part=1"
    response = client.portal.call(
        partial(
            put_transcode_artifact,
            session_id=grants["session_id"],
            name="seg00003.m4s",
            request=request,
            token=token,
        )
    )
    assert response.status_code == 499
    directory = Path(get_settings().transcode_dir) / grants["session_id"]
    assert (directory / ".seg00003.m4s.partial").read_bytes() == b"AAA"
    assert client.put(f"{endpoint}?token={token}&part=1", content=b"BBB").status_code == 201
    assert (directory / ".seg00003.m4s.partial").read_bytes() == b"AAABBB"


@pytest.mark.asyncio
async def test_partial_segment_response_follows_growth_until_complete(tmp_path):
    """边产出边送：先送已有的字节，文件长一截送一截，收齐正常收尾。

    docs/design/transcode-latency.md §5。"""
    path = tmp_path / ".seg00001.m4s.partial"
    path.write_bytes(b"FRAG1")
    segment = session_mod.PartialSegment(index=1, path=path, job="j", size=5, next_part=1)
    response = routes_playback._PartialSegmentResponse(
        segment, final_path=tmp_path / "seg00001.m4s"
    )
    sent: list[dict] = []
    first_body = asyncio.Event()

    async def send(message: dict) -> None:
        sent.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            first_body.set()

    never = asyncio.Event()

    async def receive() -> dict:
        await never.wait()
        return {"type": "http.disconnect"}

    task = asyncio.ensure_future(response({"type": "http"}, receive, send))
    await asyncio.wait_for(first_body.wait(), 2)
    with path.open("ab") as handle:
        handle.write(b"FRAG2")
    segment.size = 10
    segment.notify()
    await asyncio.sleep(0.05)
    path.rename(tmp_path / "seg00001.m4s")  # 收齐改名：打开着的文件照样读
    segment.done = True
    segment.notify()
    await asyncio.wait_for(task, 2)

    headers = dict(sent[0]["headers"])
    assert b"content-length" not in headers, "长度未知，必须分块传输"
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"x-movieclaw-partial-segment"] == b"1"
    assert headers[b"x-accel-buffering"] == b"no"
    bodies = [m for m in sent if m["type"] == "http.response.body"]
    assert b"".join(m["body"] for m in bodies) == b"FRAG1FRAG2"
    assert bodies[-1]["more_body"] is False


@pytest.mark.asyncio
async def test_partial_segment_response_aborts_without_final_chunk(tmp_path):
    """分片作废（seek 重启）：不发结束块直接返回，客户端丢掉半截重新请求。"""
    path = tmp_path / ".seg00001.m4s.partial"
    path.write_bytes(b"FRAG1")
    segment = session_mod.PartialSegment(index=1, path=path, job="j", size=5, next_part=1)
    response = routes_playback._PartialSegmentResponse(
        segment, final_path=tmp_path / "seg00001.m4s"
    )
    sent: list[dict] = []

    async def send(message: dict) -> None:
        sent.append(message)

    never = asyncio.Event()

    async def receive() -> dict:
        await never.wait()
        return {"type": "http.disconnect"}

    task = asyncio.ensure_future(response({"type": "http"}, receive, send))
    await asyncio.sleep(0.05)
    segment.failed = True
    segment.notify()
    await asyncio.wait_for(task, 2)
    bodies = [m for m in sent if m["type"] == "http.response.body"]
    assert bodies and all(m["more_body"] for m in bodies), "作废的分片不能正常收尾"


def _partial_segment_response(tmp_path: Path, calls: list[str]):
    path = tmp_path / ".seg00001.m4s.partial"
    path.write_bytes(b"FRAG1")
    segment = session_mod.PartialSegment(index=1, path=path, job="j", size=5, next_part=1)
    response = routes_playback._PartialSegmentResponse(
        segment,
        final_path=tmp_path / "seg00001.m4s",
        on_disconnect=lambda: calls.append("gone"),
    )
    return segment, response


@pytest.mark.asyncio
async def test_partial_segment_response_reports_a_client_that_leaves_early(tmp_path):
    """跟着下发的分片还没收齐客户端就走了（页签直接关闭）：登记一次断开。"""
    calls: list[str] = []
    _, response = _partial_segment_response(tmp_path, calls)
    gone = asyncio.Event()

    async def receive() -> dict:
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            gone.set()
            await asyncio.sleep(0.05)  # 让监听断开的后台任务跑一轮

    await asyncio.wait_for(response({"type": "http"}, receive, send), 2)
    assert calls == ["gone"]


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["complete", "abort"])
async def test_partial_segment_response_does_not_report_a_normal_ending(tmp_path, ending):
    """收齐、或作废（seek 重启）都不是客户端走了：不登记断开。"""
    calls: list[str] = []
    segment, response = _partial_segment_response(tmp_path, calls)
    never = asyncio.Event()

    async def receive() -> dict:
        await never.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        return None

    task = asyncio.ensure_future(response({"type": "http"}, receive, send))
    await asyncio.sleep(0.05)
    if ending == "complete":
        segment.done = True
    else:
        segment.failed = True
    segment.notify()
    await asyncio.wait_for(task, 2)
    assert calls == []


# ---------------------------------------------------------------------------
# 分片被掐断 → 登记到会话 → 心跳巡检提前回收（页签直接关闭、DELETE 发不出的场景）
# ---------------------------------------------------------------------------


async def _get_cut_after_first_chunk(app, path: str, query: str) -> list[dict]:
    """走完整的应用（路由、中间件）取一个地址；收到第一块就像页签被关了那样断开。"""
    sent: list[dict] = []
    gone = asyncio.Event()
    requested = False

    async def receive() -> dict:
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        sent.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            gone.set()
            await asyncio.sleep(0.05)  # 让监听断开的后台任务跑一轮，下一块读取前就看得到

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "headers": [(b"host", b"testserver"), (b"user-agent", b"Mozilla/5.0 Chrome/140")],
        "client": ("203.0.113.9", 50000),
        "server": ("testserver", 80),
        "root_path": "",
    }
    await app(scope, receive, send)
    return sent


def _segment_session(client: TestClient, tmp_path: Path, *, blocks: int = 3):
    """一个带多块分片文件的会话 + 取流令牌；令牌没有播放编号（旧令牌 / 网页都是这样）。"""
    file_id = seed(client, tmp_path, container="mkv")
    grants = _install_remote_session(client, tmp_path, file_id)
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    (session.directory / "seg00000.m4s").write_bytes(
        b"x" * (DisconnectAwareFileResponse.chunk_size * blocks)
    )
    return file_id, session


def _segment_url(client: TestClient, file_id: int, session, *, device_id=None) -> tuple[str, str]:
    token = client.portal.call(
        partial(
            issue_stream_token,
            member_id=0,
            file_id=file_id,
            session_id=session.id,
            device_id=device_id,
        )
    )
    return f"{_PB}/sessions/{session.id}/seg00000.m4s", f"token={token}"


@pytest.mark.parametrize("device_id", [None, "browser-x"])
def test_segment_cut_mid_response_is_registered_on_the_session(client, tmp_path, device_id):
    """分片送到一半客户端没了：按会话记下来；送完的不记。

    带设备标识的取流有活动页计量器，没有的（旧令牌、未识别文件）没有——两种都要登记。"""
    from movieclaw_playback import activity

    activity.reset()
    file_id, session = _segment_session(client, tmp_path)
    path, query = _segment_url(client, file_id, session, device_id=device_id)

    full = client.get(f"{path}?{query}")
    assert full.status_code == 200
    assert session.last_stream_disconnect_at is None

    sent = client.portal.call(partial(_get_cut_after_first_chunk, client.app, path, query))
    assert sent[0]["status"] == 200
    assert session.last_stream_disconnect_at is not None
    activity.reset()


@pytest.mark.parametrize(
    ("then", "reaped"),
    [("silence", 1), ("heartbeat", 0), ("next_segment", 0)],
)
def test_cut_segment_gets_the_session_reaped_early_only_if_nothing_follows(
    client, tmp_path, monkeypatch, then, reaped
):
    """页签直接关闭：之后什么都没来 → 提前回收；心跳或新的分片请求来了（seek 掐掉在途请求
    之后的常态）→ 照旧留着。"""
    file_id, session = _segment_session(client, tmp_path)
    path, query = _segment_url(client, file_id, session)
    monkeypatch.setattr(session_mod, "STREAM_DISCONNECT_REAP_S", 0.2)

    client.portal.call(partial(_get_cut_after_first_chunk, client.app, path, query))
    assert session.last_stream_disconnect_at is not None
    if then == "heartbeat":
        assert client.post(f"{_PB}/sessions/{session.id}/ping").status_code == 200
    elif then == "next_segment":
        assert client.get(f"{path}?{query}").status_code == 200
    time.sleep(0.3)

    assert client.portal.call(get_session_manager().reap) == reaped
    assert (get_session_manager().get(session.id) is None) == bool(reaped)


def test_partial_segment_cut_mid_response_is_registered_on_the_session(
    client, tmp_path, monkeypatch
):
    """边产出边送的分片（AVFoundation 客户端）走另一个响应类，同样要登记。"""
    file_id, session = _segment_session(client, tmp_path)
    session.progressive = True
    session.segment_plan = SegmentPlan(
        boundaries=tuple(float(i * 4) for i in range(10)), duration_s=40.0
    )
    partial_path = session.directory / ".seg00001.m4s.partial"
    partial_path.write_bytes(b"FRAG1")
    segment = session_mod.PartialSegment(index=1, path=partial_path, job="j", size=5, next_part=1)

    async def ensure_segment(_session, index, *, allow_partial=False):
        assert allow_partial, "只有渐进解码的客户端才该拿到半成品"
        return segment

    monkeypatch.setattr(get_session_manager(), "ensure_segment", ensure_segment)
    _, query = _segment_url(client, file_id, session)

    client.portal.call(
        partial(
            _get_cut_after_first_chunk,
            client.app,
            f"{_PB}/sessions/{session.id}/seg00001.m4s",
            f"{query}&partial=1",
        )
    )
    assert session.last_stream_disconnect_at is not None


def test_whole_segment_upload_supersedes_a_half_written_partial(client, tmp_path):
    """Worker 分块传不下去改成整段重传：写到一半的作废，正式分片是整段的内容。"""
    grants, endpoint = _progressive_session(client, tmp_path)
    token = grants["artifact"]
    assert client.put(f"{endpoint}?token={token}&part=0", content=b"AAA").status_code == 201
    session = get_session_manager().get(grants["session_id"])
    assert session is not None
    half = session.partials[3]
    assert client.put(f"{endpoint}?token={token}", content=b"WHOLE-SEGMENT").status_code == 201
    directory = Path(get_settings().transcode_dir) / grants["session_id"]
    assert (directory / "seg00003.m4s").read_bytes() == b"WHOLE-SEGMENT"
    assert half.failed and 3 not in session.partials
    assert not (directory / ".seg00003.m4s.partial").exists()


def test_only_streaming_clients_get_partial_segments():
    """AVFoundation 或显式声明渐进解码的网页才能取半成品；普通 XHR 仍等整段。"""
    from movieclaw_api.schemas.playback import ClientCapabilityIn

    ios = ClientCapabilityIn(native_hls=True, mse="none")
    web = ClientCapabilityIn(native_hls=False, mse="full")
    safari_mse = ClientCapabilityIn(native_hls=True, mse="managed")
    assert routes_playback._capability_consumes_partial_segments(ios)
    assert not routes_playback._capability_consumes_partial_segments(web)
    assert not routes_playback._capability_consumes_partial_segments(safari_mse)

    def request(user_agent: str, query: bytes = b"") -> Request:
        return Request({
            "type": "http", "headers": [(b"user-agent", user_agent.encode())],
            "query_string": query,
        })

    avplayer = "AppleCoreMedia/1.0.0.23A341 (iPhone; U; CPU OS 26_0 like Mac OS X; zh_cn)"
    chrome = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/140.0"
    assert routes_playback._consumes_partial_segments(request(avplayer))
    assert not routes_playback._consumes_partial_segments(request(chrome))
    assert routes_playback._consumes_partial_segments(request(chrome, b"partial=1"))
    assert not routes_playback._consumes_partial_segments(request(chrome, b"partial=0"))


def test_diagnostic_encoder_marks_vaapi_low_power():
    """诊断面板要看得出 VAAPI 用的是不是低功耗编码：同一块核显两种模式表现可能
    天差地别（issue #763），排查时第一眼就要知道。"""
    from movieclaw_api.services.playback.ffmpeg_args import (
        VAAPI_LOW_POWER,
        register_encoder_options,
    )
    from movieclaw_playback.decide import VideoPlan

    session = SimpleNamespace(
        plan=SimpleNamespace(video=VideoPlan(action="transcode", codec="h264")),
        hw_backend="vaapi",
        remote=False,
    )
    assert routes_playback._diagnostic_encoder(session) == "h264_vaapi"
    register_encoder_options("vaapi", VAAPI_LOW_POWER)
    try:
        assert routes_playback._diagnostic_encoder(session) == "h264_vaapi（低功耗）"
        # 远程会话不看本机自检：那是 NAS 这块核显的结论，不是接单的那台机器
        remote = SimpleNamespace(**{**vars(session), "remote": True})
        assert routes_playback._diagnostic_encoder(remote) == "h264_vaapi"
    finally:
        register_encoder_options("vaapi", ())


@pytest.fixture
def controlled_hardware_probe(monkeypatch):
    # 在 client 启动前关闭真实机器的探测预热，避免后台线程覆盖模拟的 VAAPI 快照。
    async def no_warmup():
        pass

    monkeypatch.setattr("movieclaw_api.plugins.playback._warm_hardware_probe", no_warmup)


@pytest.mark.parametrize("hdr", ["HDR10", "Dolby Vision"])
def test_vaapi_without_hdr_vpp_rejects_before_creating_a_broken_session(
    controlled_hardware_probe, client, tmp_path, monkeypatch, hdr
):
    """SDR 编码通过、HDR VPP 被驱动拒绝：请求会话即降档，不让 TV 等 init 404。"""
    import subprocess

    from movieclaw_api.services.playback import hwprobe

    hwprobe.reset_probe_cache()
    monkeypatch.setattr(hwprobe.shutil, "which", lambda _n: "/usr/bin/ffmpeg")
    monkeypatch.setattr(hwprobe, "_list_encoders", lambda: frozenset({"h264_vaapi"}))
    monkeypatch.setattr(hwprobe, "_device_problem", lambda _name: None)

    def fake_probe(encoder, filters, **kwargs):
        hdr_chain = "tonemap_vaapi" in " ".join(filters)
        return subprocess.CompletedProcess(
            [], 234 if hdr_chain else 0, b"", b"VAAPI driver doesn't support HDR"
        )

    monkeypatch.setattr(hwprobe, "_run_probe", fake_probe)
    # 只替身硬件进程；真实探测登记、执行后端选择、统一降档和 HTTP 路由照常跑。
    monkeypatch.setattr(routes_playback, "available_backends", hwprobe.available_backends)
    monkeypatch.setattr(
        routes_playback, "available_local_backends", hwprobe.available_local_backends
    )
    monkeypatch.setattr(routes_playback, "remote_backends_available", lambda **_k: ())
    try:
        file_id = seed(client, tmp_path, codec="hevc", hdr=hdr, resolution="2160p")
        data = start_session(client, file_id)
        if hdr == "Dolby Vision":
            # 实验：P5/未知 DV 不允许落到读不了 RPU 的 VAAPI，降档软件转码（先弹同意）
            assert data["decision"]["outcome"] == "consent", data
        else:
            assert data["decision"]["outcome"] == "rejected", data
            assert "色调映射" in data["decision"]["reason"]
        assert data["session_id"] is None
        assert hwprobe.available_local_backends() == ("vaapi",)
        # 同一块卡仍可接 SDR，不把 HDR VPP 失败扩大成禁用所有 VAAPI 转码。
        sdr_id = seed(client, tmp_path, codec="hevc", resolution="2160p")
        sdr = start_session(client, sdr_id)
        assert sdr["decision"]["outcome"] == "plan" and sdr["hw_backend"] == "vaapi"
        assert sdr["session_id"]
    finally:
        hwprobe.reset_probe_cache()


def test_vaapi_without_hdr_vpp_selects_a_compatible_remote_backend(remote_workers_run_any_plan):
    register_native_tonemap("vaapi", None)
    hdr = _hw_plan(
        video=VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True)
    )
    assert routes_playback.playback_plan.select_execution_backend(
        hdr, available=("vaapi", "videotoolbox"), local_backends=("vaapi",),
        remote_video_available=True,
    ) == ("videotoolbox", True)


@pytest.mark.parametrize("hdr", ["HDR10", "Dolby Vision"])
def test_hdr_session_waits_for_initial_vaapi_tonemap_probe(
    controlled_hardware_probe, client, tmp_path, monkeypatch, hdr
):
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as FutureTimeout

    from movieclaw_api.services.playback import hwprobe
    from movieclaw_api.services.playback import plan as plan_mod

    hdr_started = threading.Event()
    release_hdr = threading.Event()
    request_probing = threading.Event()
    probe_calls = []
    hwprobe.reset_probe_cache()
    monkeypatch.setattr(hwprobe.shutil, "which", lambda _n: "/usr/bin/ffmpeg")
    monkeypatch.setattr(hwprobe, "_list_encoders", lambda: frozenset({"h264_vaapi"}))
    monkeypatch.setattr(hwprobe, "_device_problem", lambda _name: None)

    def fake_probe(encoder, filters, **kwargs):
        if "tonemap_vaapi" in " ".join(filters):
            probe_calls.append(True)
            hdr_started.set()
            assert release_hdr.wait(30)
        return subprocess.CompletedProcess([], 0, b"", b"")

    def hardware_available():
        request_probing.set()
        return hwprobe.hardware_available()

    monkeypatch.setattr(hwprobe, "_run_probe", fake_probe)
    monkeypatch.setattr(plan_mod, "hardware_available", hardware_available)
    monkeypatch.setattr(routes_playback, "available_backends", hwprobe.available_backends)
    monkeypatch.setattr(
        routes_playback, "available_local_backends", hwprobe.available_local_backends
    )
    monkeypatch.setattr(routes_playback, "remote_backends_available", lambda **_k: ())
    file_id = seed(client, tmp_path, codec="hevc", hdr=hdr, resolution="2160p")
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            warmup = pool.submit(hwprobe.probe_backends)
            try:
                assert hdr_started.wait(10)
                playback = pool.submit(start_session, client, file_id)
                assert request_probing.wait(10)
                with pytest.raises(FutureTimeout):
                    playback.result(timeout=0.2)
            finally:
                release_hdr.set()
            warmup.result(timeout=10)
            data = playback.result(timeout=30)
        if hdr == "Dolby Vision":
            # 实验：即使 VAAPI VPP 探通，它也不认 RPU，DV 降档到软件转码同意
            assert data["decision"]["outcome"] == "consent", data
            assert data["session_id"] is None
        else:
            assert data["decision"]["outcome"] == "plan", data
            assert data["decision"]["tier"] == int(PlaybackTier.HARDWARE_TRANSCODE)
            assert data["hw_backend"] == "vaapi" and data["session_id"]
        assert probe_calls == [True]
    finally:
        hwprobe.reset_probe_cache()
