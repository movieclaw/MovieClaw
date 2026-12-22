"""媒体库文件的来源种子（docs/design/plugin-phase2a.md §5.1）。

- 原地下载由扫描入账：按下载记录的「保存目录/内容名」反查下载器任务；
- 再次扫描同一路径（缺失回归、识别重试）不把入库时记下的来源抹掉；
- 迁移回填：旧行按同一条目、同站点同种子编号的订阅下载记录补齐。
入库（监听导入）写来源的测试在 test_library_ingest.py。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest_asyncio
from alembic import command
from sqlmodel import select

import movieclaw_api.services.library.scan as scan_mod
from movieclaw_api.core.config import get_settings
from movieclaw_api.services import acquisition_ingest
from movieclaw_api.services.acquisition_bridge import Acquisition
from movieclaw_db.engine import dispose_db, get_database, init_db
from movieclaw_db.migrations import _build_config, run_migrations
from movieclaw_db.models import (
    DownloaderClient,
    DownloadFileSource,
    FileSource,
    LibraryFile,
    ManualDownloadIntent,
    MediaItem,
    RuleSet,
    Subscription,
    SubscriptionDownloadAttempt,
    utcnow,
)
from movieclaw_db.repositories.library_file_repo import LibraryFileRepository
from movieclaw_db.repositories.library_repo import LibraryRepository
from movieclaw_matcher.seasons import SNAPSHOT_KEY, normalize_unit


@pytest_asyncio.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'provenance.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    get_settings.cache_clear()
    init_db(get_settings().database_url, echo=False)
    await run_migrations()
    monkeypatch.setattr(scan_mod, "NEW_FILE_QUIET_SECONDS", 0)
    yield get_database()
    await dispose_db()
    get_settings.cache_clear()


async def _seed_sources(db, root: Path) -> None:
    """一部剧：订阅把季包原地下到库根下；另有一个手动下载的单文件种子。"""
    async with db.session() as session:
        downloader = DownloaderClient(
            name="qb", client_type="qbittorrent", url="http://qb", is_default=True
        )
        item = MediaItem(kind="tv", tmdb_id=1, title="测试剧集", original_title="Test Show")
        movie = MediaItem(kind="movie", tmdb_id=2, title="测试电影", original_title="Test Movie")
        session.add_all([downloader, item, movie])
        await session.flush()
        rule_set = RuleSet(name="默认", spec={})
        session.add(rule_set)
        await session.flush()
        sub = Subscription(media_item_id=item.id, kind="tv", rule_set_id=rule_set.id)
        session.add(sub)
        await session.flush()
        library = await LibraryRepository(session).create(
            name="剧集库", kind="tv", root_paths=[str(root)]
        )
        session.add_all(
            [
                # 同一个内容根的单一季包种子（无多 hash 歧义，不依赖下载器即可归属）
                SubscriptionDownloadAttempt(
                    subscription_id=sub.id,
                    downloader_id=downloader.id,
                    info_hash="PACKHASH",
                    save_path=str(root) + "/",
                    download_name="Test.Show.S01.1080p",
                    last_progress_at=utcnow(),
                ),
                ManualDownloadIntent(
                    info_hash="moviehash",
                    media_item_id=movie.id,
                    library_id=library.id,
                    downloader_id=downloader.id,
                    save_path=str(root),
                    download_name="Test.Movie.2024.mkv",
                ),
            ]
        )
        await session.commit()


async def test_download_roots_map_pack_folders_and_single_files(db, tmp_path) -> None:
    root = tmp_path / "media" / "tv"
    await _seed_sources(db, root)
    async with db.session() as session:
        roots = await Acquisition().download_roots(session)
    pack = root / "Test.Show.S01.1080p"
    assert scan_mod._download_for(pack / "Season 1" / "E01.mkv", roots) == (
        "packhash",
        1,
        None,
    )
    assert scan_mod._download_for(root / "Test.Movie.2024.mkv", roots) == ("moviehash", 1)
    assert scan_mod._download_for(root / "Other" / "E01.mkv", roots) is None
    assert scan_mod._download_for(root / "Test.Show.S01.1080p.extra", roots) is None


async def test_download_root_and_ingest_delivery_keep_frozen_episode_mapping(db, tmp_path) -> None:
    root = tmp_path / "media" / "tv"
    await _seed_sources(db, root)
    frozen = [
        {"absolute": True, "season": 1, "start": 1, "end": 2},
        {"absolute": True, "season": 2, "start": 3, "end": 4},
        {"absolute": True, "season": 3, "start": 5, "end": 6},
    ]
    refreshed = [
        {"absolute": True, "season": 1, "start": 1, "end": 2},
        {"absolute": True, "season": 2, "start": 3, "end": 6},
    ]
    async with db.session() as session:
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "PACKHASH"
                )
            )
        ).scalar_one()
        attempt.info_hash = "packhash"
        attempt.site_id = "test"
        attempt.torrent_id = "1"
        attempt.submission = {SNAPSHOT_KEY: frozen}
        await session.commit()

        roots = await Acquisition().download_roots(session)
        token = scan_mod._download_for(root / "Test.Show.S01.1080p" / "S01E05.mkv", roots)
        scan_mapping = Acquisition().season_mapping(token, refreshed)

        async def file_writers():
            return {"S01E05.mkv": frozenset({"packhash"})}

        delivery = await acquisition_ingest.entry_delivery(
            session,
            ["packhash"],
            None,
            item_title="测试剧集",
            strategy="hardlink",
            file_writers=file_writers,
        )
        ingest_mapping = delivery.season_mapping("S01E05.mkv", refreshed)

    assert normalize_unit(scan_mapping, 1, 5).unit == (3, 5)
    assert normalize_unit(ingest_mapping, 1, 5).unit == (3, 5)


async def test_scan_records_source_torrent_of_inplace_downloads(db, tmp_path) -> None:
    root = tmp_path / "media" / "tv"
    pack = root / "Test.Show.S01.1080p"
    pack.mkdir(parents=True)
    (pack / "Test.Show.S01E01.1080p.mkv").write_bytes(b"e1")
    stranger = root / "Unrelated.Show.S01E01.mkv"
    stranger.write_bytes(b"x")
    await _seed_sources(db, root)
    async with db.session() as session:
        library = (await LibraryRepository(session).list_all())[0]
    await scan_mod.scan_library(library.id)

    async with db.session() as session:
        rows = {
            Path(r.file_path).name: r
            for r in (await session.execute(select(LibraryFile))).scalars()
        }
    assert rows["Test.Show.S01E01.1080p.mkv"].info_hash == "packhash"
    assert rows["Test.Show.S01E01.1080p.mkv"].downloader_id == 1
    assert rows["Unrelated.Show.S01E01.mkv"].info_hash is None
    # 种子关联归下载领域（library-boundary.md §5）：扫描同时记一份，不知道来源的不记
    async with db.session() as session:
        sources = {
            s.library_file_id: s
            for s in (await session.execute(select(DownloadFileSource))).scalars()
        }
    pack_row = rows["Test.Show.S01E01.1080p.mkv"]
    assert sources[pack_row.id].info_hash == "packhash"
    assert sources[pack_row.id].downloader_id == 1
    assert rows["Unrelated.Show.S01E01.mkv"].id not in sources


async def test_scan_without_acquisition_records_no_source(db, tmp_path, monkeypatch) -> None:
    """没有获取领域（纯本地库）：扫描照常入账，只是不知道来源、不记来源。"""
    from movieclaw_api.services.library import acquisition

    monkeypatch.setattr(acquisition, "_bound", None)
    root = tmp_path / "media" / "tv"
    pack = root / "Test.Show.S01.1080p"
    pack.mkdir(parents=True)
    (pack / "Test.Show.S01E01.1080p.mkv").write_bytes(b"e1")
    await _seed_sources(db, root)
    async with db.session() as session:
        library = (await LibraryRepository(session).list_all())[0]
    await scan_mod.scan_library(library.id)

    async with db.session() as session:
        [row] = (await session.execute(select(LibraryFile))).scalars().all()
        assert row.info_hash is None
        assert (await session.execute(select(DownloadFileSource))).first() is None


async def test_rescan_does_not_erase_recorded_source(db, tmp_path) -> None:
    root = tmp_path / "media" / "tv"
    root.mkdir(parents=True)
    async with db.session() as session:
        library = await LibraryRepository(session).create(
            name="剧集库", kind="tv", root_paths=[str(root)]
        )
        repo = LibraryFileRepository(session)
        path = str(root / "a.mkv")
        await repo.upsert_by_path(
            LibraryFile(
                library_id=library.id,
                file_path=path,
                size_bytes=1,
                source=FileSource.IMPORTED,
                info_hash="importedhash",
            )
        )
        # 识别重试 / 缺失回归走扫描：不知道来源，不能把已记下的抹掉
        await repo.upsert_by_path(
            LibraryFile(
                library_id=library.id, file_path=path, size_bytes=1, source=FileSource.SCANNED
            )
        )
        assert (await repo.get_by_path(path)).info_hash == "importedhash"
        # 同一路径被新版本覆盖（入库知道新来源）：更新
        await repo.upsert_by_path(
            LibraryFile(
                library_id=library.id,
                file_path=path,
                size_bytes=2,
                source=FileSource.IMPORTED,
                info_hash="newhash",
            )
        )
        assert (await repo.get_by_path(path)).info_hash == "newhash"


# ---------------------------------------------------------------------- 迁移回填
_BEFORE = "b3f1c7a9e2d4"


def _insert(conn: sqlite3.Connection, table: str, **values: object) -> int:
    """按表结构补齐 NOT NULL 且无默认值的列，只为造一行能插进去的旧数据。"""
    filler = {"INTEGER": 0, "BOOLEAN": 0, "FLOAT": 0.0, "DATETIME": "2026-01-01 00:00:00"}
    for _cid, name, col_type, notnull, default, pk in conn.execute(f"PRAGMA table_info({table})"):
        if name in values or pk or not notnull or default is not None:
            continue
        upper = (col_type or "").upper()
        if upper == "JSON":
            values[name] = "[]"
        else:
            values[name] = next((v for k, v in filler.items() if k in upper), "x")
    cols = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    return conn.execute(
        f"INSERT INTO {table} ({cols}) VALUES ({marks})", list(values.values())
    ).lastrowid


def test_migration_backfills_source_torrent_from_attempts(tmp_path, monkeypatch) -> None:
    database = tmp_path / "backfill.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{database}")
    get_settings.cache_clear()
    config = _build_config()
    command.upgrade(config, _BEFORE)

    with sqlite3.connect(database) as conn:
        downloader = _insert(conn, "downloader_client", name="qb")
        item = _insert(
            conn,
            "media_item",
            kind="tv",
            source="tmdb",
            tmdb_id=1,
            external_id="1",
            title="甲",
            original_title="A",
        )
        other = _insert(
            conn,
            "media_item",
            kind="tv",
            source="tmdb",
            tmdb_id=2,
            external_id="2",
            title="乙",
            original_title="B",
        )
        library = _insert(conn, "library", name="剧集库", root_paths="[]")
        rules = _insert(conn, "rule_set", name="默认", spec="{}")
        sub = _insert(conn, "subscription", media_item_id=item, kind="tv", rule_set_id=rules)
        other_sub = _insert(conn, "subscription", media_item_id=other, kind="tv", rule_set_id=rules)
        for sub_id, info_hash in ((sub, "OLD"), (sub, "NEW"), (other_sub, "WRONG")):
            _insert(
                conn,
                "subscription_download_attempt",
                subscription_id=sub_id,
                downloader_id=downloader,
                info_hash=info_hash,
                site_id="ssd",
                torrent_id="t1",
                units="[]",
            )
        matched = _insert(
            conn,
            "library_file",
            library_id=library,
            media_item_id=item,
            file_path="/m/a.mkv",
            site_id="ssd",
            torrent_id="t1",
            source="imported",
        )
        scanned = _insert(
            conn,
            "library_file",
            library_id=library,
            media_item_id=item,
            file_path="/m/b.mkv",
            source="scanned",
        )
        _insert(
            conn, "manual_download_intent", info_hash="m", media_item_id=item, library_id=library
        )

    command.upgrade(config, "head")
    with sqlite3.connect(database) as conn:
        rows = dict(
            (r[0], (r[1], r[2]))
            for r in conn.execute("SELECT id, info_hash, downloader_id FROM library_file")
        )
        owners = [r[0] for r in conn.execute("SELECT owner FROM manual_download_intent")]
    # 同一条目、同站点同种子编号的最近一次投递；别的条目的同号投递不算
    assert rows[matched] == ("new", downloader)
    assert rows[scanned] == (None, None)
    assert owners == ["manual"]
    get_settings.cache_clear()


async def test_scan_commits_the_source_right_away(db, tmp_path, monkeypatch) -> None:
    """来源记录当场提交，不靠扫描后段顺带提交：没有 ffprobe 时补探整段跳过，
    之前就这样把最后一个文件的来源丢了（CI 上复现）。"""
    from movieclaw_api.services import media_probe

    monkeypatch.setattr(media_probe, "ffprobe_available", lambda: False)
    root = tmp_path / "media" / "tv"
    pack = root / "Test.Show.S01.1080p"
    pack.mkdir(parents=True)
    (pack / "Test.Show.S01E01.1080p.mkv").write_bytes(b"e1")
    await _seed_sources(db, root)
    async with db.session() as session:
        library = (await LibraryRepository(session).list_all())[0]
    await scan_mod.scan_library(library.id)

    async with db.session() as session:
        [row] = (await session.execute(select(LibraryFile))).scalars()
        [source] = (await session.execute(select(DownloadFileSource))).scalars()
    assert source.library_file_id == row.id and source.info_hash == "packhash"


async def _seed_shared_folder_episodes(db, root: Path) -> tuple[int, int]:
    """逐集单集种子共用同一个「保存目录/下载名」（issue #1422）。"""
    async with db.session() as session:
        downloader = DownloaderClient(
            name="qb", client_type="qbittorrent", url="http://qb", is_default=True
        )
        item = MediaItem(kind="tv", tmdb_id=1422, title="示范剧集", original_title="Demo Show")
        session.add_all([downloader, item])
        await session.flush()
        rule_set = RuleSet(name="默认", spec={})
        session.add(rule_set)
        await session.flush()
        sub = Subscription(media_item_id=item.id, kind="tv", rule_set_id=rule_set.id)
        session.add(sub)
        await session.flush()
        library = await LibraryRepository(session).create(
            name="剧集库", kind="tv", root_paths=[str(root)]
        )
        shared_name = "Demo.Show.S01.2026.1080p-TEST"
        for ep, info_hash in ((1, "E01HASH"), (2, "E02HASH"), (3, "E03HASH")):
            session.add(
                SubscriptionDownloadAttempt(
                    subscription_id=sub.id,
                    downloader_id=downloader.id,
                    info_hash=info_hash,
                    save_path=str(root),
                    download_name=shared_name,
                    units=[[1, ep]],
                    submission={"ep": ep},
                    last_progress_at=utcnow(),
                )
            )
        await session.commit()
        assert library.id is not None and downloader.id is not None
        return library.id, downloader.id


async def test_download_roots_disambiguates_same_folder_episode_torrents_by_task_files(
    db, tmp_path, monkeypatch
) -> None:
    """同名目录的多颗单集种子按下载器文件清单逐文件定 hash，不塌缩成同一颗（issue #1422）。"""
    from movieclaw_api.services.library.acquisition import TaskFile, TaskFiles
    from movieclaw_downloader.models import TorrentBrief

    root = tmp_path / "media" / "tv"
    shared = root / "Demo.Show.S01.2026.1080p-TEST"
    _lib_id, dl_id = await _seed_shared_folder_episodes(db, root)

    files_by_hash = {
        "e01hash": TaskFiles(
            info_hash="e01hash",
            completed=True,
            files=(
                TaskFile(
                    source=shared / "Demo.Show.S01E01.1080p.mkv",
                    selected=True,
                    size_bytes=100,
                    completed=True,
                ),
                # 未勾选的文件不能认领归属
                TaskFile(
                    source=shared / "Demo.Show.S01E02.1080p.mkv",
                    selected=False,
                    size_bytes=100,
                    completed=False,
                ),
            ),
        ),
        "e02hash": TaskFiles(
            info_hash="e02hash",
            completed=True,
            files=(
                TaskFile(
                    source=shared / "Demo.Show.S01E02.1080p.mkv",
                    selected=True,
                    size_bytes=100,
                    completed=True,
                ),
            ),
        ),
        "e03hash": TaskFiles(
            info_hash="e03hash",
            completed=True,
            files=(
                TaskFile(
                    source=shared / "Demo.Show.S01E03.1080p.mkv",
                    selected=True,
                    size_bytes=100,
                    completed=True,
                ),
            ),
        ),
    }

    async def fake_briefs():
        return [
            TorrentBrief(
                name=shared.name, content_name=shared.name, completed=True, info_hash=h
            )
            for h in ("e01hash", "e02hash", "e03hash")
        ]

    async def fake_task_files(matches):
        return [files_by_hash[m.info_hash.lower()] for m in matches]

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", fake_briefs)
    monkeypatch.setattr(acquisition_ingest, "task_files", fake_task_files)

    async with db.session() as session:
        roots = await Acquisition().download_roots(session)

    assert scan_mod._download_for(shared / "Demo.Show.S01E01.1080p.mkv", roots) == (
        "e01hash",
        dl_id,
        {"ep": 1},
    )
    assert scan_mod._download_for(shared / "Demo.Show.S01E02.1080p.mkv", roots) == (
        "e02hash",
        dl_id,
        {"ep": 2},
    )
    assert scan_mod._download_for(shared / "Demo.Show.S01E03.1080p.mkv", roots) == (
        "e03hash",
        dl_id,
        {"ep": 3},
    )
    # 不在任何在场种子清单里的文件不能被错记到最新一颗种子名下
    assert scan_mod._download_for(shared / "Demo.Show.S01E04.1080p.mkv", roots) is None


async def test_download_roots_does_not_misattribute_when_peer_torrent_removed(
    db, tmp_path, monkeypatch
) -> None:
    """同目录的 E01 种子已被清掉、只剩 E02 仍在下载器时，E02 精确归 E02，E01 不会错挂到 E02。"""
    from movieclaw_api.services.library.acquisition import TaskFile, TaskFiles
    from movieclaw_downloader.models import TorrentBrief

    root = tmp_path / "media" / "tv"
    shared = root / "Demo.Show.S01.2026.1080p-TEST"
    _lib_id, dl_id = await _seed_shared_folder_episodes(db, root)

    async def fake_briefs():
        return [
            TorrentBrief(
                name=shared.name, content_name=shared.name, completed=True, info_hash="e02hash"
            )
        ]

    async def fake_task_files(matches):
        return [
            TaskFiles(
                info_hash="e02hash",
                completed=True,
                files=(
                    TaskFile(
                        source=shared / "Demo.Show.S01E02.1080p.mkv",
                        selected=True,
                        size_bytes=100,
                        completed=True,
                    ),
                ),
            )
        ]

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", fake_briefs)
    monkeypatch.setattr(acquisition_ingest, "task_files", fake_task_files)

    async with db.session() as session:
        roots = await Acquisition().download_roots(session)

    assert scan_mod._download_for(shared / "Demo.Show.S01E02.1080p.mkv", roots) == (
        "e02hash",
        dl_id,
        {"ep": 2},
    )
    assert scan_mod._download_for(shared / "Demo.Show.S01E01.1080p.mkv", roots) is None


async def test_scan_inplace_same_folder_episode_torrents_records_exact_hashes(
    db, tmp_path, monkeypatch
) -> None:
    """端到端扫描：原地下载同名目录多集种子，每集落库的 download_file_source.info_hash 各自准确。"""
    from movieclaw_api.services.library.acquisition import TaskFile, TaskFiles
    from movieclaw_downloader.models import TorrentBrief

    root = tmp_path / "media" / "tv"
    shared = root / "Demo.Show.S01.2026.1080p-TEST"
    shared.mkdir(parents=True)
    for ep in (1, 2, 3, 4):
        (shared / f"Demo.Show.S01E0{ep}.1080p.mkv").write_bytes(f"ep{ep}".encode())
    lib_id, dl_id = await _seed_shared_folder_episodes(db, root)

    files_by_hash = {
        f"e0{ep}hash": TaskFiles(
            info_hash=f"e0{ep}hash",
            completed=True,
            files=(
                TaskFile(
                    source=shared / f"Demo.Show.S01E0{ep}.1080p.mkv",
                    selected=True,
                    size_bytes=3,
                    completed=True,
                ),
            ),
        )
        for ep in (1, 2, 3)
    }

    async def fake_briefs():
        return [
            TorrentBrief(
                name=shared.name, content_name=shared.name, completed=True, info_hash=h
            )
            for h in files_by_hash
        ]

    async def fake_task_files(matches):
        return [files_by_hash[m.info_hash.lower()] for m in matches]

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", fake_briefs)
    monkeypatch.setattr(acquisition_ingest, "task_files", fake_task_files)

    await scan_mod.scan_library(lib_id)

    async with db.session() as session:
        rows = {
            Path(r.file_path).name: r
            for r in (await session.execute(select(LibraryFile))).scalars()
        }
        sources = {
            s.library_file_id: s
            for s in (await session.execute(select(DownloadFileSource))).scalars()
        }

    for ep in (1, 2, 3):
        row = rows[f"Demo.Show.S01E0{ep}.1080p.mkv"]
        assert row.info_hash == f"e0{ep}hash"
        assert row.downloader_id == dl_id
        assert sources[row.id].info_hash == f"e0{ep}hash"
        assert sources[row.id].downloader_id == dl_id
    # E04 未出现在任何种子清单中，不得被错误归属
    e04 = rows["Demo.Show.S01E04.1080p.mkv"]
    assert e04.info_hash is None
    assert e04.id not in sources


async def test_download_roots_ambiguous_fail_closed_when_downloader_unavailable_or_empty(
    db, tmp_path, monkeypatch
) -> None:
    """多 hash 同名内容根在下载器不可达/异常/无在场种子时宁可不归属，绝不回落到目录级塌缩。"""
    from movieclaw_api.services.library.acquisition import TaskFile, TaskFiles
    from movieclaw_downloader.models import TorrentBrief

    root = tmp_path / "media" / "tv"
    shared = root / "Demo.Show.S01.2026.1080p-TEST"
    _lib_id, dl_id = await _seed_shared_folder_episodes(db, root)

    # 1. download_tasks() 返回 None（下载器不可达）→ 不归属
    async def briefs_none():
        return None

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", briefs_none)
    async with db.session() as session:
        roots = await Acquisition().download_roots(session)
    assert scan_mod._download_for(shared / "Demo.Show.S01E01.1080p.mkv", roots) is None

    # 2. download_tasks() 抛异常 → 捕获并不归属，不阻断扫描
    async def briefs_error():
        raise RuntimeError("qb timeout")

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", briefs_error)
    async with db.session() as session:
        roots = await Acquisition().download_roots(session)
    assert scan_mod._download_for(shared / "Demo.Show.S01E01.1080p.mkv", roots) is None

    # 3. download_tasks() 返回空列表（候选种子均不在下载器中）→ 无逐文件证据，不归属
    async def briefs_empty():
        return []

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", briefs_empty)
    async with db.session() as session:
        roots = await Acquisition().download_roots(session)
    assert scan_mod._download_for(shared / "Demo.Show.S01E01.1080p.mkv", roots) is None

    # 4. 单颗种子 task_files() 抛异常或返回 None 不影响其余种子，也不错记
    async def briefs_present():
        return [
            TorrentBrief(
                name=shared.name, content_name=shared.name, completed=True, info_hash=h
            )
            for h in ("e01hash", "e02hash", "e03hash")
        ]

    async def partial_task_files(matches):
        h = matches[0].info_hash.lower()
        if h == "e01hash":
            raise RuntimeError("rpc failed")
        if h == "e03hash":
            return None
        return [
            TaskFiles(
                info_hash="e02hash",
                completed=True,
                files=(
                    TaskFile(
                        source=shared / "Demo.Show.S01E02.1080p.mkv",
                        selected=True,
                        size_bytes=100,
                        completed=True,
                    ),
                ),
            )
        ]

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", briefs_present)
    monkeypatch.setattr(acquisition_ingest, "task_files", partial_task_files)
    async with db.session() as session:
        roots = await Acquisition().download_roots(session)
    assert scan_mod._download_for(shared / "Demo.Show.S01E02.1080p.mkv", roots) == (
        "e02hash",
        dl_id,
        {"ep": 2},
    )
    assert scan_mod._download_for(shared / "Demo.Show.S01E01.1080p.mkv", roots) is None
    assert scan_mod._download_for(shared / "Demo.Show.S01E03.1080p.mkv", roots) is None


async def test_download_roots_same_file_replacement_prefers_newest_attempt(
    db, tmp_path, monkeypatch
) -> None:
    """同一文件先后被新旧两颗种子写入（换源）时，有文件清单证据取最新一次投递。"""
    from movieclaw_api.services.library.acquisition import TaskFile, TaskFiles
    from movieclaw_downloader.models import TorrentBrief

    root = tmp_path / "media" / "tv"
    shared = root / "Demo.Show.S01.2026.1080p-TEST"
    _lib_id, dl_id = await _seed_shared_folder_episodes(db, root)
    target = shared / "Demo.Show.S01E01.1080p.mkv"

    async def fake_briefs():
        return [
            TorrentBrief(
                name=shared.name, content_name=shared.name, completed=True, info_hash=h
            )
            for h in ("e01hash", "e03hash")
        ]

    async def fake_task_files(matches):
        h = matches[0].info_hash.lower()
        return [
            TaskFiles(
                info_hash=h,
                completed=True,
                files=(TaskFile(source=target, selected=True, size_bytes=100, completed=True),),
            )
        ]

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", fake_briefs)
    monkeypatch.setattr(acquisition_ingest, "task_files", fake_task_files)
    async with db.session() as session:
        roots = await Acquisition().download_roots(session)
    # e03hash 的 attempt id 更新，二者都声明写入同一路径时取最新
    assert scan_mod._download_for(target, roots) == ("e03hash", dl_id, {"ep": 3})


async def test_download_roots_disc_paths_and_root_guard(db, tmp_path, monkeypatch) -> None:
    """BDMV / VIDEO_TS 原盘目录可正确映射到原盘根，退化路径 /BDMV/... 绝不污染根目录 '/'。"""
    from movieclaw_api.services.acquisition_bridge import _disc_root_for
    from movieclaw_api.services.library.acquisition import TaskFile, TaskFiles
    from movieclaw_downloader.models import TorrentBrief

    assert _disc_root_for(Path("/BDMV/index.bdmv")) is None
    assert _disc_root_for(Path("/VIDEO_TS/VIDEO_TS.IFO")) is None
    assert _disc_root_for(
        Path("/media/other/BDMV/index.bdmv"), root_path=Path("/media/movies/Show")
    ) is None

    root = tmp_path / "media" / "movies"
    bdmv_root = root / "Demo.Disc.2026.BluRay"
    dvd_root = root / "Demo.DVD.2026"
    async with db.session() as session:
        dl = DownloaderClient(
            name="qb", client_type="qbittorrent", url="http://qb", is_default=True
        )
        item = MediaItem(kind="movie", tmdb_id=14225, title="原盘测试", original_title="Demo Disc")
        rule = RuleSet(name="默认", spec={})
        session.add_all([dl, item, rule])
        await session.flush()
        sub = Subscription(media_item_id=item.id, kind="movie", rule_set_id=rule.id)
        session.add(sub)
        await session.flush()
        for name, hashes in (
            (bdmv_root.name, ("oldbdmv", "newbdmv")),
            (dvd_root.name, ("olddvd", "newdvd")),
        ):
            for info_hash in hashes:
                session.add(
                    SubscriptionDownloadAttempt(
                        subscription_id=sub.id,
                        downloader_id=dl.id,
                        info_hash=info_hash,
                        save_path=str(root),
                        download_name=name,
                        last_progress_at=utcnow(),
                    )
                )
        await session.commit()
        dl_id = dl.id

    files_by_hash = {
        "newbdmv": TaskFiles(
            info_hash="newbdmv",
            completed=True,
            files=(
                TaskFile(
                    source=bdmv_root / "BDMV" / "index.bdmv",
                    selected=True,
                    size_bytes=100,
                    completed=True,
                ),
                # 退化路径必须被忽略，不能写入 roots["/"]
                TaskFile(
                    source=Path("/BDMV/index.bdmv"),
                    selected=True,
                    size_bytes=100,
                    completed=True,
                ),
            ),
        ),
        "newdvd": TaskFiles(
            info_hash="newdvd",
            completed=True,
            files=(
                TaskFile(
                    source=dvd_root / "VIDEO_TS" / "VIDEO_TS.IFO",
                    selected=True,
                    size_bytes=100,
                    completed=True,
                ),
            ),
        ),
    }

    async def fake_briefs():
        return [
            TorrentBrief(
                name=bdmv_root.name,
                content_name=bdmv_root.name,
                completed=True,
                info_hash="newbdmv",
            ),
            TorrentBrief(
                name=dvd_root.name,
                content_name=dvd_root.name,
                completed=True,
                info_hash="newdvd",
            ),
        ]

    async def fake_task_files(matches):
        return [files_by_hash[m.info_hash.lower()] for m in matches]

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", fake_briefs)
    monkeypatch.setattr(acquisition_ingest, "task_files", fake_task_files)

    async with db.session() as session:
        roots = await Acquisition().download_roots(session)

    assert "/" not in roots
    assert scan_mod._download_for(bdmv_root, roots) == ("newbdmv", dl_id, None)
    assert scan_mod._download_for(dvd_root, roots) == ("newdvd", dl_id, None)
    assert scan_mod._download_for(tmp_path / "unrelated" / "movie.mkv", roots) is None


async def test_download_roots_scopes_by_paths_and_caches_task_files(
    db, tmp_path, monkeypatch
) -> None:
    """只对命中待入账路径的同名内容根按需查下载器，并在 TTL 内复用 task_files 缓存。"""
    from movieclaw_api.services.library.acquisition import TaskFile, TaskFiles
    from movieclaw_downloader.models import TorrentBrief

    root = tmp_path / "media" / "tv"
    shared = root / "Demo.Show.S01.2026.1080p-TEST"
    _lib_id, dl_id = await _seed_shared_folder_episodes(db, root)

    calls = {"briefs": 0, "task_files": 0}

    async def fake_briefs():
        calls["briefs"] += 1
        return [
            TorrentBrief(
                name=shared.name, content_name=shared.name, completed=True, info_hash="e01hash"
            )
        ]

    async def fake_task_files(matches):
        calls["task_files"] += 1
        return [
            TaskFiles(
                info_hash="e01hash",
                completed=True,
                files=(
                    TaskFile(
                        source=shared / "Demo.Show.S01E01.1080p.mkv",
                        selected=True,
                        size_bytes=100,
                        completed=True,
                    ),
                ),
            )
        ]

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", fake_briefs)
    monkeypatch.setattr(acquisition_ingest, "task_files", fake_task_files)

    # 1. 待扫路径在无关目录：一次下载器 RPC 都不发
    async with db.session() as session:
        roots_other = await Acquisition().download_roots(
            session, paths=[tmp_path / "other_lib" / "Movie.mkv"]
        )
    assert calls == {"briefs": 0, "task_files": 0}
    assert scan_mod._download_for(shared / "Demo.Show.S01E01.1080p.mkv", roots_other) is None

    # 2. 命中同名目录时按需查询一次，第二次在 TTL 内命中缓存不再重复调用 task_files
    target = shared / "Demo.Show.S01E01.1080p.mkv"
    async with db.session() as session:
        roots_1 = await Acquisition().download_roots(session, paths=[target])
        roots_2 = await Acquisition().download_roots(session, paths=[target])
    assert scan_mod._download_for(target, roots_1) == ("e01hash", dl_id, {"ep": 1})
    assert scan_mod._download_for(target, roots_2) == ("e01hash", dl_id, {"ep": 1})
    assert calls["task_files"] == 1


async def test_scan_skips_download_roots_when_no_local_file_needs_ingest(
    db, tmp_path, monkeypatch
) -> None:
    """无关库或无新增待入账文件时，扫描不会触发同名内容根的下载器查询。"""
    root = tmp_path / "media" / "tv"
    other_root = tmp_path / "media" / "movies"
    other_root.mkdir(parents=True)
    await _seed_shared_folder_episodes(db, root)
    async with db.session() as session:
        other_lib = await LibraryRepository(session).create(
            name="电影库", kind="movie", root_paths=[str(other_root)]
        )
    (other_root / "Solo.Movie.2026.mkv").write_bytes(b"movie")

    called = False

    async def fail_if_called():
        nonlocal called
        called = True
        raise AssertionError("扫描无关库不应查询下载器概览")

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", fail_if_called)
    await scan_mod.scan_library(other_lib.id)
    assert called is False
