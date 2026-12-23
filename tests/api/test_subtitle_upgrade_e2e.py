"""端到端真实媒体闭环验证（issue #1366）：
容器头空壳字幕识别 → 智能/规则洗版 → 证伪拉黑 → 整季包按需单集替换 → 单文件手动换源。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

import movieclaw_api.services.library.ingest as ingest_mod
from movieclaw_api.core.config import get_settings
from movieclaw_api.services import acquisition_ingest
from movieclaw_api.services.auth import reset_auth_state
from movieclaw_api.services.download_sources import record_source
from movieclaw_api.services.library.scan import scan_library
from movieclaw_api.services.subscription.matching import evaluate_and_dispatch
from movieclaw_api.services.subtitle_gen import tasks as subtitle_tasks
from movieclaw_api.settings.store import reset_setting_store
from movieclaw_db.crypto import reset_secret_box
from movieclaw_db.engine import get_database
from movieclaw_db.models import (
    ActivityType,
    ClientType,
    DownloadAttemptStatus,
    ImportWatch,
    Library,
    LibraryFile,
    MediaEpisode,
    MediaItem,
    MediaSeason,
    SiteCredential,
    SiteTorrent,
    Subscription,
    SubscriptionActivity,
    SubscriptionDownloadAttempt,
    TorrentSource,
    WantedItem,
    WantedStatus,
    utcnow,
)
from movieclaw_db.models.site_credential import AuthType, ConfigStatus
from movieclaw_db.repositories.downloader_repo import DownloaderRepository
from movieclaw_downloader import TorrentBrief
from movieclaw_downloader.models import SubmitResult, TorrentFile, TorrentStatus
from movieclaw_downloader.torrent import compute_info_hash
from movieclaw_media.tmdb import TmdbClient

_TMDB_KEY = "0123456789abcdef0123456789abcdef"


def _bencode(value):  # noqa: ANN001
    if isinstance(value, int):
        return b"i" + str(value).encode() + b"e"
    if isinstance(value, str):
        value = value.encode()
    if isinstance(value, bytes):
        return str(len(value)).encode() + b":" + value
    if isinstance(value, list):
        return b"l" + b"".join(_bencode(v) for v in value) + b"e"
    return b"d" + b"".join(_bencode(k) + _bencode(v) for k, v in sorted(value.items())) + b"e"


def _make_torrent_bytes(name: str, files: list[str]) -> bytes:
    if len(files) == 1 and "/" not in files[0]:
        info = {
            b"name": files[0],
            b"length": 4096,
            b"piece length": 16384,
            b"pieces": hashlib.sha1(name.encode()).digest(),
            b"private": 1,
        }
    else:
        info = {
            b"name": name,
            b"files": [{b"length": 4096, b"path": f.split("/")} for f in files],
            b"piece length": 16384,
            b"pieces": hashlib.sha1(name.encode()).digest(),
            b"private": 1,
        }
    return _bencode({b"info": info})


class _FakeQbit:
    tasks: dict[str, TorrentStatus] = {}
    files: dict[str, list[str]] = {}
    deleted: list[tuple[str, bool]] = []

    def __init__(self, _config):  # noqa: ANN001
        pass

    async def submit(self, request):  # noqa: ANN001
        info_hash = compute_info_hash(request.torrent_bytes)
        if info_hash in self.tasks:
            return SubmitResult(info_hash=info_hash, already_exists=True)
        paths = self.files[info_hash]
        name = paths[0].split("/")[0] if "/" in paths[0] else paths[0]
        self.tasks[info_hash] = TorrentStatus(
            info_hash=info_hash,
            name=name,
            progress=0,
            completed=False,
            save_path=request.save_path or "/downloads",
            state="paused" if request.paused else "downloading",
            tags=list(request.tags),
            files=[TorrentFile(index=i, path=p, size_bytes=4096) for i, p in enumerate(paths)],
        )
        return SubmitResult(info_hash=info_hash, name=name)

    async def get_torrent(self, info_hash: str, include_files: bool = False):  # noqa: ARG002
        task = self.tasks.get(info_hash)
        return task.model_copy(deep=True) if task else None

    async def set_file_selection(self, info_hash: str, indices: list[int]) -> None:
        for f in self.tasks[info_hash].files:
            f.selected = f.index in indices

    async def resume(self, info_hash: str) -> None:
        self.tasks[info_hash].state = "downloading"

    async def delete_torrent(self, info_hash: str, *, delete_files: bool = False) -> None:
        self.deleted.append((info_hash, delete_files))
        self.tasks.pop(info_hash, None)

    async def close(self) -> None:
        pass


def _mux_mkv(
    target: Path,
    *,
    base_video: Path,
    hollow_zh: bool,
    tag: str = "",
) -> Path:
    """用真实 ffmpeg 封装 2160p MKV（含英音轨 + 空壳或完整中字轨），原子落位并挂做种硬链。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = base_video.parent / ".mux-staging"
    staging_dir.mkdir(parents=True, exist_ok=True)
    srt_path = staging_dir / f"sub-{target.stem}-{tag or 's'}.srt"
    staging_mkv = staging_dir / f"out-{target.stem}-{tag or 's'}.mkv"
    if hollow_zh:
        srt_path.write_text("1\n00:00:00,000 --> 00:00:00,333\n.\n", encoding="utf-8")
        frames_meta, bytes_meta = "1", "3"
    else:
        cues = [
            (
                f"{i}\n"
                f"00:{i // 60:02d}:{i % 60:02d},000 --> 00:{i // 60:02d}:{i % 60:02d},800\n"
                f"正式中文字幕台词 {tag} #{i}\n"
            )
            for i in range(1, 25)
        ]
        srt_path.write_text("\n".join(cues), encoding="utf-8")
        frames_meta, bytes_meta = "24", "960"

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(base_video),
            "-i",
            str(srt_path),
            "-map",
            "0:v",
            "-map",
            "0:a",
            "-map",
            "1:s",
            "-c",
            "copy",
            "-c:s",
            "srt",
            "-disposition:s:0",
            "default",
            "-metadata",
            f"comment={tag or target.name}",
            "-metadata:s:s:0",
            "language=chi",
            "-metadata:s:s:0",
            "title=Chinese (Simplified)",
            "-metadata:s:s:0",
            f"NUMBER_OF_FRAMES={frames_meta}",
            "-metadata:s:s:0",
            f"NUMBER_OF_BYTES={bytes_meta}",
            str(staging_mkv),
        ],
        check=True,
    )
    srt_path.unlink(missing_ok=True)
    settled = time.time() - 600
    os.utime(staging_mkv, (settled, settled))
    seed_dir = base_video.parent / ".seed-links"
    seed_dir.mkdir(exist_ok=True)
    link_path = seed_dir / f"{len(list(seed_dir.iterdir()))}-{target.name}"
    os.link(staging_mkv, link_path)
    os.replace(staging_mkv, target)
    return target


def _build_base_4k_video(tmp_path: Path) -> Path:
    """编码一次 610 秒极轻量 3200x1800（2160p 档）视频+英语音轨母片，后续各集 -c copy 秒级派生。"""
    base = tmp_path / "base_4k_610s.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=3200x1800:r=1:d=610",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono",
            "-shortest",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "51",
            "-c:a",
            "aac",
            "-b:a",
            "24k",
            "-metadata:s:a:0",
            "language=eng",
            str(base),
        ],
        check=True,
    )
    return base


def _fake_tmdb() -> TmdbClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/3/tv/600":
            return httpx.Response(
                200,
                json={
                    "id": 600,
                    "name": "绝命律师",
                    "original_name": "Better Call Saul",
                    "original_language": "en",
                    "origin_country": ["US"],
                    "first_air_date": "2022-04-18",
                    "status": "Ended",
                    "external_ids": {"imdb_id": "tt3032476"},
                    "alternative_titles": {"results": []},
                    "translations": {"translations": []},
                    "seasons": [{"season_number": 6, "episode_count": 2}],
                },
            )
        if request.url.path == "/3/tv/600/season/6":
            return httpx.Response(
                200,
                json={
                    "name": "第 6 季",
                    "air_date": "2022-04-18",
                    "episodes": [
                        {"episode_number": 1, "name": "Wine and Roses", "air_date": "2022-04-18"},
                        {"episode_number": 2, "name": "Carrot and Stick", "air_date": "2022-04-18"},
                    ],
                },
            )
        if request.url.path == "/3/tv/700":
            return httpx.Response(
                200,
                json={
                    "id": 700,
                    "name": "未订阅剧集",
                    "original_name": "UnsubShow",
                    "original_language": "en",
                    "origin_country": ["US"],
                    "first_air_date": "2024-01-01",
                    "status": "Ended",
                    "external_ids": {},
                    "alternative_titles": {"results": []},
                    "translations": {"translations": []},
                    "seasons": [{"season_number": 1, "episode_count": 4}],
                },
            )
        if request.url.path == "/3/tv/700/season/1":
            return httpx.Response(
                200,
                json={
                    "name": "第 1 季",
                    "air_date": "2024-01-01",
                    "episodes": [
                        {"episode_number": idx, "name": f"Ep {idx}", "air_date": "2024-01-01"}
                        for idx in range(1, 5)
                    ],
                },
            )
        return httpx.Response(404, json={})

    return TmdbClient(_TMDB_KEY, transport=httpx.MockTransport(handler))


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="requires real ffmpeg and ffprobe",
)
def test_subtitle_upgrade_and_single_file_replace_end_to_end(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'e2e.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("SUBSCRIPTION_DISPATCH_DRY_RUN", "false")
    get_settings.cache_clear()
    reset_setting_store()
    reset_secret_box()
    reset_auth_state()

    _FakeQbit.tasks, _FakeQbit.files, _FakeQbit.deleted = {}, {}, []
    blobs: dict[str, bytes] = {}
    briefs_state: list[TorrentBrief] = []

    async def get_site(_site: str):
        async def download_torrent(url: str) -> bytes:
            return blobs[url]

        return SimpleNamespace(download_torrent=download_torrent)

    async def fake_briefs() -> list[TorrentBrief]:
        return list(briefs_state)

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access",
        lambda: SimpleNamespace(get=get_site),
    )
    monkeypatch.setattr("movieclaw_api.services.torrent_submit.create_downloader", _FakeQbit)
    monkeypatch.setattr(
        "movieclaw_api.services.subscription.smart_submission.create_downloader",
        _FakeQbit,
        raising=False,
    )
    monkeypatch.setattr("movieclaw_downloader.factory.create_downloader", _FakeQbit)
    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", fake_briefs)
    monkeypatch.setattr(ingest_mod, "_stability", {})
    monkeypatch.setattr(ingest_mod, "_deferred", {})
    monkeypatch.setattr(ingest_mod, "_failed_retry", {})
    monkeypatch.setattr(ingest_mod, "_last_swept", {})
    monkeypatch.setattr(ingest_mod, "QUIET_SECONDS", 0)

    import movieclaw_api.services.library.scan as scan_mod
    import movieclaw_api.services.media_discover as discover_mod
    from movieclaw_api.api.routes import libraries as lib_routes
    from movieclaw_api.api.routes import subscriptions as sub_routes
    from movieclaw_api.app import create_app

    monkeypatch.setattr(sub_routes, "get_tmdb_client", _fake_tmdb)
    monkeypatch.setattr(lib_routes, "get_tmdb_client", _fake_tmdb)
    monkeypatch.setattr(scan_mod, "get_tmdb_client", _fake_tmdb)
    monkeypatch.setattr(discover_mod, "get_tmdb_client", _fake_tmdb)

    base_video = _build_base_4k_video(tmp_path)
    tv_root = tmp_path / "library_tv"
    watch_dir = tmp_path / "downloads"
    tv_root.mkdir()
    watch_dir.mkdir()

    def register_torrent(torrent_id: str, name: str, files: list[str]) -> tuple[str, str]:
        blob = _make_torrent_bytes(name, files)
        ih = compute_info_hash(blob)
        _FakeQbit.files[ih] = [f"{name}/{f}" if len(files) > 1 else f for f in files]
        url = f"https://mteam.invalid/download/{torrent_id}.torrent"
        blobs[url] = blob
        return url, ih

    app = create_app()
    with TestClient(app, headers={"Accept-Language": "zh-Hans"}) as client:
        boot = client.post(
            "/api/v1/auth/bootstrap", json={"username": "admin", "password": "s3cret-password"}
        )
        assert boot.status_code == 200, boot.text

        # 创建真实媒体库（关闭后台实时监听，统一由显式 scan_library 驱动，杜绝异步竞态）
        lib_res = client.post(
            "/api/v1/libraries",
            json={
                "name": "剧集库",
                "kind": "tv",
                "root_paths": [str(tv_root)],
                "realtime_watch": False,
            },
        )
        assert lib_res.status_code == 200, lib_res.text
        library_id = lib_res.json()["data"]["id"]

        # 放入两集真实 MKV：S06E01 是空壳中字（1 帧 / 3 字节 / default=1），S06E02 是完整 24 句中字
        show_dir = tv_root / "绝命律师 (2022) [tmdbid=600]" / "Season 06"
        e01_initial = _mux_mkv(
            show_dir / "Better.Call.Saul.S06E01.2160p.WEB-DL.H265-HHWEB.mkv",
            base_video=base_video,
            hollow_zh=True,
            tag="t0-hollow",
        )
        e02_initial = _mux_mkv(
            show_dir / "Better.Call.Saul.S06E02.2160p.WEB-DL.H265-ADWeb.mkv",
            base_video=base_video,
            hollow_zh=False,
            tag="e02-full",
        )

        # 准备下载器与启用站点凭证
        async def _setup_db_and_scan() -> tuple[int, int, int]:
            db = get_database()
            async with db.session() as session:
                dl = await DownloaderRepository(session).create(
                    name="qBittorrent",
                    client_type=ClientType.QBITTORRENT,
                    url="http://qbit.invalid",
                    username="admin",
                    password="secret",
                    save_path=str(watch_dir),
                )
                dl.status = ConfigStatus.ACTIVE
                session.add(
                    SiteCredential(
                        site_id="mteam",
                        auth_type=AuthType.COOKIE,
                        cookie="c=1",
                        status=ConfigStatus.ACTIVE,
                        enabled=True,
                    )
                )
                session.add(
                    ImportWatch(
                        source_path=str(watch_dir),
                        strategy="hardlink",
                        library_id=library_id,
                    )
                )
                await session.commit()
                dl_id = dl.id

            await scan_library(library_id)

            async with db.session() as session:
                item = (
                    await session.execute(select(MediaItem).where(MediaItem.tmdb_id == 600))
                ).scalar_one()
                files = list(
                    (
                        await session.execute(
                            select(LibraryFile)
                            .where(LibraryFile.media_item_id == item.id)
                            .order_by(LibraryFile.episode_number)
                        )
                    ).scalars()
                )
                assert len(files) == 2
                # 记录 S06E01 最初来自 mteam/100（验证同档修补防环：绝不重抓同一颗种子）
                await record_source(
                    session,
                    files[0].id,
                    info_hash="0" * 40,
                    downloader_id=dl_id,
                    site_id="mteam",
                    torrent_id="100",
                )
                await session.commit()
                return item.id, files[0].id, files[1].id

        loop = client.portal
        assert loop is not None
        item_id, e01_file_id, _e02_file_id = loop.call(_setup_db_and_scan)

        # ---- Act 1: 详情 API 暴露空壳轨，默认字幕不被 default=1 欺骗，AI 预检回落音轨 ----
        detail_res = client.get(f"/api/v1/libraries/{library_id}/items/{item_id}")
        assert detail_res.status_code == 200, detail_res.text
        detail_files = sorted(
            detail_res.json()["data"]["files"], key=lambda f: f["episode_number"]
        )
        assert detail_files[0]["subtitle_streams"][0]["empty"] is True
        assert detail_files[0]["playback_defaults"]["subtitle_track"] is None
        assert detail_files[1]["subtitle_streams"][0]["empty"] is False
        # 下载面板据此提醒「没有可用字幕」（#1365），只提醒，档位照给
        profiles_res = client.post(
            "/api/v1/offline/profiles", json={"file_ids": [f["id"] for f in detail_files[:2]]}
        )
        assert profiles_res.status_code == 200, profiles_res.text
        profile_files = profiles_res.json()["data"]["files"]
        assert [f["subtitles_empty"] for f in profile_files] == [True, False]
        assert all(f["profiles"] for f in profile_files)
        assert detail_files[1]["playback_defaults"]["subtitle_track"] == "embedded:0"

        async def _check_ai_preview() -> None:
            async with get_database().session() as session:
                p = await subtitle_tasks.preview(session, e01_file_id, target_language="chs")
                # 空壳中文轨被排除为 empty（绝不误判为 target_exists），且追加了音轨 ASR 兜底候选
                assert any(c.exclusion_code == "empty" for c in p.candidates)
                assert not (p.blocker and p.blocker.code == "target_exists")
                assert any(c.candidate.kind == "audio" for c in p.candidates)

        loop.call(_check_ai_preview)

        # ---- Act 2: 智能模式首次洗版 + AI 应急字幕共存验证 ----
        put_prof = client.put(
            "/api/v1/subscriptions/smart-profiles/tv",
            json={
                "revision": 0,
                "preferences": {
                    "resolution": "2160p",
                    "source": "web-dl",
                    "wait_seconds": 7200,
                    "allow_upgrade": True,
                    "strict_resolution": False,
                },
            },
        )
        assert put_prof.status_code == 200, put_prof.text

        prev_res = client.post(
            "/api/v1/subscriptions/title-preview", json={"title_ref": "tmdb:tv:600"}
        )
        assert prev_res.status_code == 200, prev_res.text
        assert prev_res.json()["data"]["smart"]["configured"] is True
        assert prev_res.json()["data"]["smart"]["allow_upgrade"] is True

        sub_res = client.post(
            "/api/v1/subscriptions",
            json={
                "title_ref": "tmdb:tv:600",
                "selection_mode": "smart",
                "smart_profile_revision": 1,
                "smart_language_answer": "subtitles",
                "selected_seasons": [6],
                "follow_future": False,
                "library_id": library_id,
            },
        )
        assert sub_res.status_code == 200, sub_res.text
        sub_id = sub_res.json()["data"]["subscription"]["id"]

        # 放入一份 AI 生成字幕应急观看，重新扫描后触发一轮洗版：S06E01 依然保持可洗版！
        ai_sidecar = e01_initial.with_name(f"{e01_initial.stem}.ai-zh-Hans.srt")
        ai_sidecar.write_text(
            "1\n00:00:01,000 --> 00:00:03,000\nAI 应急字幕\n", encoding="utf-8"
        )
        settled_ai = time.time() - 600
        os.utime(ai_sidecar, (settled_ai, settled_ai))
        loop.call(scan_library, library_id)

        run_res = client.post(f"/api/v1/subscriptions/{sub_id}/upgrade-runs", json={})
        assert run_res.status_code == 200, run_res.text
        report = run_res.json()["data"]
        assert report["counts"]["upgradable"] == 1
        assert report["counts"]["at_cutoff"] == 1
        units_by_ep = {u["episode_number"]: u for u in report["units"]}
        assert units_by_ep[1]["state"] == "upgradable"
        assert "缺可用字幕" in units_by_ep[1]["current_label"]
        assert units_by_ep[2]["state"] == "at_cutoff"

        # ---- Act 3: 自动同档洗版 → 原种防环跳过 → 候选 A 空壳证伪拉黑 → 整季包 B 单集修补成功 ----
        url_orig, _ = register_torrent(
            "100",
            "Better Call Saul S06E01 2160p WEB-DL H265 中字-HHWEB",
            ["Better.Call.Saul.S06E01.2160p.WEB-DL.H265-HHWEB.mkv"],
        )
        url_bad, hash_bad = register_torrent(
            "201",
            "Better Call Saul S06E01 2160p WEB-DL H265 中字-FAKEWEB",
            ["Better.Call.Saul.S06E01.2160p.WEB-DL.H265-FAKEWEB.mkv"],
        )

        async def _dispatch_candidate_a() -> None:
            async with get_database().session() as session:
                t_orig = SiteTorrent(
                    site_id="mteam",
                    torrent_id="100",
                    source=TorrentSource.SEARCH,
                    title="Better Call Saul S06E01 2160p WEB-DL H265 中字-HHWEB",
                    subtitle="绝命律师 第六季第1集 中字",
                    category="tv",
                    size_bytes=4_000_000_000,
                    seeders=80,
                    download_url=url_orig,
                    publish_time=utcnow(),
                    attrs={
                        "media_type": "tv",
                        "titles_zh": ["绝命律师"],
                        "titles_en": ["Better Call Saul"],
                        "seasons": [6],
                        "episodes": [1],
                        "resolution": "2160p",
                        "media_source": "WEB-DL",
                        "release_group": "HHWEB",
                        "subtitle_languages": ["zh-Hans"],
                    },
                )
                t_bad = SiteTorrent(
                    site_id="mteam",
                    torrent_id="201",
                    source=TorrentSource.SEARCH,
                    title="Better Call Saul S06E01 2160p WEB-DL H265 中字-FAKEWEB",
                    subtitle="绝命律师 第六季第1集 中字",
                    category="tv",
                    size_bytes=4_100_000_000,
                    seeders=30,
                    download_url=url_bad,
                    publish_time=utcnow(),
                    attrs={
                        "media_type": "tv",
                        "titles_zh": ["绝命律师"],
                        "titles_en": ["Better Call Saul"],
                        "seasons": [6],
                        "episodes": [1],
                        "resolution": "2160p",
                        "media_source": "WEB-DL",
                        "release_group": "FAKEWEB",
                        "subtitle_languages": ["zh-Hans"],
                    },
                )
                session.add_all([t_orig, t_bad])
                await session.commit()

                summary = await evaluate_and_dispatch(
                    session, [t_orig, t_bad], source="主动搜索", subscription_ids={sub_id}
                )
                # mteam/100 是当前在库同源，被精准跳过；投递的是 mteam/201
                assert summary.dispatched_torrents == ["mteam/201"]

        loop.call(_dispatch_candidate_a)

        # 候选 A 下载完成：实测它同样是 1 帧空壳字幕！走真实 ingest 巡检核验
        bad_dl_file = _mux_mkv(
            watch_dir / "Better.Call.Saul.S06E01.2160p.WEB-DL.H265-FAKEWEB.mkv",
            base_video=base_video,
            hollow_zh=True,
            tag="cand-a-hollow",
        )
        briefs_state[:] = [
            TorrentBrief(
                name=bad_dl_file.name,
                content_name=bad_dl_file.name,
                completed=True,
                info_hash=hash_bad,
            )
        ]

        async def _run_watch_ingest() -> None:
            for _ in range(2):
                async with get_database().session() as session:
                    lib = await session.get(Library, library_id)
                    assert lib is not None
                await ingest_mod._sweep_dir(
                    ImportWatch(
                        source_path=str(watch_dir), strategy="hardlink", library_id=library_id
                    ),
                    lib,
                    execute_inline=True,
                )

        loop.call(_run_watch_ingest)

        async def _assert_candidate_a_refuted() -> None:
            async with get_database().session() as session:
                att = (
                    await session.execute(
                        select(SubscriptionDownloadAttempt).where(
                            SubscriptionDownloadAttempt.info_hash == hash_bad
                        )
                    )
                ).scalar_one()
                assert att.status == DownloadAttemptStatus.FAILED
                w_e01 = (
                    await session.execute(
                        select(WantedItem).where(
                            WantedItem.subscription_id == sub_id, WantedItem.episode_number == 1
                        )
                    )
                ).scalar_one()
                assert w_e01.upgrade_verify_failures == 1
                acts = list(
                    (
                        await session.execute(
                            select(SubscriptionActivity).where(
                                SubscriptionActivity.subscription_id == sub_id,
                                SubscriptionActivity.type == ActivityType.UPGRADE_VERIFY_FAILED,
                            )
                        )
                    ).scalars()
                )
                assert len(acts) == 1
                assert "缺可用字幕" in acts[0].message
            # 原文件毫发无损仍在原位！
            assert e01_initial.exists()

        loop.call(_assert_candidate_a_refuted)

        # 现在站点出现了正式带完整中字的整季包 B（含 S06E01 与 S06E02）：
        # 验证候选 A 被拉黑不再抓取，整季包 B 在下载器里**只勾选 S06E01**，入库后替换旧空壳文件！
        pack_name = "Better.Call.Saul.S06.2160p.WEB-DL.H265-ADWeb"
        url_pack, hash_pack = register_torrent(
            "202",
            pack_name,
            [
                "Better.Call.Saul.S06E01.2160p.WEB-DL.H265-ADWeb.mkv",
                "Better.Call.Saul.S06E02.2160p.WEB-DL.H265-ADWeb.mkv",
            ],
        )

        async def _dispatch_pack_b() -> None:
            async with get_database().session() as session:
                t_bad = (
                    await session.execute(
                        select(SiteTorrent).where(SiteTorrent.torrent_id == "201")
                    )
                ).scalar_one()
                t_pack = SiteTorrent(
                    site_id="mteam",
                    torrent_id="202",
                    source=TorrentSource.SEARCH,
                    title="Better Call Saul S06 Complete 2160p WEB-DL H265 简繁中字-ADWeb",
                    subtitle="绝命律师 第六季全集 官方中字",
                    category="tv",
                    size_bytes=8_500_000_000,
                    seeders=55,
                    download_url=url_pack,
                    publish_time=utcnow(),
                    attrs={
                        "media_type": "tv",
                        "titles_zh": ["绝命律师"],
                        "titles_en": ["Better Call Saul"],
                        "seasons": [6],
                        "complete": True,
                        "resolution": "2160p",
                        "media_source": "WEB-DL",
                        "release_group": "ADWeb",
                        "subtitle_languages": ["zh-Hans", "zh-Hant"],
                    },
                )
                session.add(t_pack)
                await session.commit()

                summary = await evaluate_and_dispatch(
                    session, [t_bad, t_pack], source="主动搜索", subscription_ids={sub_id}
                )
                assert summary.dispatched_torrents == ["mteam/202"]

        loop.call(_dispatch_pack_b)

        # 验证下载器文件级选择性下载：只选了索引 0（S06E01），跳过了索引 1（S06E02）！
        qbit_files = _FakeQbit.tasks[hash_pack].files
        assert [f.selected for f in qbit_files] == [True, False]

        pack_dir = watch_dir / pack_name
        _mux_mkv(
            pack_dir / "Better.Call.Saul.S06E01.2160p.WEB-DL.H265-ADWeb.mkv",
            base_video=base_video,
            hollow_zh=False,
            tag="pack-b-full-zh",
        )
        briefs_state[:] = [
            TorrentBrief(
                name=pack_name,
                content_name=pack_name,
                completed=True,
                info_hash=hash_pack,
            )
        ]
        loop.call(_run_watch_ingest)

        # 旧空壳 S06E01 已移入 .movieclaw-trash/，S06E02 原样保留，再次体检两集全部达标！
        assert not e01_initial.exists()
        assert e02_initial.exists()
        trash_res = client.get(
            "/api/v1/libraries/trashed-files", params={"reason": "upgrade_replaced"}
        )
        assert trash_res.status_code == 200, trash_res.text
        assert trash_res.json()["data"]["total_files"] >= 1

        after_run = client.post(f"/api/v1/subscriptions/{sub_id}/upgrade-runs", json={})
        assert after_run.status_code == 200, after_run.text
        assert after_run.json()["data"]["counts"]["upgradable"] == 0
        assert after_run.json()["data"]["counts"]["at_cutoff"] == 2

        # ---- Act 4: 未订阅条目的单文件手动「换源」（选整季包只下这一集，绝不额外排队缺集）----
        unsub_dir = tv_root / "未订阅剧集 (2024) [tmdbid=700]" / "Season 01"
        unsub_e01 = _mux_mkv(
            unsub_dir / "UnsubShow.S01E01.2160p.WEB-DL.H265-BADSYNC.mkv",
            base_video=base_video,
            hollow_zh=True,
            tag="unsub-e01",
        )
        loop.call(scan_library, library_id)

        async def _prepare_unsub_seasons() -> int:
            async with get_database().session() as session:
                u_item = (
                    await session.execute(select(MediaItem).where(MediaItem.tmdb_id == 700))
                ).scalar_one()
                # 补齐 TMDB 4 集元数据，证明单文件换源绝不会把未拥有的 E02..E04 排进待下载队列
                existing_s1 = (
                    await session.execute(
                        select(MediaSeason).where(
                            MediaSeason.media_item_id == u_item.id,
                            MediaSeason.season_number == 1,
                        )
                    )
                ).scalar_one_or_none()
                if existing_s1 is None:
                    session.add(
                        MediaSeason(media_item_id=u_item.id, season_number=1, episode_count=4)
                    )
                existing_eps = set(
                    (
                        await session.execute(
                            select(MediaEpisode.episode_number).where(
                                MediaEpisode.media_item_id == u_item.id,
                                MediaEpisode.season_number == 1,
                            )
                        )
                    ).scalars()
                )
                for ep_no in range(1, 5):
                    if ep_no not in existing_eps:
                        session.add(
                            MediaEpisode(
                                media_item_id=u_item.id,
                                season_number=1,
                                episode_number=ep_no,
                                title=f"Ep {ep_no}",
                            )
                        )
                u_file = (
                    await session.execute(
                        select(LibraryFile).where(LibraryFile.media_item_id == u_item.id)
                    )
                ).scalar_one()
                await session.commit()
                return u_file.id

        unsub_file_id = loop.call(_prepare_unsub_seasons)

        # 先尝试手选一颗同样空壳字幕的单文件种子：验证核验拦截空壳证伪、旧文件毫发无损！
        url_unsub_bad, hash_unsub_bad = register_torrent(
            "300",
            "UnsubShow.S01E01.2160p.WEB-DL.H265-STILLBAD",
            ["UnsubShow.S01E01.2160p.WEB-DL.H265-STILLBAD.mkv"],
        )
        grab_bad_res = client.post(
            "/api/v1/subscriptions/0/selected-torrent-downloads",
            json={
                "site_id": "mteam",
                "torrent_id": "300",
                "title": "UnsubShow S01E01 2160p WEB-DL H265 中字-STILLBAD",
                "subtitle": "未订阅剧集 第1集",
                "category": "tv",
                "download_url": url_unsub_bad,
                "size_bytes": 3_000_000_000,
                "seeders": 15,
                "replace_file_id": unsub_file_id,
                "attrs": {
                    "media_type": "tv",
                    "titles_zh": ["未订阅剧集"],
                    "titles_en": ["UnsubShow"],
                    "seasons": [1],
                    "episodes": [1],
                    "resolution": "2160p",
                    "media_source": "WEB-DL",
                    "release_group": "STILLBAD",
                    "subtitle_languages": ["zh-Hans"],
                },
            },
        )
        assert grab_bad_res.status_code == 200, grab_bad_res.text
        unsub_bad_file = _mux_mkv(
            watch_dir / "UnsubShow.S01E01.2160p.WEB-DL.H265-STILLBAD.mkv",
            base_video=base_video,
            hollow_zh=True,
            tag="unsub-bad",
        )
        briefs_state[:] = [
            TorrentBrief(
                name=unsub_bad_file.name,
                content_name=unsub_bad_file.name,
                completed=True,
                info_hash=hash_unsub_bad,
            )
        ]
        loop.call(_run_watch_ingest)
        assert unsub_e01.exists()

        unsub_pack_name = "UnsubShow.S01.2160p.WEB-DL.H265-GOODSUB"
        url_unsub_pack, hash_unsub_pack = register_torrent(
            "301",
            unsub_pack_name,
            [
                "UnsubShow.S01E01.2160p.WEB-DL.H265-GOODSUB.mkv",
                "UnsubShow.S01E02.2160p.WEB-DL.H265-GOODSUB.mkv",
                "UnsubShow.S01E03.2160p.WEB-DL.H265-GOODSUB.mkv",
                "UnsubShow.S01E04.2160p.WEB-DL.H265-GOODSUB.mkv",
            ],
        )

        grab_res = client.post(
            "/api/v1/subscriptions/0/selected-torrent-downloads",
            json={
                "site_id": "mteam",
                "torrent_id": "301",
                "title": "UnsubShow S01 Complete 2160p WEB-DL H265 简繁中字-GOODSUB",
                "subtitle": "未订阅剧集 第一季全集",
                "category": "tv",
                "download_url": url_unsub_pack,
                "size_bytes": 12_000_000_000,
                "seeders": 42,
                "replace_file_id": unsub_file_id,
                "attrs": {
                    "media_type": "tv",
                    "titles_zh": ["未订阅剧集"],
                    "titles_en": ["UnsubShow"],
                    "seasons": [1],
                    "complete": True,
                    "resolution": "2160p",
                    "media_source": "WEB-DL",
                    "release_group": "GOODSUB",
                    "subtitle_languages": ["zh-Hans"],
                },
            },
        )
        assert grab_res.status_code == 200, grab_res.text
        assert [
            (u["season_number"], u["episode_number"]) for u in grab_res.json()["data"]["units"]
        ] == [(1, 1)]

        # 下载器里 4 集整季包只勾选了第 1 集！
        assert [f.selected for f in _FakeQbit.tasks[hash_unsub_pack].files] == [
            True,
            False,
            False,
            False,
        ]

        # 数据库里绝没有为 E02..E04 生成任何 WANTED 缺口工单！
        async def _assert_no_unrequested_gaps() -> None:
            async with get_database().session() as session:
                u_sub = (
                    await session.execute(
                        select(Subscription)
                        .join(MediaItem, Subscription.media_item_id == MediaItem.id)
                        .where(MediaItem.tmdb_id == 700)
                    )
                ).scalar_one()
                wanted_rows = list(
                    (
                        await session.execute(
                            select(WantedItem).where(WantedItem.subscription_id == u_sub.id)
                        )
                    ).scalars()
                )
                assert len(wanted_rows) == 1
                assert (wanted_rows[0].season_number, wanted_rows[0].episode_number) == (1, 1)
                assert wanted_rows[0].status == WantedStatus.IMPORTED

        loop.call(_assert_no_unrequested_gaps)

        # 新文件下载完成入库：实测完整中文字幕通过核验，旧文件自动移入回收站！
        unsub_pack_dir = watch_dir / unsub_pack_name
        _mux_mkv(
            unsub_pack_dir / "UnsubShow.S01E01.2160p.WEB-DL.H265-GOODSUB.mkv",
            base_video=base_video,
            hollow_zh=False,
            tag="unsub-good",
        )
        briefs_state[:] = [
            TorrentBrief(
                name=unsub_pack_name,
                content_name=unsub_pack_name,
                completed=True,
                info_hash=hash_unsub_pack,
            )
        ]
        loop.call(_run_watch_ingest)

        assert not unsub_e01.exists()

        async def _assert_unsub_replaced() -> None:
            async with get_database().session() as session:
                u_item = (
                    await session.execute(select(MediaItem).where(MediaItem.tmdb_id == 700))
                ).scalar_one()
                active_files = list(
                    (
                        await session.execute(
                            select(LibraryFile).where(
                                LibraryFile.media_item_id == u_item.id,
                                LibraryFile.in_place(),
                            )
                        )
                    ).scalars()
                )
                assert len(active_files) == 1
                assert active_files[0].id != unsub_file_id
                assert active_files[0].subtitle_streams[0].get("empty") is not True

        loop.call(_assert_unsub_replaced)

    reset_setting_store()
    reset_secret_box()
    reset_auth_state()
    get_settings.cache_clear()
