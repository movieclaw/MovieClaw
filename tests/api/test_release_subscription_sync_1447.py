"""Issue #1447 回归测试：网盘自动腾空、原地订阅识别、落点健康检查与目录级告警收口。

覆盖四条核心防线：
1. 原地扫描（scan._identify_with_fallback）优先复用订阅/手动下载的 identity_hint，
   TMDB 短暂不可达时不再退化为临时建档；
2. 网盘腾空（drives.release.try_release）在 GATE_TIMEOUT 之前对关联在途订阅
   （GRABBED/DOWNLOADED）加硬守卫，同时不永久阻塞无订阅归属的普通临时文件；
3. 落点核验（download_progress._verify_landing）识别已核验且系统主动腾空的副本，
   不误报挂载故障、不触发 landing_brake；
4. 单种子告警消退后（claim_files -> close_fulfilled_wanted 与 _requeue），
   reconcile_landing_groups 在无剩余活跃子告警时自动消退目录级红灯并解除刹车，
   同目录仍有其他活跃子告警时不误消并刷新统计。
"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlmodel import select

import movieclaw_api.services.download_progress as progress_mod
import movieclaw_api.services.library.scan as scan_mod
from movieclaw_api.core.config import get_settings
from movieclaw_api.i18n.stored import reference
from movieclaw_api.services.download_health import landing_brake, landing_group_key
from movieclaw_api.services.drives import gateway, release, sources
from movieclaw_api.services.library import claim as claim_mod
from movieclaw_api.services.library.scan import scan_library
from movieclaw_api.services.media_library import MediaLibraryService
from movieclaw_api.services.subscription.core import SubscriptionService
from movieclaw_db.engine import dispose_db, get_database, init_db
from movieclaw_db.migrations import run_migrations
from movieclaw_db.models import (
    ActivityType,
    DownloadAttemptStatus,
    DownloadFileSource,
    DriveAccount,
    FileSource,
    FileState,
    LibraryCloudFolder,
    LibraryFile,
    LibraryFileFingerprint,
    LibraryFileReplica,
    MediaEpisode,
    MediaItem,
    MediaSeason,
    RuleSet,
    Subscription,
    SubscriptionActivity,
    SubscriptionDownloadAttempt,
    SubscriptionStatus,
    WantedItem,
    WantedStatus,
    utcnow,
)
from movieclaw_db.models.downloader_client import ClientType, DownloaderClient
from movieclaw_db.models.library_file import IdentitySource, UnidentifiedCode
from movieclaw_db.models.library_file_replica import (
    REPLICA_LOST,
    REPLICA_ORIGIN_UPLOADED,
    REPLICA_VERIFIED,
)
from movieclaw_db.models.system_notice import NoticeStatus, SystemNotice
from movieclaw_db.repositories import SubscriptionRepository
from movieclaw_db.repositories.library_repo import LibraryRepository
from movieclaw_media.models import MediaKind


@pytest_asyncio.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'issue1447.db'}")
    get_settings.cache_clear()
    init_db(get_settings().database_url, echo=False)
    await run_migrations()
    yield get_database()
    await dispose_db()
    get_settings.cache_clear()


async def _seed_movie_subscription(
    db,
    *,
    tmdb_id: int,
    title: str,
    info_hash: str,
    root_path: str,
    download_name: str,
    wanted_status: WantedStatus = WantedStatus.GRABBED,
    grabbed_at=None,
):
    now = grabbed_at or (utcnow() - timedelta(hours=2))
    async with db.session() as session:
        library = await LibraryRepository(session).create(
            name=f"电影库-{tmdb_id}",
            kind="movie",
            root_paths=[root_path],
        )
        item = MediaItem(
            kind="movie",
            tmdb_id=tmdb_id,
            title=title,
            original_title=title,
            year=2026,
            library_id=library.id,
        )
        rule_set = RuleSet(name=f"规则-{tmdb_id}", spec={})
        session.add_all([item, rule_set])
        await session.commit()
        await session.refresh(item)
        await session.refresh(rule_set)

        sub = Subscription(
            media_item_id=item.id,
            kind="movie",
            rule_set_id=rule_set.id,
            library_id=library.id,
        )
        session.add(sub)
        await session.commit()
        await session.refresh(sub)

        wanted = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=0,
            episode_number=0,
            status=wanted_status,
            info_hash=info_hash.lower(),
            grabbed_at=now,
            updated_at=now,
        )
        attempt = SubscriptionDownloadAttempt(
            subscription_id=sub.id,
            info_hash=info_hash.lower(),
            torrent_title=download_name,
            save_path=root_path,
            download_name=download_name,
            units=[[0, 0]],
            status=DownloadAttemptStatus.COMPLETED,
            last_progress_at=now,
            completed_at=now,
        )
        session.add_all([wanted, attempt])
        await session.commit()
        await session.refresh(wanted)
        return library.id, item.id, sub.id, wanted.id


async def _attach_cloud_primary_and_replica(
    db,
    *,
    library_id: int,
    file_id: int,
    file_path,
    verified_at,
    account_id: int | None = None,
    remote_id: str = "remote-1447",
    replica_state: str = REPLICA_VERIFIED,
) -> int:
    st = file_path.stat()
    async with db.session() as session:
        if account_id is None:
            account = DriveAccount(
                backend="fake-115",
                name="115",
                remote_user_id="u-1447",
                login_method="cookie",
                status="ok",
                credentials="{}",
            )
            session.add(account)
            await session.flush()
            account_id = account.id
            assert account_id is not None
            session.add(
                LibraryCloudFolder(
                    library_id=library_id,
                    account_id=account_id,
                    remote_dir_id="dir-root-1447",
                    display_path="/Movies",
                    local_dir=str(file_path.parent / ".movieclaw-cloud"),
                    is_primary=True,
                )
            )
        session.add(
            LibraryFileFingerprint(
                library_file_id=file_id,
                size_bytes=st.st_size,
                file_mtime_ns=st.st_mtime_ns,
                sha1="a" * 40,
            )
        )
        session.add(
            LibraryFileReplica(
                library_file_id=file_id,
                account_id=account_id,
                remote_id=remote_id,
                origin=REPLICA_ORIGIN_UPLOADED,
                state=replica_state,
                size_bytes=st.st_size,
                verified_at=verified_at,
            )
        )
        await session.commit()
        return account_id


def _completed_torrent(
    name: str,
    save_path: str,
    rel_file: str,
    size: int = 13_570_392_322,
) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        completed=True,
        completed_bytes=size,
        size_bytes=size,
        progress=1.0,
        state="completed",
        save_path=save_path,
        files=[SimpleNamespace(path=rel_file, size_bytes=size, selected=True)],
    )


async def _active_notices(db) -> list[SystemNotice]:
    async with db.session() as session:
        rows = (
            (
                await session.execute(
                    select(SystemNotice).where(SystemNotice.status == NoticeStatus.ACTIVE.value)
                )
            )
            .scalars()
            .all()
        )
        return list(rows)


# ---------------------------------------------------------------------------
# 用例 1：原地订阅下载 + TMDB 不可达 → 复用 identity_hint 直接入库并关闭工单
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_inplace_scan_reuses_subscription_identity_hint_when_tmdb_unreachable(
    db, monkeypatch, tmp_path
) -> None:
    root = tmp_path / "movies"
    entry_dir = root / "Cold.Night.2026.2160p.WEB-DL"
    entry_dir.mkdir(parents=True)
    video = entry_dir / "Cold.Night.2026.2160p.mkv"
    video.write_bytes(b"\x00" * 4096)

    info_hash = "a" * 40
    library_id, item_id, sub_id, wanted_id = await _seed_movie_subscription(
        db,
        tmdb_id=1567605,
        title="寒夜怪谈",
        info_hash=info_hash,
        root_path=str(root),
        download_name=entry_dir.name,
    )

    class _DownTmdb:
        async def search_movies(self, *_args, **_kwargs):
            raise RuntimeError("TMDB connection refused")

        async def get_movie(self, *_args, **_kwargs):
            raise RuntimeError("TMDB connection refused")

    async def _no_probe(*_args, **_kwargs):
        return None

    monkeypatch.setattr(scan_mod, "get_tmdb_client", lambda: _DownTmdb())
    monkeypatch.setattr(scan_mod, "NEW_FILE_QUIET_SECONDS", 0.0)
    monkeypatch.setattr(scan_mod, "_probe_quietly", _no_probe)

    summary = await scan_library(library_id)
    assert summary.identified == 1
    assert summary.unidentified == 0

    async with db.session() as session:
        lf = (
            await session.execute(select(LibraryFile).where(LibraryFile.file_path == str(video)))
        ).scalar_one()
        assert lf.media_item_id == item_id
        assert lf.unidentified_code is None
        assert lf.identity_source == IdentitySource.SUBSCRIPTION_GUESS

        wanted = await session.get(WantedItem, wanted_id)
        sub = await session.get(Subscription, sub_id)
        assert wanted is not None and wanted.status == WantedStatus.IMPORTED
        assert sub is not None and sub.status == SubscriptionStatus.COMPLETED


# ---------------------------------------------------------------------------
# 用例 2：try_release 在途订阅硬守卫（超 24h GATE_TIMEOUT 仍拦截）且不阻塞非订阅临时文件
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_try_release_guards_in_flight_subscription_and_allows_non_subscription_temp(
    db, monkeypatch, tmp_path
) -> None:
    root = tmp_path / "cloud_movies"
    sub_dir = root / "Cold.Night.2026"
    sub_dir.mkdir(parents=True)
    sub_video = sub_dir / "Cold.Night.2026.mkv"
    sub_video.write_bytes(b"movie-bytes-1447")

    other_dir = root / "Unknown.Home.Clip"
    other_dir.mkdir(parents=True)
    other_video = other_dir / "Unknown.Home.Clip.mkv"
    other_video.write_bytes(b"temp-bytes-1447")

    info_hash = "b" * 40
    library_id, _item_id, _sub_id, wanted_id = await _seed_movie_subscription(
        db,
        tmdb_id=1567605,
        title="寒夜怪谈",
        info_hash=info_hash,
        root_path=str(root),
        download_name=sub_dir.name,
        wanted_status=WantedStatus.GRABBED,
    )

    async with db.session() as session:
        # 订阅下载但因 TMDB 失败落在临时条目上的文件
        temp_sub_item = MediaItem(
            kind="movie",
            source="local",
            external_id="local-temp-sub",
            title="Cold Night",
            original_title="Cold Night",
            library_id=library_id,
        )
        temp_other_item = MediaItem(
            kind="movie",
            source="local",
            external_id="local-temp-other",
            title="Unknown Clip",
            original_title="Unknown Clip",
            library_id=library_id,
        )
        session.add_all([temp_sub_item, temp_other_item])
        await session.flush()

        sub_st = sub_video.stat()
        other_st = other_video.stat()
        sub_file = LibraryFile(
            library_id=library_id,
            media_item_id=temp_sub_item.id,
            season_number=0,
            episode_number=0,
            file_path=str(sub_video),
            size_bytes=sub_st.st_size,
            file_mtime_ns=sub_st.st_mtime_ns,
            probe_version=2,
            audio_streams=[],
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            local_bytes=True,
            unidentified_code=UnidentifiedCode.TMDB_UNREACHABLE,
            identity_source=IdentitySource.LOCAL,
        )
        other_file = LibraryFile(
            library_id=library_id,
            media_item_id=temp_other_item.id,
            season_number=0,
            episode_number=0,
            file_path=str(other_video),
            size_bytes=other_st.st_size,
            file_mtime_ns=other_st.st_mtime_ns,
            probe_version=2,
            audio_streams=[],
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            local_bytes=True,
            unidentified_code=UnidentifiedCode.NO_MATCH,
            identity_source=IdentitySource.LOCAL,
        )
        session.add_all([sub_file, other_file])
        await session.flush()
        assert sub_file.id is not None and other_file.id is not None
        sub_file_id = sub_file.id
        other_file_id = other_file.id

        downloader = DownloaderClient(
            name="qB-release",
            client_type=ClientType.QBITTORRENT,
            url="http://qb:8080",
            path_mappings=[{"remote": "/downloads/movies", "local": str(root)}],
        )
        session.add(downloader)
        await session.flush()

        session.add(
            DownloadFileSource(
                library_file_id=sub_file_id,
                info_hash=info_hash,
                downloader_id=downloader.id,
            )
        )
        await session.commit()

    # 故意设置 verified_at 为 48 小时前（超出 24h GATE_TIMEOUT），验证硬守卫不被超时绕过
    old_verified = utcnow() - timedelta(hours=48)
    account_id = await _attach_cloud_primary_and_replica(
        db,
        library_id=library_id,
        file_id=sub_file_id,
        file_path=sub_video,
        verified_at=old_verified,
        remote_id="remote-sub-1",
    )
    await _attach_cloud_primary_and_replica(
        db,
        library_id=library_id,
        file_id=other_file_id,
        file_path=other_video,
        verified_at=old_verified,
        account_id=account_id,
        remote_id="remote-other-1",
    )

    remote_sizes = {
        "remote-sub-1": sub_video.stat().st_size,
        "remote-other-1": other_video.stat().st_size,
    }

    async def _fake_stat(_account_id, method, **kwargs):  # noqa: ANN001
        assert method == "stat"
        rid = kwargs["remote_id"]
        return SimpleNamespace(remote_id=rid, size=remote_sizes[rid])

    async def _noop_refresh(_file_id: int) -> None:
        return None

    async def _noop_publish(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(gateway, "call", _fake_stat)
    monkeypatch.setattr(sources, "refresh_file", _noop_refresh)
    monkeypatch.setattr(release, "_publish", _noop_publish)

    # 1) GRABBED 在途订阅：即使超过 24h GATE_TIMEOUT 也拦截，不删本地文件与目录
    assert await release.try_release(sub_file_id) == "关联订阅尚未确认入库"
    assert sub_video.exists() and sub_dir.exists()

    # 2) DOWNLOADED 在途订阅：同样拦截
    async with db.session() as session:
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted is not None
        wanted.status = WantedStatus.DOWNLOADED
        await session.commit()
    assert await release.try_release(sub_file_id) == "关联订阅尚未确认入库"
    assert sub_video.exists()

    # 3) 无订阅归属的非订阅临时文件：不被永久阻塞，可正常腾空
    assert await release.try_release(other_file_id) is None
    assert not other_video.exists()

    # 4) 订阅确认入库（IMPORTED）后：解除拦截，正常腾空
    async with db.session() as session:
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted is not None
        wanted.status = WantedStatus.IMPORTED
        await session.commit()
    assert await release.try_release(sub_file_id) is None
    assert not sub_video.exists()
    async with db.session() as session:
        refreshed = await session.get(LibraryFile, sub_file_id)
        assert refreshed is not None and refreshed.local_bytes is False


# ---------------------------------------------------------------------------
# 用例 3：_verify_landing 识别已核验且主动腾空副本，不误报挂载故障与刹车
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_verify_landing_skips_mount_fault_and_brake_for_verified_released_copy(
    db, tmp_path
) -> None:
    empty_dir = tmp_path / "released_downloads"
    empty_dir.mkdir()
    info_hash = "c" * 40
    library_id, item_id, sub_id, wanted_id = await _seed_movie_subscription(
        db,
        tmdb_id=1567605,
        title="寒夜怪谈",
        info_hash=info_hash,
        root_path=str(empty_dir),
        download_name="Cold.Night.2026",
    )

    async with db.session() as session:
        downloader = DownloaderClient(
            name="qB-115",
            client_type=ClientType.QBITTORRENT,
            url="http://qb:8080",
            path_mappings=[{"remote": "/downloads/movies", "local": str(empty_dir)}],
        )
        session.add(downloader)
        await session.flush()

        account = DriveAccount(
            backend="fake-115",
            name="115",
            remote_user_id="u-verify",
            login_method="cookie",
            status="ok",
            credentials="{}",
        )
        session.add(account)
        await session.flush()

        lf = LibraryFile(
            library_id=library_id,
            media_item_id=item_id,
            season_number=0,
            episode_number=0,
            file_path=str(empty_dir / "Cold.Night.2026" / "Cold.Night.2026.mkv"),
            size_bytes=13_570_392_322,
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            local_bytes=False,
            local_released_at=utcnow() - timedelta(minutes=2),
            unidentified_code=UnidentifiedCode.TMDB_UNREACHABLE,
        )
        session.add(lf)
        await session.flush()
        assert lf.id is not None and account.id is not None and downloader.id is not None
        lf_id = lf.id
        dl_id = downloader.id

        session.add(
            DownloadFileSource(
                library_file_id=lf_id,
                info_hash=info_hash,
                downloader_id=dl_id,
            )
        )
        replica = LibraryFileReplica(
            library_file_id=lf_id,
            account_id=account.id,
            remote_id="remote-released-1",
            origin=REPLICA_ORIGIN_UPLOADED,
            state=REPLICA_VERIFIED,
            size_bytes=13_570_392_322,
            verified_at=utcnow() - timedelta(minutes=5),
        )
        session.add(replica)
        await session.commit()
        replica_id = replica.id

    status = _completed_torrent(
        "Cold.Night.2026",
        "/downloads/movies",
        "Cold.Night.2026/Cold.Night.2026.mkv",
    )

    # 1) 网盘副本已核验 + 系统主动腾空：不误报目录缺失、不触发刹车
    async with db.session() as session:
        dl = await session.get(DownloaderClient, dl_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert dl is not None and wanted is not None
        landed = await progress_mod._verify_landing(
            session,
            SubscriptionRepository(session),
            [wanted],
            info_hash,
            dl,
            status,
        )
        assert landed is False
        assert await landing_brake(session, dl_id, str(empty_dir)) is None
        activities = (
            await session.execute(
                select(SubscriptionActivity).where(
                    SubscriptionActivity.subscription_id == sub_id,
                    SubscriptionActivity.type == ActivityType.IMPORT_FAILED,
                )
            )
        ).scalars().all()
        assert activities == []
    assert await _active_notices(db) == []

    # 2) 反证：若副本并非 verified（如已 lost），则照常报目录缺失并触发刹车
    async with db.session() as session:
        rep = await session.get(LibraryFileReplica, replica_id)
        assert rep is not None
        rep.state = REPLICA_LOST
        await session.commit()

    async with db.session() as session:
        dl = await session.get(DownloaderClient, dl_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert dl is not None and wanted is not None
        await progress_mod._verify_landing(
            session,
            SubscriptionRepository(session),
            [wanted],
            info_hash,
            dl,
            status,
        )
        assert await landing_brake(session, dl_id, str(empty_dir)) is not None
    keys = {n.dedupe_key for n in await _active_notices(db)}
    assert landing_group_key(dl_id, str(empty_dir)) in keys


# ---------------------------------------------------------------------------
# 用例 4：认领/入库与退回重找消退子告警时联动收口目录级红灯与刹车（不误消同目录其余子项）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_claim_and_fulfillment_reconcile_landing_group_without_dropping_peers(
    db, monkeypatch, tmp_path
) -> None:
    empty_dir = tmp_path / "shared_movies"
    empty_dir.mkdir()
    h1 = "d" * 40
    h2 = "e" * 40

    lib1_id, item1_id, sub1_id, wanted1_id = await _seed_movie_subscription(
        db,
        tmdb_id=1567605,
        title="寒夜怪谈",
        info_hash=h1,
        root_path=str(empty_dir),
        download_name="Cold.Night.2026",
    )
    lib2_id, item2_id, sub2_id, wanted2_id = await _seed_movie_subscription(
        db,
        tmdb_id=1567606,
        title="深冬来客",
        info_hash=h2,
        root_path=str(empty_dir),
        download_name="Winter.Guest.2026",
    )

    async with db.session() as session:
        dl = DownloaderClient(
            name="qB-shared",
            client_type=ClientType.QBITTORRENT,
            url="http://qb:8080",
            path_mappings=[{"remote": "/downloads/movies", "local": str(empty_dir)}],
        )
        session.add(dl)
        await session.flush()
        assert dl.id is not None
        dl_id = dl.id

        # 两个待认领的临时库文件（仅存在于台账，代表此前已建档的临时条目）
        tmp1 = MediaItem(
            kind="movie",
            source="local",
            external_id="tmp-claim-1",
            title="Cold Night",
            original_title="Cold Night",
            library_id=lib1_id,
        )
        tmp2 = MediaItem(
            kind="movie",
            source="local",
            external_id="tmp-claim-2",
            title="Winter Guest",
            original_title="Winter Guest",
            library_id=lib2_id,
        )
        session.add_all([tmp1, tmp2])
        await session.flush()

        lf1 = LibraryFile(
            library_id=lib1_id,
            media_item_id=tmp1.id,
            season_number=0,
            episode_number=0,
            file_path=str(empty_dir / "Cold.Night.2026" / "Cold.Night.2026.mkv"),
            size_bytes=10 * 2**30,
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            local_bytes=False,
            unidentified_code=UnidentifiedCode.TMDB_UNREACHABLE,
        )
        lf2 = LibraryFile(
            library_id=lib2_id,
            media_item_id=tmp2.id,
            season_number=0,
            episode_number=0,
            file_path=str(empty_dir / "Winter.Guest.2026" / "Winter.Guest.2026.mkv"),
            size_bytes=8 * 2**30,
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            local_bytes=False,
            unidentified_code=UnidentifiedCode.TMDB_UNREACHABLE,
        )
        session.add_all([lf1, lf2])
        await session.commit()
        await session.refresh(lf1)
        await session.refresh(lf2)
        assert lf1.id is not None and lf2.id is not None
        lf1_id, lf2_id = lf1.id, lf2.id

    # 触发两个订阅的落点缺失，聚合为同一条目录级红灯并激活换源刹车
    async with db.session() as session:
        dl = await session.get(DownloaderClient, dl_id)
        w1 = await session.get(WantedItem, wanted1_id)
        w2 = await session.get(WantedItem, wanted2_id)
        assert dl is not None and w1 is not None and w2 is not None
        repo = SubscriptionRepository(session)
        await progress_mod._verify_landing(
            session,
            repo,
            [w1],
            h1,
            dl,
            _completed_torrent(
                "Cold.Night.2026",
                "/downloads/movies",
                "Cold.Night.2026/Cold.Night.2026.mkv",
                size=10 * 2**30,
            ),
        )
        await progress_mod._verify_landing(
            session,
            repo,
            [w2],
            h2,
            dl,
            _completed_torrent(
                "Winter.Guest.2026",
                "/downloads/movies",
                "Winter.Guest.2026/Winter.Guest.2026.mkv",
                size=8 * 2**30,
            ),
        )
        brake = await landing_brake(session, dl_id, str(empty_dir))
        assert brake is not None
        assert brake.payload["count"] == 2
        assert brake.payload["subscription_ids"] == sorted([sub1_id, sub2_id])

    # 打桩 claim_files 内的 TMDB 客户端（条目已落库，ensure_media_item 直接命中）
    monkeypatch.setattr(claim_mod.media_discover, "get_tmdb_client", lambda: SimpleNamespace())

    # 1) 认领 sub1：sub1 单种子告警消退，但同目录仍有 sub2 活跃告警 →
    # 目录级告警不得误消，统计刷新为 1
    async with db.session() as session:
        claimed_item, count, _displaced = await claim_mod.claim_files(
            session,
            [lf1_id],
            tmdb_id=1567605,
            target_kind=MediaKind.MOVIE,
        )
        assert claimed_item.id == item1_id and count == 1
        brake = await landing_brake(session, dl_id, str(empty_dir))
        assert brake is not None
        assert brake.payload["count"] == 1
        assert brake.payload["wasted_bytes"] == 8 * 2**30
        assert brake.payload["subscription_ids"] == [sub2_id]

    active_keys = {n.dedupe_key for n in await _active_notices(db)}
    assert f"subscription.landing:{sub1_id}:{h1}" not in active_keys
    assert f"subscription.landing:{sub2_id}:{h2}" in active_keys
    assert landing_group_key(dl_id, str(empty_dir)) in active_keys

    # 2) 认领 sub2：最后一个活跃子告警消退 → 目录级告警自动消退、换源刹车解除
    async with db.session() as session:
        claimed_item2, count2, _displaced2 = await claim_mod.claim_files(
            session,
            [lf2_id],
            tmdb_id=1567606,
            target_kind=MediaKind.MOVIE,
        )
        assert claimed_item2.id == item2_id and count2 == 1
        assert await landing_brake(session, dl_id, str(empty_dir)) is None

    assert await _active_notices(db) == []


@pytest.mark.asyncio
async def test_requeue_reconciles_parent_landing_group_and_releases_brake(db, tmp_path) -> None:
    empty_dir = tmp_path / "requeue_movies"
    empty_dir.mkdir()
    h1 = "f" * 40
    h2 = "1" * 40

    _lib1, item1_id, sub1_id, wanted1_id = await _seed_movie_subscription(
        db,
        tmdb_id=2567605,
        title="退回测试甲",
        info_hash=h1,
        root_path=str(empty_dir),
        download_name="Requeue.A.2026",
    )
    _lib2, item2_id, sub2_id, wanted2_id = await _seed_movie_subscription(
        db,
        tmdb_id=2567606,
        title="退回测试乙",
        info_hash=h2,
        root_path=str(empty_dir),
        download_name="Requeue.B.2026",
    )

    async with db.session() as session:
        dl = DownloaderClient(
            name="qB-requeue",
            client_type=ClientType.QBITTORRENT,
            url="http://qb:8080",
            path_mappings=[{"remote": "/downloads/requeue", "local": str(empty_dir)}],
        )
        session.add(dl)
        await session.commit()
        await session.refresh(dl)
        assert dl.id is not None
        dl_id = dl.id

    async with db.session() as session:
        dl = await session.get(DownloaderClient, dl_id)
        w1 = await session.get(WantedItem, wanted1_id)
        w2 = await session.get(WantedItem, wanted2_id)
        assert dl is not None and w1 is not None and w2 is not None
        repo = SubscriptionRepository(session)
        await progress_mod._verify_landing(
            session,
            repo,
            [w1],
            h1,
            dl,
            _completed_torrent(
                "Requeue.A.2026",
                "/downloads/requeue",
                "Requeue.A.2026/a.mkv",
                4 * 2**30,
            ),
        )
        await progress_mod._verify_landing(
            session,
            repo,
            [w2],
            h2,
            dl,
            _completed_torrent(
                "Requeue.B.2026",
                "/downloads/requeue",
                "Requeue.B.2026/b.mkv",
                6 * 2**30,
            ),
        )
        assert await landing_brake(session, dl_id, str(empty_dir)) is not None

    # 1) _requeue 退回 sub1：sub2 仍在，父级目录告警保留且统计刷新为 1
    async with db.session() as session:
        item1 = await session.get(MediaItem, item1_id)
        w1 = await session.get(WantedItem, wanted1_id)
        assert item1 is not None and w1 is not None
        await progress_mod._requeue(
            session,
            SubscriptionRepository(session),
            item1,
            [w1],
            h1,
            message=reference("activity.subscription.missingRequeued", count=3, units="正片"),
            reason="source_missing",
        )
        brake = await landing_brake(session, dl_id, str(empty_dir))
        assert brake is not None
        assert brake.payload["count"] == 1
        assert brake.payload["subscription_ids"] == [sub2_id]

    # 2) _requeue 退回 sub2：无剩余活跃子告警 → 目录级告警自动消退、刹车松开
    async with db.session() as session:
        item2 = await session.get(MediaItem, item2_id)
        w2 = await session.get(WantedItem, wanted2_id)
        assert item2 is not None and w2 is not None
        await progress_mod._requeue(
            session,
            SubscriptionRepository(session),
            item2,
            [w2],
            h2,
            message=reference("activity.subscription.missingRequeued", count=3, units="正片"),
            reason="source_missing",
        )
        assert await landing_brake(session, dl_id, str(empty_dir)) is None

    assert await _active_notices(db) == []


# ---------------------------------------------------------------------------
# P1-1 回归：同 hash 选择性重投旧腾空副本 & 非原地路径均不得豁免挂载故障
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_verify_landing_rejects_stale_redelivery_and_non_inplace_released_copy(
    db, tmp_path
) -> None:
    empty_dir = tmp_path / "mount_broken"
    empty_dir.mkdir()
    other_lib_dir = tmp_path / "separate_cloud_lib"
    other_lib_dir.mkdir()

    now = utcnow()
    # 1) 同 hash 选择性重投（#1433）：旧集在 3 小时前腾空，新集 1 小时前重投（grabbed_at 更晚）
    stale_hash = "2" * 40
    lib1_id, item1_id, _sub1_id, wanted1_id = await _seed_movie_subscription(
        db,
        tmdb_id=3567605,
        title="同Hash重投测试",
        info_hash=stale_hash,
        root_path=str(empty_dir),
        download_name="Pack.2026",
        grabbed_at=now - timedelta(hours=1),
    )

    # 2) 非原地监听导入：库文件位于单独云盘库路径，不在下载器落点路径之下
    non_inplace_hash = "3" * 40
    lib2_id, item2_id, _sub2_id, wanted2_id = await _seed_movie_subscription(
        db,
        tmdb_id=3567606,
        title="非原地路径测试",
        info_hash=non_inplace_hash,
        root_path=str(other_lib_dir),
        download_name="Watch.Import.2026",
        grabbed_at=now - timedelta(hours=2),
    )

    async with db.session() as session:
        dl = DownloaderClient(
            name="qB-p1-1",
            client_type=ClientType.QBITTORRENT,
            url="http://qb:8080",
            path_mappings=[{"remote": "/downloads/tv", "local": str(empty_dir)}],
        )
        account = DriveAccount(
            backend="fake-115",
            name="115-p1-1",
            remote_user_id="u-p1-1",
            login_method="cookie",
            status="ok",
            credentials="{}",
        )
        session.add_all([dl, account])
        await session.flush()
        assert dl.id is not None and account.id is not None
        dl_id = dl.id

        # 场景 1：路径在原地落点内，但 local_released_at 早于新工单 grabbed_at
        lf_stale = LibraryFile(
            library_id=lib1_id,
            media_item_id=item1_id,
            season_number=0,
            episode_number=0,
            file_path=str(empty_dir / "Pack.2026" / "E01.mkv"),
            size_bytes=2 * 2**30,
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            local_bytes=False,
            local_released_at=now - timedelta(hours=3),
        )
        # 场景 2：local_released_at 晚于 grabbed_at，但路径不在下载器落点之下（非原地）
        lf_other = LibraryFile(
            library_id=lib2_id,
            media_item_id=item2_id,
            season_number=0,
            episode_number=0,
            file_path=str(other_lib_dir / "Watch Import (2026)" / "Watch Import.mkv"),
            size_bytes=3 * 2**30,
            source=FileSource.IMPORTED,
            state=FileState.IN_PLACE,
            local_bytes=False,
            local_released_at=now - timedelta(minutes=30),
        )
        session.add_all([lf_stale, lf_other])
        await session.flush()
        assert lf_stale.id is not None and lf_other.id is not None

        session.add_all(
            [
                DownloadFileSource(
                    library_file_id=lf_stale.id,
                    info_hash=stale_hash,
                    downloader_id=dl_id,
                ),
                DownloadFileSource(
                    library_file_id=lf_other.id,
                    info_hash=non_inplace_hash,
                    downloader_id=dl_id,
                ),
                LibraryFileReplica(
                    library_file_id=lf_stale.id,
                    account_id=account.id,
                    remote_id="remote-stale-1",
                    origin=REPLICA_ORIGIN_UPLOADED,
                    state=REPLICA_VERIFIED,
                    size_bytes=2 * 2**30,
                    verified_at=now - timedelta(hours=4),
                ),
                LibraryFileReplica(
                    library_file_id=lf_other.id,
                    account_id=account.id,
                    remote_id="remote-other-2",
                    origin=REPLICA_ORIGIN_UPLOADED,
                    state=REPLICA_VERIFIED,
                    size_bytes=3 * 2**30,
                    verified_at=now - timedelta(hours=1),
                ),
            ]
        )
        await session.commit()

    # 场景 1 必须照常报挂载故障并刹车（旧集腾空不得豁免新集）
    async with db.session() as session:
        dl = await session.get(DownloaderClient, dl_id)
        w1 = await session.get(WantedItem, wanted1_id)
        assert dl is not None and w1 is not None
        await progress_mod._verify_landing(
            session,
            SubscriptionRepository(session),
            [w1],
            stale_hash,
            dl,
            _completed_torrent("Pack.2026", "/downloads/tv", "Pack.2026/E02.mkv", 2 * 2**30),
        )
        brake = await landing_brake(session, dl_id, str(empty_dir))
        assert brake is not None
        assert brake.payload["count"] == 1

    # 场景 2 同样不得豁免（非原地库文件腾空与下载目录挂载故障无关）
    async with db.session() as session:
        dl = await session.get(DownloaderClient, dl_id)
        w2 = await session.get(WantedItem, wanted2_id)
        assert dl is not None and w2 is not None
        await progress_mod._verify_landing(
            session,
            SubscriptionRepository(session),
            [w2],
            non_inplace_hash,
            dl,
            _completed_torrent(
                "Watch.Import.2026",
                "/downloads/tv",
                "Watch.Import.2026/movie.mkv",
                3 * 2**30,
            ),
        )
        brake = await landing_brake(session, dl_id, str(empty_dir))
        assert brake is not None
        assert brake.payload["count"] == 2


# ---------------------------------------------------------------------------
# P1-2 回归：candidates 排除在途阻塞避免队头饥饿 + 非原地已关单不阻塞 + in_scope=False 不阻塞
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_candidates_prevents_hol_blocking_and_narrows_guard(
    db, monkeypatch, tmp_path
) -> None:
    root = tmp_path / "cloud_hol"
    root.mkdir()
    now = utcnow()
    pack_hash = "4" * 40
    out_of_scope_hash = "5" * 40

    async with db.session() as session:
        library = await LibraryRepository(session).create(
            name="剧集云盘库",
            kind="tv",
            root_paths=[str(root)],
        )
        library.detect_media_segments = False
        session.add(library)
        item = MediaItem(
            kind="tv",
            tmdb_id=4567605,
            title="长篇大剧",
            original_title="Long Show",
            library_id=library.id,
        )
        rule_set = RuleSet(name="规则-hol", spec={})
        dl = DownloaderClient(
            name="qB-hol",
            client_type=ClientType.QBITTORRENT,
            url="http://qb:8080",
            path_mappings=[{"remote": "/downloads/tv", "local": str(root)}],
        )
        account = DriveAccount(
            backend="fake-115",
            name="115-hol",
            remote_user_id="u-hol",
            login_method="cookie",
            status="ok",
            credentials="{}",
        )
        session.add_all([item, rule_set, dl, account])
        await session.flush()
        assert library.id is not None and item.id is not None
        assert rule_set.id is not None and dl.id is not None and account.id is not None

        session.add(
            LibraryCloudFolder(
                library_id=library.id,
                account_id=account.id,
                remote_dir_id="dir-hol",
                display_path="/TV",
                local_dir=str(root / ".movieclaw-cloud"),
                is_primary=True,
            )
        )
        sub = Subscription(
            media_item_id=item.id,
            kind="tv",
            rule_set_id=rule_set.id,
            library_id=library.id,
        )
        session.add(sub)
        await session.flush()
        assert sub.id is not None

        # 同种子季包：S01E01 已入库关单，S01E02 仍在途 GRABBED；
        # 另有一条出域（in_scope=False）的 GRABBED
        session.add_all(
            [
                WantedItem(
                    subscription_id=sub.id,
                    media_item_id=item.id,
                    season_number=1,
                    episode_number=1,
                    status=WantedStatus.IMPORTED,
                    info_hash=pack_hash,
                    in_scope=True,
                ),
                WantedItem(
                    subscription_id=sub.id,
                    media_item_id=item.id,
                    season_number=1,
                    episode_number=2,
                    status=WantedStatus.GRABBED,
                    info_hash=pack_hash,
                    in_scope=True,
                ),
                WantedItem(
                    subscription_id=sub.id,
                    media_item_id=item.id,
                    season_number=2,
                    episode_number=1,
                    status=WantedStatus.GRABBED,
                    info_hash=out_of_scope_hash,
                    in_scope=False,
                ),
            ]
        )

        # 5 个最老的原地下载（SCANNED）文件：均挂 pack_hash（有 S01E02 在途），
        # 理应被阻塞且不得占 SWEEP_BATCH
        blocked_ids: list[int] = []
        for idx in range(5):
            f = root / f"blocked_{idx}.mkv"
            f.write_bytes(b"blocked")
            st = f.stat()
            lf = LibraryFile(
                library_id=library.id,
                media_item_id=item.id,
                season_number=1,
                episode_number=10 + idx,
                file_path=str(f),
                size_bytes=st.st_size,
                file_mtime_ns=st.st_mtime_ns,
                probe_version=2,
                audio_streams=[],
                source=FileSource.SCANNED,
                state=FileState.IN_PLACE,
                local_bytes=True,
            )
            session.add(lf)
            await session.flush()
            assert lf.id is not None
            blocked_ids.append(lf.id)
            session.add_all(
                [
                    DownloadFileSource(
                        library_file_id=lf.id, info_hash=pack_hash, downloader_id=dl.id
                    ),
                    LibraryFileFingerprint(
                        library_file_id=lf.id,
                        size_bytes=st.st_size,
                        file_mtime_ns=st.st_mtime_ns,
                        sha1="a" * 40,
                    ),
                    LibraryFileReplica(
                        library_file_id=lf.id,
                        account_id=account.id,
                        remote_id=f"remote-blocked-{idx}",
                        origin=REPLICA_ORIGIN_UPLOADED,
                        state=REPLICA_VERIFIED,
                        size_bytes=st.st_size,
                        verified_at=now - timedelta(hours=100 - idx),
                    ),
                ]
            )

        # 较新的 2 个应放行文件：
        # (a) 非原地监听导入（IMPORTED）的 S01E01，自身单元已关单，不被同包 S01E02 阻塞
        imported_file = root / "Show - S01E01.mkv"
        imported_file.write_bytes(b"imported-ep1")
        st_imp = imported_file.stat()
        lf_imported = LibraryFile(
            library_id=library.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=1,
            file_path=str(imported_file),
            size_bytes=st_imp.st_size,
            file_mtime_ns=st_imp.st_mtime_ns,
            probe_version=2,
            audio_streams=[],
            source=FileSource.IMPORTED,
            state=FileState.IN_PLACE,
            local_bytes=True,
        )
        # (b) 原地下载但工单已出域（in_scope=False）的文件，不应阻塞腾空
        oos_file = root / "Show - S02E01.mkv"
        oos_file.write_bytes(b"out-of-scope")
        st_oos = oos_file.stat()
        lf_oos = LibraryFile(
            library_id=library.id,
            media_item_id=item.id,
            season_number=2,
            episode_number=1,
            file_path=str(oos_file),
            size_bytes=st_oos.st_size,
            file_mtime_ns=st_oos.st_mtime_ns,
            probe_version=2,
            audio_streams=[],
            source=FileSource.SCANNED,
            state=FileState.IN_PLACE,
            local_bytes=True,
        )
        session.add_all([lf_imported, lf_oos])
        await session.flush()
        assert lf_imported.id is not None and lf_oos.id is not None
        imported_id, oos_id = lf_imported.id, lf_oos.id

        session.add_all(
            [
                DownloadFileSource(
                    library_file_id=imported_id, info_hash=pack_hash, downloader_id=dl.id
                ),
                LibraryFileFingerprint(
                    library_file_id=imported_id,
                    size_bytes=st_imp.st_size,
                    file_mtime_ns=st_imp.st_mtime_ns,
                    sha1="b" * 40,
                ),
                LibraryFileReplica(
                    library_file_id=imported_id,
                    account_id=account.id,
                    remote_id="remote-imported-1",
                    origin=REPLICA_ORIGIN_UPLOADED,
                    state=REPLICA_VERIFIED,
                    size_bytes=st_imp.st_size,
                    verified_at=now - timedelta(hours=2),
                ),
                DownloadFileSource(
                    library_file_id=oos_id, info_hash=out_of_scope_hash, downloader_id=dl.id
                ),
                LibraryFileFingerprint(
                    library_file_id=oos_id,
                    size_bytes=st_oos.st_size,
                    file_mtime_ns=st_oos.st_mtime_ns,
                    sha1="c" * 40,
                ),
                LibraryFileReplica(
                    library_file_id=oos_id,
                    account_id=account.id,
                    remote_id="remote-oos-1",
                    origin=REPLICA_ORIGIN_UPLOADED,
                    state=REPLICA_VERIFIED,
                    size_bytes=st_oos.st_size,
                    verified_at=now - timedelta(hours=1),
                ),
            ]
        )
        await session.commit()

    # 将 SWEEP_BATCH 压小为 2（小于 5 个阻塞文件），验证分页跳过全部阻塞项不发生队头饥饿
    monkeypatch.setattr(release, "SWEEP_BATCH", 2)
    picked = await release.candidates(limit=2)
    assert picked == [imported_id, oos_id]
    assert not set(picked).intersection(blocked_ids)

    sizes = {
        "remote-imported-1": imported_file.stat().st_size,
        "remote-oos-1": oos_file.stat().st_size,
    }

    async def _fake_stat(_account_id, method, **kwargs):  # noqa: ANN001
        assert method == "stat"
        rid = kwargs["remote_id"]
        return SimpleNamespace(remote_id=rid, size=sizes[rid])

    async def _noop_refresh(_file_id: int) -> None:
        return None

    async def _noop_publish(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(gateway, "call", _fake_stat)
    monkeypatch.setattr(sources, "refresh_file", _noop_refresh)
    monkeypatch.setattr(release, "_publish", _noop_publish)

    assert await release.try_release(blocked_ids[0]) == "关联订阅尚未确认入库"
    assert await release.try_release(imported_id) is None
    assert not imported_file.exists()
    assert await release.try_release(oos_id) is None
    assert not oos_file.exists()


# ---------------------------------------------------------------------------
# P2-1 回归：减季调整与永久删除订阅消退最后一条子告警后同步消退父级目录告警
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_season_reduction_and_delete_reconcile_parent_landing_group(db, tmp_path) -> None:
    empty_dir = tmp_path / "season_reduce"
    empty_dir.mkdir()
    now = utcnow()
    s2_hash = "6" * 40
    del_hash = "7" * 40

    async with db.session() as session:
        library = await LibraryRepository(session).create(
            name="剧集库-减季",
            kind="tv",
            root_paths=[str(empty_dir)],
        )
        rule_set = RuleSet(name="规则-减季", spec={})
        dl = DownloaderClient(
            name="qB-season",
            client_type=ClientType.QBITTORRENT,
            url="http://qb:8080",
            path_mappings=[{"remote": "/downloads/tv", "local": str(empty_dir)}],
        )
        item = MediaItem(
            kind="tv",
            tmdb_id=5567605,
            title="减季测试剧",
            original_title="Season Show",
            library_id=library.id,
        )
        session.add_all([rule_set, dl, item])
        await session.flush()
        assert library.id is not None and rule_set.id is not None
        assert dl.id is not None and item.id is not None
        dl_id = dl.id

        session.add_all(
            [
                MediaSeason(media_item_id=item.id, season_number=1, episode_count=1),
                MediaSeason(media_item_id=item.id, season_number=2, episode_count=1),
                MediaEpisode(
                    media_item_id=item.id,
                    season_number=1,
                    episode_number=1,
                    air_date=date(2025, 1, 1),
                ),
                MediaEpisode(
                    media_item_id=item.id,
                    season_number=2,
                    episode_number=1,
                    air_date=date(2025, 6, 1),
                ),
            ]
        )
        sub = Subscription(
            media_item_id=item.id,
            kind="tv",
            rule_set_id=rule_set.id,
            library_id=library.id,
            selected_seasons=[1, 2],
            follow_future=False,
        )
        session.add(sub)
        await session.flush()
        assert sub.id is not None
        sub_id = sub.id

        w_s1 = WantedItem(
            subscription_id=sub_id,
            media_item_id=item.id,
            season_number=1,
            episode_number=1,
            status=WantedStatus.IMPORTED,
            in_scope=True,
        )
        w_s2 = WantedItem(
            subscription_id=sub_id,
            media_item_id=item.id,
            season_number=2,
            episode_number=1,
            status=WantedStatus.GRABBED,
            info_hash=s2_hash,
            in_scope=True,
            grabbed_at=now - timedelta(hours=2),
            updated_at=now - timedelta(hours=2),
        )
        attempt_s2 = SubscriptionDownloadAttempt(
            subscription_id=sub_id,
            info_hash=s2_hash,
            torrent_title="Season.Show.S02E01",
            save_path=str(empty_dir),
            download_name="Season.Show.S02E01",
            units=[[2, 1]],
            status=DownloadAttemptStatus.COMPLETED,
            last_progress_at=now - timedelta(hours=2),
            completed_at=now - timedelta(hours=2),
        )
        session.add_all([w_s1, w_s2, attempt_s2])
        await session.commit()
        await session.refresh(w_s2)

        # 触发 S02E01 的落点缺失 → 产生单种子 + 目录级告警并激活刹车
        await progress_mod._verify_landing(
            session,
            SubscriptionRepository(session),
            [w_s2],
            s2_hash,
            dl,
            _completed_torrent("Season.Show.S02E01", "/downloads/tv", "Season.Show.S02E01/e1.mkv"),
        )
        assert await landing_brake(session, dl_id, str(empty_dir)) is not None

    # 1) 减季为只追第 1 季：S02 出域、子告警消退，父级目录告警与刹车随之消退
    async with db.session() as session:
        service = SubscriptionService(session, MediaLibraryService(session, SimpleNamespace()))
        await service.update(sub_id, selected_seasons=[1], follow_future=False)
        assert await landing_brake(session, dl_id, str(empty_dir)) is None
    assert await _active_notices(db) == []

    # 2) 永久删除订阅：同样消退单种子与父级目录告警
    _lib_d, _item_d, sub_del_id, wanted_del_id = await _seed_movie_subscription(
        db,
        tmdb_id=5567606,
        title="删订阅测试",
        info_hash=del_hash,
        root_path=str(empty_dir),
        download_name="Del.Movie.2026",
    )
    async with db.session() as session:
        dl = await session.get(DownloaderClient, dl_id)
        w_del = await session.get(WantedItem, wanted_del_id)
        assert dl is not None and w_del is not None
        await progress_mod._verify_landing(
            session,
            SubscriptionRepository(session),
            [w_del],
            del_hash,
            dl,
            _completed_torrent("Del.Movie.2026", "/downloads/tv", "Del.Movie.2026/m.mkv"),
        )
        assert await landing_brake(session, dl_id, str(empty_dir)) is not None

    async with db.session() as session:
        service = SubscriptionService(session, MediaLibraryService(session, SimpleNamespace()))
        await service.delete_permanently(sub_del_id)
        assert await landing_brake(session, dl_id, str(empty_dir)) is None
    assert await _active_notices(db) == []


# ---------------------------------------------------------------------------
# P2-3 / 跨库类型边界：跨类型 identity_hint 不得误认领到不同类型媒体库
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_inplace_scan_ignores_cross_kind_identity_hint(db, monkeypatch, tmp_path) -> None:
    root = tmp_path / "wrong_kind_movies"
    entry_dir = root / "Misplaced.Show.2026"
    entry_dir.mkdir(parents=True)
    video = entry_dir / "Misplaced.Show.2026.mkv"
    video.write_bytes(b"\x00" * 2048)

    cross_hash = "8" * 40
    async with db.session() as session:
        movie_lib = await LibraryRepository(session).create(
            name="电影库-跨类型",
            kind="movie",
            root_paths=[str(root)],
        )
        tv_item = MediaItem(
            kind="tv",
            tmdb_id=6567605,
            title="误投剧集",
            original_title="Misplaced Show",
        )
        rule_set = RuleSet(name="规则-跨类型", spec={})
        session.add_all([tv_item, rule_set])
        await session.flush()
        assert movie_lib.id is not None and tv_item.id is not None and rule_set.id is not None
        movie_lib_id, tv_item_id = movie_lib.id, tv_item.id

        sub = Subscription(
            media_item_id=tv_item_id,
            kind="tv",
            rule_set_id=rule_set.id,
        )
        session.add(sub)
        await session.flush()
        assert sub.id is not None

        session.add_all(
            [
                WantedItem(
                    subscription_id=sub.id,
                    media_item_id=tv_item_id,
                    season_number=1,
                    episode_number=1,
                    status=WantedStatus.GRABBED,
                    info_hash=cross_hash,
                ),
                SubscriptionDownloadAttempt(
                    subscription_id=sub.id,
                    info_hash=cross_hash,
                    torrent_title=entry_dir.name,
                    save_path=str(root),
                    download_name=entry_dir.name,
                    units=[[1, 1]],
                    status=DownloadAttemptStatus.COMPLETED,
                    last_progress_at=utcnow(),
                ),
            ]
        )
        await session.commit()

    class _DownTmdb:
        async def search_movies(self, *_args, **_kwargs):
            raise RuntimeError("TMDB unreachable")

        async def get_movie(self, *_args, **_kwargs):
            raise RuntimeError("TMDB unreachable")

    async def _no_probe(*_args, **_kwargs):
        return None

    monkeypatch.setattr(scan_mod, "get_tmdb_client", lambda: _DownTmdb())
    monkeypatch.setattr(scan_mod, "NEW_FILE_QUIET_SECONDS", 0.0)
    monkeypatch.setattr(scan_mod, "_probe_quietly", _no_probe)

    summary = await scan_library(movie_lib_id)
    assert summary.identified == 0
    assert summary.unidentified == 1

    async with db.session() as session:
        lf = (
            await session.execute(select(LibraryFile).where(LibraryFile.file_path == str(video)))
        ).scalar_one()
        assert lf.media_item_id != tv_item_id
        assert lf.unidentified_code == UnidentifiedCode.TMDB_UNREACHABLE
