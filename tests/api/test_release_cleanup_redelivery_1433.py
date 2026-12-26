"""回归与端到端测试：Issue #1433。

覆盖两条根因及组合链路：
1. 根因一：网盘库腾空本地后自动删种（after_local_released / sweep_released_download_tasks）
   在落点目录（含子路径）存在 pending/failed 的 ingest_entry，或仍有未入库视频文件时，
   保留任务并走 _notify_release_cleanup_failed 告警；条目清零后巡检补删并自动消退告警。
   同时验证正常硬链/电影附带花絮路径不误伤、不受信任文件（符号链接/隐藏文件/sample/越界路径/未选分片）
   不影响判断。
2. 根因二：同一 infohash 删种后再次投递时刷新 attempt.units（与本次选集一致）；
   死种换源在写入下载器前即跳过已尝试过的 infohash；已取消/已入库/失败/被替代的旧 attempt
   不再充当 delivery_unit_hint，避免触发永久 deliveryUnitConflict。
3. 端到端完整链路：季包选择性下载 E13 → 硬链入库 → 腾空删种 → 同 hash 重投下载 E16 →
   巡检保护未入库 E16 → E16 正常入库无冲突 → E16 腾空后巡检补删并消退告警。
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlmodel import select

from movieclaw_api.core.config import get_settings
from movieclaw_api.services import acquisition_ingest, jobs, remove_source
from movieclaw_api.services.drives import release as drive_release
from movieclaw_api.services.library import ingest as ingest_mod
from movieclaw_api.services.library.units import resolve_units
from movieclaw_api.services.subscription import replacement as replacement_mod
from movieclaw_api.services.subscription.dispatch import dispatch
from movieclaw_api.settings import (
    init_setting_store,
    reset_setting_store,
)
from movieclaw_db.crypto import reset_secret_box
from movieclaw_db.engine import dispose_db, get_database, init_db
from movieclaw_db.migrations import run_migrations
from movieclaw_db.models import (
    ClientType,
    ConfigStatus,
    DownloadAttemptStatus,
    DownloaderClient,
    DownloadFileSource,
    FileSource,
    FileState,
    ImportWatch,
    IngestEntry,
    IngestStatus,
    Job,
    JobStatus,
    Library,
    LibraryFile,
    MediaItem,
    MediaSeason,
    NoticeStatus,
    RuleSet,
    SiteTorrent,
    Subscription,
    SubscriptionDownloadAttempt,
    SystemNotice,
    TorrentSource,
    WantedItem,
    WantedStatus,
    utcnow,
)
from movieclaw_db.repositories.library_repo import LibraryRepository
from movieclaw_downloader import SubmitResult, TorrentBrief, TorrentFile, TorrentStatus
from movieclaw_enrich.models import TorrentAttrs
from movieclaw_matcher import IdentityMatch, RuleVerdict, TorrentCandidate
from movieclaw_media.models import MediaKind
from movieclaw_sdk.events import LocalReleased

_FAKE_SPEC = SimpleNamespace(
    resolution="1080p",
    video_codec="hevc",
    hdr=None,
    dv_profile=None,
    dv_bl_compatible=None,
    bit_depth=10,
    duration_seconds=3600,
    bit_rate=None,
    frame_rate=23.976,
    color_space="BT.709",
    audio_streams=[],
    subtitle_streams=[],
    chapters=[],
)


async def _make_library(db, *, kind: MediaKind, root: Path) -> int:
    root.mkdir(parents=True, exist_ok=True)
    async with db.session() as session:
        row = await LibraryRepository(session).create(
            name=f"测试{kind.value}库", kind=kind.value, root_paths=[str(root)]
        )
        assert row.id is not None
        return row.id


async def _make_rule(db, *, library_id: int, source: Path, strategy: str = "hardlink") -> None:
    async with db.session() as session:
        session.add(ImportWatch(source_path=str(source), strategy=strategy, library_id=library_id))
        await session.commit()


async def _get_library(db, library_id: int) -> Library:
    async with db.session() as session:
        row = await session.get(Library, library_id)
        assert row is not None
        return row


async def _wait_job_status(job_id: str, expected: JobStatus, *, timeout: float = 20.0) -> Job:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        async with get_database().session() as session:
            job = await session.get(Job, job_id)
            if job is not None and job.status == expected:
                return job
            if (
                job is not None
                and job.status in (JobStatus.FAILED, JobStatus.BLOCKED, JobStatus.CANCELLED)
                and job.status != expected
            ):
                raise AssertionError(
                    f"Job {job_id} ended with {job.status} != {expected}: {job.error}"
                )
        await asyncio.sleep(0.05)
    raise AssertionError(f"Timed out waiting for job {job_id} to reach {expected}")


def _bencode_bytes(data: bytes) -> bytes:
    return f"{len(data)}:".encode() + data


def _bencode_torrent(name: str, files: list[tuple[str, int]]) -> tuple[bytes, str]:
    """构造最小合法多文件 .torrent 字节并返回 (bytes, lowercase_info_hash)。"""
    file_entries = []
    for rel, length in files:
        parts = b"".join(_bencode_bytes(p.encode()) for p in rel.split("/"))
        file_entries.append(b"d6:lengthi" + str(length).encode() + b"e4:pathl" + parts + b"ee")
    info_dict = (
        b"d5:filesl"
        + b"".join(file_entries)
        + b"e4:name"
        + _bencode_bytes(name.encode())
        + b"12:piece lengthi16384e6:pieces20:"
        + b"\x00" * 20
        + b"e"
    )
    info_hash = hashlib.sha1(info_dict).hexdigest().lower()
    return b"d4:info" + info_dict + b"e", info_hash


class _MemoryDownloader:
    """受控内存下载器桩：记录提交、选集、恢复与删种调用，支持真实文件清单语义。"""

    def __init__(self) -> None:
        self.torrents: dict[str, TorrentStatus] = {}
        self.submit_calls: list[str] = []
        self.delete_calls: list[tuple[str, bool]] = []
        self.selection_calls: list[tuple[str, list[int]]] = []

    def briefs(self) -> list[TorrentBrief]:
        return [
            TorrentBrief(
                info_hash=h,
                name=st.name,
                content_name=st.name,
                progress=st.progress,
                completed=st.completed,
            )
            for h, st in self.torrents.items()
        ]

    async def list_torrents(self) -> list[TorrentBrief]:
        return self.briefs()

    async def get_torrent(
        self, info_hash: str, *, include_files: bool = True
    ) -> TorrentStatus | None:
        return self.torrents.get(info_hash.lower())

    async def submit(self, request) -> SubmitResult:
        from movieclaw_downloader.torrent import compute_info_hash

        info_hash = compute_info_hash(request.torrent_bytes).lower()
        self.submit_calls.append(info_hash)
        existed = info_hash in self.torrents
        if not existed:
            self.torrents[info_hash] = TorrentStatus(
                info_hash=info_hash,
                name="All.I.Hear.Is.You.S01E13-E16.CMCTV",
                progress=0.0,
                completed=False,
                state="paused" if request.paused else "downloading",
                save_path=request.save_path,
                files=[],
            )
        return SubmitResult(
            info_hash=info_hash,
            name=self.torrents[info_hash].name,
            already_exists=existed,
        )

    async def set_file_selection(self, info_hash: str, keep_indices: list[int]) -> None:
        h = info_hash.lower()
        self.selection_calls.append((h, list(keep_indices)))
        st = self.torrents[h]
        keep = set(keep_indices)
        st.files = [
            f.model_copy(update={"selected": idx in keep})
            for idx, f in enumerate(st.files)
        ]

    async def resume(self, info_hash: str) -> None:
        st = self.torrents.get(info_hash.lower())
        if st is not None:
            st.state = "downloading"

    async def delete_torrent(self, info_hash: str, *, delete_files: bool = False) -> None:
        h = info_hash.lower()
        self.delete_calls.append((h, delete_files))
        self.torrents.pop(h, None)

    async def close(self) -> None:
        return None


@pytest_asyncio.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'issue1433.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("SUBSCRIPTION_DISPATCH_DRY_RUN", "false")
    monkeypatch.setattr(ingest_mod, "_stability", {})
    monkeypatch.setattr(ingest_mod, "_deferred", {})
    monkeypatch.setattr(ingest_mod, "_failed_retry", {})
    monkeypatch.setattr(ingest_mod, "_last_swept", {})
    monkeypatch.setattr(ingest_mod, "QUIET_SECONDS", 0)
    get_settings.cache_clear()
    reset_secret_box()
    reset_setting_store()
    acquisition_ingest.invalidate_downloader_briefs()
    init_db(get_settings().database_url, echo=False)
    await run_migrations()
    init_setting_store()
    yield get_database()
    await jobs.close_job_dispatcher()
    acquisition_ingest.invalidate_downloader_briefs()
    reset_setting_store()
    reset_secret_box()
    await dispose_db()
    monkeypatch.setattr(ingest_mod, "_stability", {})
    monkeypatch.setattr(ingest_mod, "_deferred", {})
    monkeypatch.setattr(ingest_mod, "_failed_retry", {})
    monkeypatch.setattr(ingest_mod, "_last_swept", {})
    monkeypatch.setattr(ingest_mod, "QUIET_SECONDS", 0)
    get_settings.cache_clear()


async def _add_downloader(db) -> int:
    async with db.session() as session:
        dl = DownloaderClient(
            name="主 qB",
            client_type=ClientType.QBITTORRENT,
            url="http://qb.local:8080",
            username="admin",
            password_encrypted=None,
            is_default=True,
            enabled=True,
            status=ConfigStatus.ACTIVE,
        )
        session.add(dl)
        await session.commit()
        await session.refresh(dl)
        assert dl.id is not None
        return dl.id


async def _seed_released_pack(
    db,
    *,
    dl_id: int,
    info_hash: str,
    watch_dir: Path,
    pack_name: str,
    episode_size: int = 100,
    library_path: str = "/cloud/tv/听见你的爱/Season 01/听见你的爱 - S01E13.mkv",
) -> tuple[int, int]:
    async with db.session() as session:
        lib = Library(name="网盘剧集库", kind="tv", root_paths=["/cloud/tv"])
        media = MediaItem(
            kind="tv", tmdb_id=14330, title="听见你的爱", original_title="All I Hear Is You"
        )
        rule = RuleSet(name="默认")
        session.add_all([lib, media, rule])
        await session.flush()
        sub = Subscription(
            media_item_id=media.id, kind="tv", selected_seasons=[1], rule_set_id=rule.id
        )
        session.add(sub)
        await session.flush()
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub.id,
                downloader_id=dl_id,
                info_hash=info_hash,
                torrent_title=pack_name,
                download_name=pack_name,
                save_path=str(watch_dir),
                units=[[1, 13]],
                status=DownloadAttemptStatus.CANCELLED,
                owned_by_movieclaw=True,
                hit_and_run=False,
                last_progress_at=utcnow(),
            )
        )
        lf = LibraryFile(
            library_id=lib.id,
            media_item_id=media.id,
            season_number=1,
            episode_number=13,
            file_path=library_path,
            size_bytes=episode_size,
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            local_bytes=False,
            local_released_at=utcnow(),
        )
        session.add(lf)
        await session.flush()
        session.add(
            DownloadFileSource(
                library_file_id=lf.id, info_hash=info_hash, downloader_id=dl_id
            )
        )
        await session.commit()
        assert lib.id is not None and lf.id is not None
        return lib.id, lf.id


@pytest.mark.asyncio
async def test_release_cleanup_blocks_on_pending_or_failed_ingest_entry_and_recovers(
    env, tmp_path, monkeypatch
) -> None:
    """根因一：落点目录（含子路径）存在 pending/failed ingest_entry 时拒绝删种并发告警；
    条目清零后巡检补删并自动消退告警。
    """
    dl_id = await _add_downloader(env)
    fake_dl = _MemoryDownloader()
    monkeypatch.setattr("movieclaw_downloader.create_downloader", lambda _cfg: fake_dl)
    monkeypatch.setattr(
        "movieclaw_api.services.download_tasks.create_downloader", lambda _cfg: fake_dl
    )

    watch = tmp_path / "watch"
    pack_name = "All.I.Hear.Is.You.S01E13-E16.CMCTV"
    pack_dir = watch / pack_name
    sub_dir = pack_dir / "Sub"
    sub_dir.mkdir(parents=True)
    e13 = pack_dir / "All.I.Hear.Is.You.S01E13.mkv"
    e13.write_bytes(b"e13-video-bytes")

    info_hash = "a" * 40
    lib_id, file_id = await _seed_released_pack(
        env,
        dl_id=dl_id,
        info_hash=info_hash,
        watch_dir=watch,
        pack_name=pack_name,
        episode_size=e13.stat().st_size,
    )
    fake_dl.torrents[info_hash] = TorrentStatus(
        info_hash=info_hash,
        name=pack_name,
        progress=1.0,
        completed=True,
        save_path=str(watch),
        files=[
            TorrentFile(
                path=f"{pack_name}/All.I.Hear.Is.You.S01E13.mkv",
                size_bytes=e13.stat().st_size,
                completed_bytes=e13.stat().st_size,
                selected=True,
            )
        ],
    )

    # 1. 子路径存在 pending 条目 → after_local_released 保留任务并发告警
    async with env.session() as session:
        entry = IngestEntry(
            library_id=lib_id,
            entry_path=str(sub_dir),
            fingerprint="0:0:0",
            status=IngestStatus.PENDING,
            message="待处理",
        )
        session.add(entry)
        await session.commit()
        entry_id = entry.id

    await remove_source.after_local_released(
        LocalReleased(library_id=lib_id, file_id=file_id, bytes=15, hardlinked=True)
    )
    assert fake_dl.delete_calls == []
    assert info_hash in fake_dl.torrents

    notice_key = f"{remove_source.NOTICE_PREFIX}released-sweep:{info_hash}"
    async with env.session() as session:
        notice = (
            await session.execute(
                select(SystemNotice).where(SystemNotice.dedupe_key == notice_key)
            )
        ).scalar_one()
        assert notice.status == NoticeStatus.ACTIVE.value
        assert notice.title_key == "notify.cloudSourceKept.title"
        assert "待处理或失败" in notice.message

    # 2. 条目切为 failed → drive_release_sweep 同样保留任务
    async with env.session() as session:
        row = await session.get(IngestEntry, entry_id)
        assert row is not None
        row.status = IngestStatus.FAILED
        session.add(row)
        await session.commit()

    await drive_release.release_sweep()
    assert fake_dl.delete_calls == []

    # 3. 条目清零（变为 imported 且删除子路径条目）→ 巡检补删成功且告警自动消退
    async with env.session() as session:
        row = await session.get(IngestEntry, entry_id)
        assert row is not None
        await session.delete(row)
        await session.commit()

    await drive_release.release_sweep()
    assert fake_dl.delete_calls == [(info_hash, True)]
    async with env.session() as session:
        notice = (
            await session.execute(
                select(SystemNotice).where(SystemNotice.dedupe_key == notice_key)
            )
        ).scalar_one()
        assert notice.status == NoticeStatus.RESOLVED.value


@pytest.mark.asyncio
async def test_release_cleanup_blocks_uningested_video_and_ignores_untrusted_files(
    env, tmp_path, monkeypatch
) -> None:
    """根因一：无待处理 ingest_entry（或指纹已变）时，目录里仍有未入库视频文件也会拦住清理；
    符号链接、隐藏目录、sample、未选中分片和越界路径元数据不造成误伤。
    """
    dl_id = await _add_downloader(env)
    fake_dl = _MemoryDownloader()
    monkeypatch.setattr("movieclaw_downloader.create_downloader", lambda _cfg: fake_dl)
    monkeypatch.setattr(
        "movieclaw_api.services.download_tasks.create_downloader", lambda _cfg: fake_dl
    )

    watch = tmp_path / "watch"
    outside = tmp_path / "outside.mkv"
    outside.write_bytes(b"outside-secret-video")

    pack_name = "All.I.Hear.Is.You.S01E13-E16.CMCTV"
    pack_dir = watch / pack_name
    pack_dir.mkdir(parents=True)
    e13 = pack_dir / "All.I.Hear.Is.You.S01E13.mkv"
    e16 = pack_dir / "All.I.Hear.Is.You.S01E16.mkv"
    e13.write_bytes(b"e13-content-1234")
    e16.write_bytes(b"e16-uningested-video-content")
    # 不受信任/非目标文件：符号链接、隐藏目录、sample、未选中的半截文件
    (pack_dir / "symlink_outside.mkv").symlink_to(outside)
    hidden = pack_dir / ".unwanted"
    hidden.mkdir()
    (hidden / "All.I.Hear.Is.You.S01E14.mkv").write_bytes(b"unwanted-spillover")
    (pack_dir / "All.I.Hear.Is.You.sample.mkv").write_bytes(b"sample")
    (pack_dir / "readme.txt").write_text("nfo")
    unselected_part = pack_dir / "All.I.Hear.Is.You.S01E15.mkv"
    unselected_part.write_bytes(b"partial-piece")

    info_hash = "b" * 40
    lib_id, _file_id = await _seed_released_pack(
        env,
        dl_id=dl_id,
        info_hash=info_hash,
        watch_dir=watch,
        pack_name=pack_name,
        episode_size=e13.stat().st_size,
    )
    fake_dl.torrents[info_hash] = TorrentStatus(
        info_hash=info_hash,
        name=pack_name,
        progress=1.0,
        completed=True,
        save_path=str(watch),
        files=[
            # 含恶意越界路径元数据（必须被忽略）
            TorrentFile(path="../outside.mkv", size_bytes=100, completed_bytes=100, selected=True),
            TorrentFile(path="/etc/passwd", size_bytes=100, completed_bytes=100, selected=True),
            TorrentFile(
                path=f"{pack_name}/All.I.Hear.Is.You.S01E13.mkv",
                size_bytes=e13.stat().st_size,
                completed_bytes=e13.stat().st_size,
                selected=True,
            ),
            TorrentFile(
                path=f"{pack_name}/All.I.Hear.Is.You.S01E15.mkv",
                size_bytes=10_000,
                completed_bytes=len(b"partial-piece"),
                selected=False,
            ),
            TorrentFile(
                path=f"{pack_name}/All.I.Hear.Is.You.S01E16.mkv",
                size_bytes=e16.stat().st_size,
                completed_bytes=e16.stat().st_size,
                selected=True,
            ),
        ],
    )

    # 1. 目录里仍有未入库的 E16（旧 imported 指纹已过时）→ 拒绝删种并发告警
    async with env.session() as session:
        session.add(
            IngestEntry(
                library_id=lib_id,
                entry_path=str(pack_dir),
                fingerprint="stale:1:1",
                status=IngestStatus.IMPORTED,
                imported_count=1,
            )
        )
        await session.commit()

    await drive_release.release_sweep()
    assert fake_dl.delete_calls == []
    notice_key = f"{remove_source.NOTICE_PREFIX}released-sweep:{info_hash}"
    async with env.session() as session:
        notice = (
            await session.execute(
                select(SystemNotice).where(SystemNotice.dedupe_key == notice_key)
            )
        ).scalar_one()
        assert notice.status == NoticeStatus.ACTIVE.value
        assert "尚未入库的视频文件" in notice.message

    # 2. E16 移走/入库后，仅剩已入库的 E13 与非目标文件 → 正常清理，不误伤
    e16.unlink()
    await drive_release.release_sweep()
    assert fake_dl.delete_calls == [(info_hash, True)]


@pytest.mark.asyncio
async def test_release_cleanup_allows_movie_with_bonus_when_imported_fingerprint_matches(
    env, tmp_path, monkeypatch
) -> None:
    """正常路径不误伤：电影目录含正片与花絮，ingest 已按当前指纹结案为 IMPORTED，腾空后正常删种。"""
    dl_id = await _add_downloader(env)
    fake_dl = _MemoryDownloader()
    monkeypatch.setattr("movieclaw_downloader.create_downloader", lambda _cfg: fake_dl)
    monkeypatch.setattr(
        "movieclaw_api.services.download_tasks.create_downloader", lambda _cfg: fake_dl
    )

    watch = tmp_path / "watch"
    movie_dir = watch / "Movie.2025.2160p"
    movie_dir.mkdir(parents=True)
    main_vid = movie_dir / "Movie.2025.2160p.mkv"
    bonus_vid = movie_dir / "Bonus.Featurette.mkv"
    main_vid.write_bytes(b"main-movie-data-0000")
    bonus_vid.write_bytes(b"bonus")
    # 常规隐藏文件（如 .DS_Store）应与 ingest._snapshot 同口径计入指纹，不造成误拦
    (movie_dir / ".DS_Store").write_bytes(b"finder-meta")
    snap = ingest_mod._snapshot(movie_dir)

    info_hash = "c" * 40
    lib_id, file_id = await _seed_released_pack(
        env,
        dl_id=dl_id,
        info_hash=info_hash,
        watch_dir=watch,
        pack_name=movie_dir.name,
        episode_size=main_vid.stat().st_size,
        library_path="/cloud/movies/Movie (2025)/Movie (2025).mkv",
    )
    async with env.session() as session:
        session.add(
            IngestEntry(
                library_id=lib_id,
                entry_path=str(movie_dir),
                fingerprint=snap.fingerprint,
                status=IngestStatus.IMPORTED,
                imported_count=1,
            )
        )
        await session.commit()

    fake_dl.torrents[info_hash] = TorrentStatus(
        info_hash=info_hash,
        name=movie_dir.name,
        progress=1.0,
        completed=True,
        save_path=str(watch),
        files=[
            TorrentFile(
                path=f"{movie_dir.name}/{main_vid.name}",
                size_bytes=main_vid.stat().st_size,
                completed_bytes=main_vid.stat().st_size,
                selected=True,
            ),
            TorrentFile(
                path=f"{movie_dir.name}/{bonus_vid.name}",
                size_bytes=bonus_vid.stat().st_size,
                completed_bytes=bonus_vid.stat().st_size,
                selected=True,
            ),
        ],
    )

    await remove_source.after_local_released(
        LocalReleased(library_id=lib_id, file_id=file_id, bytes=20, hardlinked=True)
    )
    assert fake_dl.delete_calls == [(info_hash, True)]


@pytest.mark.asyncio
async def test_redelivery_same_infohash_refreshes_attempt_units_and_keeps_merge_when_existing(
    env, tmp_path, monkeypatch
) -> None:
    """根因二：同一 infohash 删种后重新投递（already_exists=False）时刷新 attempt.units 为本次目标；
    若任务仍在下载器里（already_exists=True）则维持合并语义。
    """
    dl_id = await _add_downloader(env)
    watch = tmp_path / "watch"
    watch.mkdir()
    lib_id = await _make_library(env, kind=MediaKind.TV, root=tmp_path / "tv")
    await _make_rule(env, library_id=lib_id, source=watch)

    info_hash = "d" * 40
    pack_name = "All.I.Hear.Is.You.S01E13-E16.CMCTV"
    async with env.session() as session:
        item = MediaItem(
            kind="tv", tmdb_id=14331, title="听见你的爱", original_title="All I Hear Is You"
        )
        rule = RuleSet(name="默认")
        session.add_all([item, rule])
        await session.flush()
        sub = Subscription(
            media_item_id=item.id,
            kind="tv",
            selected_seasons=[1],
            rule_set_id=rule.id,
            library_id=lib_id,
        )
        session.add(sub)
        await session.flush()
        w13 = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=13,
            status=WantedStatus.IMPORTED,
            info_hash=info_hash,
        )
        w16 = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=16,
            status=WantedStatus.WANTED,
        )
        w15 = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=15,
            status=WantedStatus.WANTED,
        )
        old_attempt = SubscriptionDownloadAttempt(
            subscription_id=sub.id,
            downloader_id=dl_id,
            info_hash=info_hash,
            site_id="ssd",
            torrent_id="636550",
            torrent_title=pack_name,
            download_name=pack_name,
            save_path=str(watch),
            units=[[1, 13]],
            status=DownloadAttemptStatus.CANCELLED,
            owned_by_movieclaw=True,
            hit_and_run=False,
            last_progress_at=utcnow(),
        )
        session.add_all([w13, w16, w15, old_attempt])
        await session.commit()
        sub_id, item_id, w16_id, w15_id = sub.id, item.id, w16.id, w15.id

    submit_existing = {"flag": False}

    async def fake_submit_real(session, _candidate, **_kwargs):
        dl = await session.get(DownloaderClient, dl_id)
        return (
            SubmitResult(
                info_hash=info_hash,
                name=pack_name,
                already_exists=submit_existing["flag"],
                skipped_file_count=3,
            ),
            dl,
        )

    dispatch_mod = importlib.import_module("movieclaw_api.services.subscription.dispatch")
    monkeypatch.setattr(dispatch_mod, "_submit_real", fake_submit_real)
    monkeypatch.setattr(
        "movieclaw_api.services.subscription.pack_extension.create_downloader",
        lambda _cfg: _MemoryDownloader(),
    )

    candidate = TorrentCandidate(
        site_id="ssd",
        torrent_id="636550",
        title=pack_name,
        subtitle="",
        download_url="https://example.invalid/636550.torrent",
        attrs=TorrentAttrs(resolution="1080p", media_source="WEB-DL"),
    )
    match = IdentityMatch(
        confidence="exact_id",
        episodes=frozenset({(1, 13), (1, 14), (1, 15), (1, 16)}),
    )

    # 1. 全新重投（already_exists=False）：units 刷新为 [[1, 16]]，不再残留过时的 [1, 13]
    async with env.session() as session:
        sub = await session.get(Subscription, sub_id)
        item = await session.get(MediaItem, item_id)
        w16 = await session.get(WantedItem, w16_id)
        assert sub and item and w16
        ok = await dispatch(
            session,
            subscription=sub,
            item=item,
            wanted_rows=[w16],
            candidate=candidate,
            verdict=RuleVerdict(accepted=True),
            source="主动搜索",
            match=match,
        )
        assert ok is True

    async with env.session() as session:
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == info_hash
                )
            )
        ).scalar_one()
        assert attempt.status == DownloadAttemptStatus.ACTIVE
        assert attempt.units == [[1, 16]]

    # 2. 下载器里已存在该任务（already_exists=True）：units 合并 [[1, 15], [1, 16]]
    submit_existing["flag"] = True
    async with env.session() as session:
        sub = await session.get(Subscription, sub_id)
        item = await session.get(MediaItem, item_id)
        w15 = await session.get(WantedItem, w15_id)
        assert sub and item and w15
        ok = await dispatch(
            session,
            subscription=sub,
            item=item,
            wanted_rows=[w15],
            candidate=candidate,
            verdict=RuleVerdict(accepted=True),
            source="主动搜索",
            match=match,
        )
        assert ok is True

    async with env.session() as session:
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == info_hash
                )
            )
        ).scalar_one()
        assert attempt.units == [[1, 15], [1, 16]]


@pytest.mark.asyncio
async def test_replacement_rejects_previously_tried_hash_before_downloader_submit(
    env, tmp_path, monkeypatch
) -> None:
    """根因二：死种换源遇到历史已取消 attempt 的同一 infohash（如 H&R 非 False 的季包）时，
    在 before_submit 阶段直接跳过，绝不往下载器里提交孤儿任务导致 units 失步。
    """
    dl_id = await _add_downloader(env)
    fake_dl = _MemoryDownloader()
    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.create_downloader", lambda _cfg: fake_dl
    )

    pack_name = "All.I.Hear.Is.You.S01E13-E16.1080p.WEB-DL-CMCTV"
    torrent_bytes, pack_hash = _bencode_torrent(
        pack_name,
        [
            ("All.I.Hear.Is.You.S01E13.mkv", 100),
            ("All.I.Hear.Is.You.S01E16.mkv", 120),
        ],
    )

    class _FakeSite:
        async def download_torrent(self, _url: str) -> bytes:
            return torrent_bytes

    class _FakeSiteAccess:
        async def get(self, _site_id: str) -> _FakeSite:
            return _FakeSite()

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access", lambda: _FakeSiteAccess()
    )

    watch = tmp_path / "watch"
    watch.mkdir()
    lib_id = await _make_library(env, kind=MediaKind.TV, root=tmp_path / "tv")
    await _make_rule(env, library_id=lib_id, source=watch)

    stalled_hash = "e" * 40
    async with env.session() as session:
        item = MediaItem(
            kind="tv",
            tmdb_id=14332,
            title="听见你的爱",
            original_title="All I Hear Is You",
            aliases=["All I Hear Is You", "听见你的爱"],
        )
        rule = RuleSet(name="默认", spec={})
        session.add_all([item, rule])
        await session.flush()
        sub = Subscription(
            media_item_id=item.id,
            kind="tv",
            selected_seasons=[1],
            rule_set_id=rule.id,
            library_id=lib_id,
        )
        session.add(sub)
        await session.flush()
        session.add(
            WantedItem(
                subscription_id=sub.id,
                media_item_id=item.id,
                season_number=1,
                episode_number=16,
                status=WantedStatus.GRABBED,
                info_hash=stalled_hash,
            )
        )
        # 历史已取消的 E13 投递记录仍持有 pack_hash
        cancelled_pack = SubscriptionDownloadAttempt(
            subscription_id=sub.id,
            downloader_id=dl_id,
            info_hash=pack_hash,
            site_id="ssd",
            torrent_id="636550",
            torrent_title=pack_name,
            units=[[1, 13]],
            status=DownloadAttemptStatus.CANCELLED,
            owned_by_movieclaw=True,
            hit_and_run=True,
            last_progress_at=utcnow(),
        )
        stalled = SubscriptionDownloadAttempt(
            subscription_id=sub.id,
            downloader_id=dl_id,
            info_hash=stalled_hash,
            site_id="other",
            torrent_id="999",
            torrent_title="All.I.Hear.Is.You.S01E16.1080p.WEB-DL",
            units=[[1, 16]],
            quality={"resolution": "1080p", "media_source": "WEB-DL"},
            status=DownloadAttemptStatus.REPLACEMENT_PENDING,
            owned_by_movieclaw=True,
            hit_and_run=False,
            last_progress_at=utcnow(),
        )
        site_row = SiteTorrent(
            site_id="ssd",
            torrent_id="636550",
            title=pack_name,
            subtitle="听见你的爱 第13-16集",
            download_url="https://example.invalid/636550.torrent",
            source=TorrentSource.SEARCH,
            seeders=10,
            hit_and_run=True,
            attrs={"resolution": "1080p", "media_source": "WEB-DL"},
        )
        session.add_all([cancelled_pack, stalled, site_row])
        await session.commit()
        stalled_id = stalled.id

    async with env.session() as session:
        stalled_row = await session.get(SubscriptionDownloadAttempt, stalled_id)
        site_rows = list((await session.execute(select(SiteTorrent))).scalars().all())
        assert stalled_row is not None
        submitted = await replacement_mod._try_candidates(
            session, stalled_row, site_rows, source="死种主动换源"
        )
        assert submitted is False

    # 关键断言：downloader.submit 从未被调用，没有孤儿任务落入下载器
    assert fake_dl.submit_calls == []
    assert fake_dl.torrents == {}


@pytest.mark.asyncio
async def test_stale_terminal_attempt_does_not_trigger_delivery_unit_conflict(
    env, tmp_path
) -> None:
    """根因二：历史已取消/已入库/失败/被替代的旧 attempt 不提供 delivery_unit_hint，
    即使目录里是同 hash 的另一个单集文件也不会造成永久 deliveryUnitConflict。
    """
    pack_hash = "f" * 40
    e16_file = tmp_path / "All.I.Hear.Is.You.S01E16.mkv"
    e16_file.touch()

    async with env.session() as session:
        item = MediaItem(
            kind="tv",
            tmdb_id=14333,
            title="听见你的爱",
            original_title="All I Hear Is You",
        )
        rule = RuleSet(name="默认")
        session.add_all([item, rule])
        await session.flush()
        sub = Subscription(media_item_id=item.id, kind="tv", rule_set_id=rule.id)
        session.add(sub)
        await session.flush()
        attempt = SubscriptionDownloadAttempt(
            subscription_id=sub.id,
            info_hash=pack_hash,
            site_id="ssd",
            torrent_id="636550",
            units=[[1, 13]],
            status=DownloadAttemptStatus.CANCELLED,
            last_progress_at=utcnow(),
        )
        session.add(attempt)
        await session.commit()
        item_id, attempt_id = item.id, attempt.id

    async def file_writers() -> dict[str, frozenset[str]]:
        return {e16_file.name: frozenset({pack_hash})}

    for terminal_status in (
        DownloadAttemptStatus.CANCELLED,
        DownloadAttemptStatus.IMPORTED,
        DownloadAttemptStatus.FAILED,
        DownloadAttemptStatus.SUPERSEDED,
    ):
        async with env.session() as session:
            row = await session.get(SubscriptionDownloadAttempt, attempt_id)
            assert row is not None
            row.status = terminal_status
            session.add(row)
            await session.commit()

        async with env.session() as session:
            provenance = await acquisition_ingest.load_delivery_provenance(
                session, [pack_hash], file_writers, media_item_id=item_id
            )
            # 历史来源戳仍保留
            assert provenance.stamp(e16_file.name, (1, 16)) == ("ssd", "636550")
            # 但不再作为目标单元提示误杀显式 S01E16
            assert provenance.delivery_unit_hint(e16_file.name, batch_video_count=1) is None
            resolved = resolve_units(
                [e16_file],
                entry_name="All.I.Hear.Is.You.S01E13-E16.CMCTV",
                known_seasons={1},
                delivery_hint_for=lambda _f, p=provenance: p.delivery_unit_hint(
                    e16_file.name, batch_video_count=1
                ),
            )[e16_file]
            assert (resolved.season, resolved.episode) == (1, 16)
            assert resolved.rejected_reason is None


@pytest.mark.asyncio
async def test_issue_1433_season_pack_release_redelivery_and_sweep_e2e(
    env, tmp_path, monkeypatch
) -> None:
    """端到端复现 #1433 完整用户场景：
    季包选择性下载 E13 → 入库 → 腾空本地删种 → 同 hash 重投选择性下载 E16 →
    E16 未入库前巡检保留任务并发告警 → E16 正常入库无冲突 → E16 腾空后巡检补删并消退告警。
    """
    await _add_downloader(env)
    fake_dl = _MemoryDownloader()
    monkeypatch.setattr("movieclaw_downloader.create_downloader", lambda _cfg: fake_dl)
    monkeypatch.setattr(
        "movieclaw_api.services.download_tasks.create_downloader", lambda _cfg: fake_dl
    )
    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.create_downloader", lambda _cfg: fake_dl
    )

    root, watch = tmp_path / "cloud_tv", tmp_path / "watch"
    watch.mkdir()
    lib_id = await _make_library(env, kind=MediaKind.TV, root=root)
    await _make_rule(env, library_id=lib_id, source=watch)

    pack_name = "All.I.Hear.Is.You.S01E13-E16.1080p.WEB-DL-CMCTV"
    e13_rel = f"{pack_name}/All.I.Hear.Is.You.S01E13.mkv"
    e16_rel = f"{pack_name}/All.I.Hear.Is.You.S01E16.mkv"
    torrent_bytes, pack_hash = _bencode_torrent(
        pack_name,
        [
            (e13_rel, 18),
            (f"{pack_name}/All.I.Hear.Is.You.S01E14.mkv", 20),
            (f"{pack_name}/All.I.Hear.Is.You.S01E15.mkv", 20),
            (e16_rel, 22),
        ],
    )

    class _FakeSite:
        async def download_torrent(self, _url: str) -> bytes:
            return torrent_bytes

    class _FakeSiteAccess:
        async def get(self, _site_id: str) -> _FakeSite:
            return _FakeSite()

    # 覆盖 submit，让提交时自动带上完整文件清单供选择性下载规划
    orig_submit = fake_dl.submit

    async def submit_with_files(request) -> SubmitResult:
        res = await orig_submit(request)
        if not res.already_exists:
            st = fake_dl.torrents[res.info_hash]
            st.name = pack_name
            st.files = [
                TorrentFile(path=e13_rel, size_bytes=18, completed_bytes=0, selected=True),
                TorrentFile(
                    path=f"{pack_name}/All.I.Hear.Is.You.S01E14.mkv",
                    size_bytes=20,
                    completed_bytes=0,
                    selected=True,
                ),
                TorrentFile(
                    path=f"{pack_name}/All.I.Hear.Is.You.S01E15.mkv",
                    size_bytes=20,
                    completed_bytes=0,
                    selected=True,
                ),
                TorrentFile(path=e16_rel, size_bytes=22, completed_bytes=0, selected=True),
            ]
        return res

    fake_dl.submit = submit_with_files  # type: ignore[method-assign]

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access", lambda: _FakeSiteAccess()
    )
    monkeypatch.setattr(ingest_mod, "probe_media", lambda _path: _FAKE_SPEC)

    async def no_assets(_media_item_id: int) -> None:
        return None

    async def unexpected_identify(*_args, **_kwargs):
        pytest.fail("应通过订阅 info_hash 认领身份，不走名称识别")

    monkeypatch.setattr("movieclaw_api.services.media_scrape.ensure_assets", no_assets)
    monkeypatch.setattr(ingest_mod, "_identify", unexpected_identify)

    async def briefs():
        return fake_dl.briefs()

    async def statuses(matches):
        return [
            (SimpleNamespace(path_mappings=None), fake_dl.torrents[m.info_hash.lower()])
            for m in matches
            if m.info_hash.lower() in fake_dl.torrents
        ]

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", briefs)
    monkeypatch.setattr(acquisition_ingest, "_matched_torrent_statuses", statuses)

    async with env.session() as session:
        item = MediaItem(
            kind="tv",
            tmdb_id=14339,
            title="听见你的爱",
            original_title="All I Hear Is You",
            year=2026,
        )
        rule_set = RuleSet(name="默认", spec={})
        session.add_all([item, rule_set])
        await session.flush()
        session.add(MediaSeason(media_item_id=item.id, season_number=1))
        sub = Subscription(
            media_item_id=item.id,
            kind="tv",
            selected_seasons=[1],
            rule_set_id=rule_set.id,
            library_id=lib_id,
        )
        session.add(sub)
        await session.flush()
        w13 = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=13,
            status=WantedStatus.WANTED,
        )
        w16 = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=16,
            status=WantedStatus.WANTED,
        )
        session.add_all([w13, w16])
        await session.commit()
        sub_id, item_id, w13_id, w16_id = sub.id, item.id, w13.id, w16.id
        watch_rule = (await session.execute(select(ImportWatch))).scalar_one()

    candidate = TorrentCandidate(
        site_id="ssd",
        torrent_id="636550",
        title=pack_name,
        subtitle="",
        download_url="https://example.invalid/636550.torrent",
        attrs=TorrentAttrs(resolution="1080p", media_source="WEB-DL"),
    )
    match = IdentityMatch(
        confidence="exact_id",
        episodes=frozenset({(1, 13), (1, 14), (1, 15), (1, 16)}),
    )
    library = await _get_library(env, lib_id)
    await jobs.init_job_dispatcher(max_parallel=1)

    # --- 阶段 1：首次投递只下 E13，硬链入库，本地腾空后正常删种 ---
    async with env.session() as session:
        sub = await session.get(Subscription, sub_id)
        item = await session.get(MediaItem, item_id)
        w13 = await session.get(WantedItem, w13_id)
        assert sub and item and w13
        assert await dispatch(
            session,
            subscription=sub,
            item=item,
            wanted_rows=[w13],
            candidate=candidate,
            verdict=RuleVerdict(accepted=True),
            source="主动搜索",
            match=match,
        )

    assert fake_dl.selection_calls[-1] == (pack_hash, [0])
    pack_dir = watch / pack_name
    pack_dir.mkdir(parents=True)
    e13_disk = pack_dir / "All.I.Hear.Is.You.S01E13.mkv"
    e13_disk.write_bytes(b"episode-13-payload")
    fake_dl.torrents[pack_hash].progress = 1.0
    fake_dl.torrents[pack_hash].completed = True
    fake_dl.torrents[pack_hash].files[0].completed_bytes = 18

    await ingest_mod._sweep_dir(watch_rule, library)
    async with env.session() as session:
        j1 = (
            await session.execute(select(Job).where(Job.job_type == "library.ingest"))
        ).scalar_one()
    done_1 = await _wait_job_status(j1.id, JobStatus.SUCCEEDED, timeout=20)
    assert done_1.status == JobStatus.SUCCEEDED

    # 模拟 E13 上传核验后本地腾空 → 删种 + 删源目录
    async with env.session() as session:
        f13 = (
            await session.execute(
                select(LibraryFile).where(LibraryFile.episode_number == 13)
            )
        ).scalar_one()
        f13.local_bytes = False
        f13.local_released_at = utcnow()
        session.add(f13)
        await session.commit()
        f13_id = f13.id

    await remove_source.after_local_released(
        LocalReleased(library_id=lib_id, file_id=f13_id, bytes=18, hardlinked=True)
    )
    assert fake_dl.delete_calls == [(pack_hash, True)]
    # 模拟 qB delete_files=True 删掉源目录
    e13_disk.unlink()
    pack_dir.rmdir()

    # --- 阶段 2：同 hash 重投补 E16，attempt.units 刷新为 [[1, 16]] ---
    async with env.session() as session:
        sub = await session.get(Subscription, sub_id)
        item = await session.get(MediaItem, item_id)
        w16 = await session.get(WantedItem, w16_id)
        assert sub and item and w16
        assert await dispatch(
            session,
            subscription=sub,
            item=item,
            wanted_rows=[w16],
            candidate=candidate,
            verdict=RuleVerdict(accepted=True),
            source="主动搜索",
            match=match,
        )

    assert fake_dl.selection_calls[-1] == (pack_hash, [3])
    async with env.session() as session:
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == pack_hash
                )
            )
        ).scalar_one()
        assert attempt.status == DownloadAttemptStatus.ACTIVE
        assert attempt.units == [[1, 16]]

    # E16 下完落盘，此时尚未入库
    pack_dir.mkdir(parents=True)
    e16_disk = pack_dir / "All.I.Hear.Is.You.S01E16.mkv"
    e16_disk.write_bytes(b"episode-16-new-payload")
    fake_dl.torrents[pack_hash].progress = 1.0
    fake_dl.torrents[pack_hash].completed = True
    fake_dl.torrents[pack_hash].files[3].completed_bytes = 22

    # 巡检在 E16 未入库前运行：保留任务与源文件
    await drive_release.release_sweep()
    assert fake_dl.delete_calls == [(pack_hash, True)]
    assert e16_disk.is_file()

    # --- 阶段 3：自动入库处理 E16 → 不再触发 deliveryUnitConflict，正常入库 ---
    await ingest_mod._sweep_dir(watch_rule, library)
    async with env.session() as session:
        j2 = (
            await session.execute(
                select(Job).where(Job.job_type == "library.ingest", Job.id != j1.id)
            )
        ).scalar_one()
    done_2 = await _wait_job_status(j2.id, JobStatus.SUCCEEDED, timeout=20)
    assert done_2.status == JobStatus.SUCCEEDED

    async with env.session() as session:
        w16_after = await session.get(WantedItem, w16_id)
        entry = (
            await session.execute(
                select(IngestEntry).where(IngestEntry.entry_path == str(pack_dir))
            )
        ).scalar_one()
        f16 = (
            await session.execute(
                select(LibraryFile).where(LibraryFile.episode_number == 16)
            )
        ).scalar_one()
        assert w16_after is not None and w16_after.status == WantedStatus.IMPORTED
        assert entry.status == IngestStatus.IMPORTED
        assert f16.season_number == 1 and f16.episode_number == 16
        # --- 阶段 4：E16 本地腾空后，巡检安全补删种子 ---
        f16.local_bytes = False
        f16.local_released_at = utcnow()
        session.add(f16)
        await session.commit()

    await drive_release.release_sweep()
    assert fake_dl.delete_calls == [(pack_hash, True), (pack_hash, True)]
    assert fake_dl.torrents == {}


@pytest.mark.asyncio
async def test_release_cleanup_skipped_checks_fingerprint_and_ignored_stays_permanent(
    env, tmp_path, monkeypatch
) -> None:
    """P1-1：SKIPPED 仅在指纹未变时放行；目录新增未入库视频后必须拦删；IGNORED 永久放行。"""
    dl_id = await _add_downloader(env)
    fake_dl = _MemoryDownloader()
    monkeypatch.setattr("movieclaw_downloader.create_downloader", lambda _cfg: fake_dl)
    monkeypatch.setattr(
        "movieclaw_api.services.download_tasks.create_downloader", lambda _cfg: fake_dl
    )

    watch = tmp_path / "watch"
    pack_name = "Skipped.Show.S01"
    pack_dir = watch / pack_name
    pack_dir.mkdir(parents=True)
    e13 = pack_dir / "Skipped.Show.S01E13.mkv"
    e16 = pack_dir / "Skipped.Show.S01E16.mkv"
    e13.write_bytes(b"e13-imported")
    e16.write_bytes(b"e16-new-uningested")

    info_hash = "1" * 40
    lib_id, file_id = await _seed_released_pack(
        env,
        dl_id=dl_id,
        info_hash=info_hash,
        watch_dir=watch,
        pack_name=pack_name,
        episode_size=e13.stat().st_size,
    )
    fake_dl.torrents[info_hash] = TorrentStatus(
        info_hash=info_hash,
        name=pack_name,
        progress=1.0,
        completed=True,
        save_path=str(watch),
        files=[
            TorrentFile(
                path=f"{pack_name}/{e13.name}",
                size_bytes=e13.stat().st_size,
                completed_bytes=e13.stat().st_size,
                selected=True,
            ),
            TorrentFile(
                path=f"{pack_name}/{e16.name}",
                size_bytes=e16.stat().st_size,
                completed_bytes=e16.stat().st_size,
                selected=True,
            ),
        ],
    )

    # 1. SKIPPED 且指纹已过时（目录里新增了未入库的 E16）→ 拦删并发告警
    async with env.session() as session:
        entry = IngestEntry(
            library_id=lib_id,
            entry_path=str(pack_dir),
            fingerprint="old-fp:1:1",
            status=IngestStatus.SKIPPED,
        )
        session.add(entry)
        await session.commit()
        entry_id = entry.id

    await remove_source.after_local_released(
        LocalReleased(library_id=lib_id, file_id=file_id, bytes=12, hardlinked=True)
    )
    assert fake_dl.delete_calls == []

    # 2. 用户显式 IGNORED（即使指纹不同）→ 永久放行删种，并消退先前告警（P1-2）
    async with env.session() as session:
        row = await session.get(IngestEntry, entry_id)
        assert row is not None
        row.status = IngestStatus.IGNORED
        session.add(row)
        await session.commit()

    await remove_source.after_local_released(
        LocalReleased(library_id=lib_id, file_id=file_id, bytes=12, hardlinked=True)
    )
    assert fake_dl.delete_calls == [(info_hash, True)]

    notice_key = f"{remove_source.NOTICE_PREFIX}released-sweep:{info_hash}"
    async with env.session() as session:
        notice = (
            await session.execute(
                select(SystemNotice).where(SystemNotice.dedupe_key == notice_key)
            )
        ).scalar_one()
        assert notice.status == NoticeStatus.RESOLVED.value


@pytest.mark.asyncio
async def test_release_cleanup_unselected_in_progress_suffix_and_season_mapping(
    env, tmp_path, monkeypatch
) -> None:
    """P1-3 + P2-2：未选中未完成分片带 .!qB 后缀不误拦，而真实下载中 .!qB 仍拦；
    站点 season_mapping（S02E01 → TMDB S01E13）场景逐文件匹配不误判为未入库。
    """
    from movieclaw_matcher.seasons import SNAPSHOT_KEY

    dl_id = await _add_downloader(env)
    fake_dl = _MemoryDownloader()
    monkeypatch.setattr("movieclaw_downloader.create_downloader", lambda _cfg: fake_dl)
    monkeypatch.setattr(
        "movieclaw_api.services.download_tasks.create_downloader", lambda _cfg: fake_dl
    )

    watch = tmp_path / "watch"
    pack_name = "Mapped.Show.S02"
    pack_dir = watch / pack_name
    pack_dir.mkdir(parents=True)
    s02e01 = pack_dir / "Mapped.Show.S02E01.mkv"
    s02e01.write_bytes(b"mapped-e13-bytes")
    # 未选中分片带 qB 未完成后缀 .!qB（含大写 B）
    unselected_qb = pack_dir / "Mapped.Show.S02E02.mkv.!qB"
    unselected_qb.write_bytes(b"boundary-piece")
    # 真实正在下载的另一集带 .!qB（不在 unselected_incomplete 中）
    active_qb = pack_dir / "Mapped.Show.S02E04.mkv.!qB"
    active_qb.write_bytes(b"downloading-e16")

    info_hash = "2" * 40
    lib_id, file_id = await _seed_released_pack(
        env,
        dl_id=dl_id,
        info_hash=info_hash,
        watch_dir=watch,
        pack_name=pack_name,
        episode_size=s02e01.stat().st_size,
    )
    # 写入站点季号映射快照：站点 S02 → TMDB S01E13..E24
    season_mapping = [{"site_season": 2, "season": 1, "start": 13, "end": 24}]
    async with env.session() as session:
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == info_hash
                )
            )
        ).scalar_one()
        attempt.submission = {SNAPSHOT_KEY: season_mapping}
        session.add(attempt)
        await session.commit()

    fake_dl.torrents[info_hash] = TorrentStatus(
        info_hash=info_hash,
        name=pack_name,
        progress=1.0,
        completed=True,
        save_path=str(watch),
        files=[
            TorrentFile(
                path=f"{pack_name}/Mapped.Show.S02E01.mkv",
                size_bytes=s02e01.stat().st_size,
                completed_bytes=s02e01.stat().st_size,
                selected=True,
            ),
            TorrentFile(
                path=f"{pack_name}/Mapped.Show.S02E02.mkv",
                size_bytes=10_000,
                completed_bytes=len(b"boundary-piece"),
                selected=False,
            ),
        ],
    )

    # 1. 存在非未选中的 .!qB 文件 → 正确拦删
    await remove_source.after_local_released(
        LocalReleased(library_id=lib_id, file_id=file_id, bytes=16, hardlinked=True)
    )
    assert fake_dl.delete_calls == []

    # 2. 移除真实下载中 .!qB 后，仅剩映射匹配的 S02E01（→ TMDB S01E13）与未选中 .!qB
    #    → 正常删种并消退告警
    active_qb.unlink()
    await remove_source.after_local_released(
        LocalReleased(library_id=lib_id, file_id=file_id, bytes=16, hardlinked=True)
    )
    assert fake_dl.delete_calls == [(info_hash, True)]

    notice_key = f"{remove_source.NOTICE_PREFIX}released-sweep:{info_hash}"
    async with env.session() as session:
        notice = (
            await session.execute(
                select(SystemNotice).where(SystemNotice.dedupe_key == notice_key)
            )
        ).scalar_one()
        assert notice.status == NoticeStatus.RESOLVED.value
