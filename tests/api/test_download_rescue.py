"""投递救援巡检的内容核验测试：种子完成但承诺集数不在文件清单 → 缺失部分退回。

覆盖三层：
- ``_observed_units`` 纯函数（场景命名解析：连写/区间/认不出）；
- ``covered_units`` 的特别篇口径（全集包不承诺 season 0 的具体集）；
- ``_rescue_group`` 完成分支的端到端语义（缺失退回/存在不动/证据不足不动/
  电影不判/宽限期内不判）。下载器查询一律打桩，落点用真实临时目录。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from importlib import import_module
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlmodel import select

from movieclaw_api.core.config import get_settings
from movieclaw_api.services import download_progress
from movieclaw_api.services.download_progress import (
    _observed_units,
    _rescue_group,
    _unit_progress,
)
from movieclaw_api.services.media_library import MediaLibraryService
from movieclaw_api.services.subscription import SubscriptionService
from movieclaw_api.services.subscription.matching import covered_units, evaluate_and_dispatch
from movieclaw_db.engine import dispose_db, get_database, init_db
from movieclaw_db.migrations import run_migrations
from movieclaw_db.models import (
    ActivityType,
    DownloadAttemptStatus,
    MediaItem,
    SiteTorrent,
    SubscriptionActivity,
    SubscriptionDownloadAttempt,
    TorrentSource,
    WantedItem,
    WantedStatus,
)
from movieclaw_db.models.base import utcnow
from movieclaw_downloader import SubmitResult, TorrentStatus
from movieclaw_downloader.models import TorrentFile
from movieclaw_matcher.models import IdentityMatch
from movieclaw_media.models import MediaKind
from movieclaw_media.tmdb import TmdbClient

_KEY = "0123456789abcdef0123456789abcdef"
_HASH = "59e5ba444a1fdc482c0e090764436cfc89f9691d"

_TODAY = utcnow().date()
_AIRED = (_TODAY - timedelta(days=30)).isoformat()

# 夹具剧集：S0 特别篇两集 + S1 正剧两集，全部已播
_ROUTES = {
    "/3/tv/300": {
        "id": 300,
        "name": "测试剧集",
        "original_name": "Test Show",
        "first_air_date": "2024-01-01",
        "status": "Returning Series",
        "external_ids": {},
        "alternative_titles": {"results": []},
        "translations": {"translations": []},
        "seasons": [
            {"season_number": 0},
            {"season_number": 1},
            {"season_number": 2},
        ],
    },
    "/3/tv/300/season/0": {
        "name": "特别篇",
        "air_date": _AIRED,
        "episodes": [
            {"episode_number": 1, "name": "SP1", "air_date": _AIRED},
            {"episode_number": 2, "name": "SP2", "air_date": _AIRED},
        ],
    },
    "/3/tv/300/season/1": {
        "name": "第 1 季",
        "air_date": _AIRED,
        "episodes": [
            {"episode_number": 1, "name": "E1", "air_date": _AIRED},
            {"episode_number": 2, "name": "E2", "air_date": _AIRED},
        ],
    },
    "/3/tv/300/season/2": {
        "name": "第 2 季",
        "air_date": _AIRED,
        "episodes": [
            {"episode_number": 3, "name": "E3", "air_date": _AIRED},
            {"episode_number": 4, "name": "E4", "air_date": _AIRED},
        ],
    },
    "/3/movie/100": {
        "id": 100,
        "title": "测试电影",
        "original_title": "Test Movie",
        "release_date": _AIRED,
        "status": "Released",
        "external_ids": {},
        "alternative_titles": {"titles": []},
        "translations": {"translations": []},
    },
}


def _fake_tmdb() -> TmdbClient:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = _ROUTES.get(request.url.path)
        return httpx.Response(200 if payload else 404, json=payload or {})

    return TmdbClient(_KEY, transport=httpx.MockTransport(handler))


@pytest_asyncio.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'rescue.db'}")
    get_settings.cache_clear()
    init_db(get_settings().database_url, echo=False)
    await run_migrations()
    yield get_database()
    await dispose_db()
    get_settings.cache_clear()


class _FakeDownloaderRow:
    name = "测试下载器"
    path_mappings = None


async def _grabbed_subscription(session, kind: MediaKind, tmdb_id: int, **kw) -> int:
    """建订阅并把全部工单置为在途（GRABBED + info_hash + 已过宽限期）。"""
    service = SubscriptionService(session, MediaLibraryService(session, _fake_tmdb()))
    subscription = await service.create(kind, tmdb_id, **kw)
    assert subscription.id is not None
    rows = (
        (
            await session.execute(
                select(WantedItem).where(WantedItem.subscription_id == subscription.id)
            )
        )
        .scalars()
        .all()
    )
    assert rows
    aged = utcnow() - timedelta(minutes=25)
    for row in rows:
        row.status = WantedStatus.GRABBED
        row.info_hash = _HASH
        row.grabbed_at = aged
        session.add(row)
    await session.commit()
    return subscription.id


def _completed_status(
    tmp_path, file_paths: list[str], name: str = "Test.Show.Pack"
) -> TorrentStatus:
    """已完成种子：落点指向真实临时目录（内容根实际建出，落点核验通过）。"""
    root = file_paths[0].split("/")[0] if file_paths else name
    (tmp_path / root).mkdir(parents=True, exist_ok=True)
    return TorrentStatus(
        info_hash=_HASH,
        name=name,
        progress=1.0,
        completed=True,
        save_path=str(tmp_path),
        files=[TorrentFile(path=p, size_bytes=1) for p in file_paths],
        state="completed",
    )


def _stub_query(monkeypatch, status: TorrentStatus) -> None:
    async def fake_query(info_hash, downloaders, *, include_files=True):
        return _FakeDownloaderRow(), status

    monkeypatch.setattr(download_progress, "_query_torrent", fake_query)


async def _wanted_map(session, sub_id: int) -> dict[tuple[int, int], WantedItem]:
    rows = (
        (await session.execute(select(WantedItem).where(WantedItem.subscription_id == sub_id)))
        .scalars()
        .all()
    )
    return {(w.season_number, w.episode_number): w for w in rows}


async def _dispatch_failed(session, sub_id: int) -> list[SubscriptionActivity]:
    rows = (
        (
            await session.execute(
                select(SubscriptionActivity).where(
                    SubscriptionActivity.subscription_id == sub_id,
                    SubscriptionActivity.type == ActivityType.DISPATCH_FAILED,
                )
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


# ---------------------------------------------------------------------------
# _observed_units：场景命名解析
# ---------------------------------------------------------------------------


def _files(*paths: str) -> list[TorrentFile]:
    return [TorrentFile(path=p, size_bytes=1) for p in paths]


def test_observed_units_scene_naming() -> None:
    """常规 SxxEyy（大小写皆可）逐文件解析。"""
    observed = _observed_units(
        _files(
            "Show/Show.S01E01.1080p.WEB-DL.mkv",
            "Show/show.s01e02.1080p.web-dl.mkv",
            "Show/Show.S02E01.mkv",
        )
    )
    assert observed == {(1, 1), (1, 2), (2, 1)}


def test_observed_units_multi_episode_and_range() -> None:
    """连写按列举，恰好两个递增集号按区间展开。"""
    assert _observed_units(_files("Show.S01E05E06.mkv")) == {(1, 5), (1, 6)}
    assert _observed_units(_files("Show.S01E05-E08.mkv")) == {(1, 5), (1, 6), (1, 7), (1, 8)}


@pytest.mark.parametrize(
    "filename",
    [
        "Show.S01E01_E02.mkv",
        "Show.S01E01.E02.mkv",
        "Show.S01E01–E02.mkv",
        "Show.S01E01—E02.mkv",
    ],
)
def test_observed_units_uses_shared_multi_episode_separators(filename: str) -> None:
    assert _observed_units(_files(filename)) == {(1, 1), (1, 2)}
    assert download_progress._observed_unit_rejections(_files(filename)) == set()


def test_observed_units_fails_closed_for_cross_season_file() -> None:
    files = _files("Show.S21E01-S22E02.mkv")

    assert _observed_units(files) == set()
    assert download_progress._observed_unit_rejections(files) == {
        "episode_multi_unit_ambiguous"
    }


def test_observed_units_ignores_unselected_files() -> None:
    """下载器里没勾选的文件永远不会落盘，不能算「清单里有」。"""
    files = [
        TorrentFile(path="Pack/Show.S01E001.mkv", size_bytes=1, selected=False),
        TorrentFile(path="Pack/Show.S01E204.mkv", size_bytes=1, selected=True),
    ]
    assert _observed_units(files) == {(1, 204)}


def test_observed_units_unrecognized_is_empty() -> None:
    """认不出集数（原盘结构/裸名）返回空集——调用方据此保守不动。"""
    assert _observed_units(_files("BDMV/STREAM/00001.m2ts", "Movie.2020.1080p.mkv")) == set()


def test_observed_units_translates_site_season(monkeypatch) -> None:
    """issue #1155：站点 S02 的文件名按映射归一到 TMDB 的 (1, 13)+。

    不换算的话（本用例的第二个断言）13 个文件会被判成「13 集全缺」，
    写进 content_missing 后该来源被永久排除，订阅彻底废掉。
    """
    from movieclaw_matcher.seasons import SeasonBlock, SeasonMapping

    mapping = SeasonMapping(
        blocks=(
            SeasonBlock(site_season=1, season=1, start=1, end=12),
            SeasonBlock(site_season=2, season=1, start=13, end=25),
        )
    )
    files = _files(*[f"Show.S02E{n:02d}.1080p.mkv" for n in range(1, 14)])
    assert _observed_units(files, mapping) == {(1, ep) for ep in range(13, 26)}
    assert _observed_units(files) == {(2, ep) for ep in range(1, 14)}


def test_observed_units_relocates_first_season_absolute_episode() -> None:
    """issue #1224 B：下载核验把文件 S01E892 对到 TMDB S21E892。"""
    from movieclaw_matcher.seasons import EpisodeRange, SeasonMapping

    mapping = SeasonMapping(
        episode_ranges=(
            EpisodeRange(1, 1, 61),
            EpisodeRange(21, 892, 1088),
            EpisodeRange(22, 1089, 1155),
        )
    )

    assert _observed_units(_files("One.Piece.S01E892.mkv"), mapping) == {(21, 892)}


def test_observed_units_accepts_labels_that_resolve_to_the_same_unit() -> None:
    from movieclaw_matcher.seasons import EpisodeRange, SeasonMapping

    mapping = SeasonMapping(
        episode_ranges=(EpisodeRange(1, 1, 61), EpisodeRange(21, 892, 1088))
    )
    files = _files("One.Piece.S21E01.mkv", "One.Piece.S21E892.mkv")

    assert _observed_units(files, mapping) == {(21, 892)}
    assert download_progress._observed_unit_rejections(files, mapping) == set()


def test_unit_progress_translates_site_season() -> None:
    """详情页逐集进度条同一口径：站点 S02E01 的进度要落到 (1, 13)。"""
    from movieclaw_matcher.seasons import SeasonBlock, SeasonMapping

    mapping = SeasonMapping(blocks=(SeasonBlock(site_season=2, season=1, start=13, end=25),))
    files = [
        TorrentFile(path="Show.S02E01.mkv", size_bytes=100, completed_bytes=50),
        TorrentFile(path="Show.S02E02.mkv", size_bytes=100, completed_bytes=100),
    ]
    assert _unit_progress(files, mapping) == {(1, 13): 0.5, (1, 14): 1.0}
    assert set(_unit_progress(files)) == {(2, 1), (2, 2)}


# ---------------------------------------------------------------------------
# covered_units：全集包不承诺特别篇
# ---------------------------------------------------------------------------


def _wanted(season: int, episode: int) -> WantedItem:
    return WantedItem(
        subscription_id=1,
        media_item_id=1,
        season_number=season,
        episode_number=episode,
        air_date=date(2020, 1, 1),
    )


def test_complete_series_skips_specials() -> None:
    """全集包展开覆盖正剧与电影正片，但不覆盖特别篇的具体集。"""
    open_units = {
        (0, 1): _wanted(0, 1),  # 特别篇：不该被承诺
        (1, 1): _wanted(1, 1),  # 正剧：照常覆盖
    }
    covered = covered_units(IdentityMatch(is_complete_series=True), open_units, published=_TODAY)
    assert [(w.season_number, w.episode_number) for w in covered] == [(1, 1)]


def test_complete_series_still_covers_movie_unit() -> None:
    """电影单元 (0, 0) 不是特别篇，全集包语义保持原状。"""
    open_units = {(0, 0): _wanted(0, 0)}
    covered = covered_units(IdentityMatch(is_complete_series=True), open_units, published=_TODAY)
    assert len(covered) == 1


def test_explicit_special_episode_still_covered() -> None:
    """标题显式声明的特别篇集号（episodes 通道）不受全集包口径影响。"""
    open_units = {(0, 1): _wanted(0, 1)}
    covered = covered_units(
        IdentityMatch(episodes=frozenset({(0, 1)})), open_units, published=_TODAY
    )
    assert len(covered) == 1


def _dated(season: int, episode: int, air: date) -> WantedItem:
    return WantedItem(
        subscription_id=1,
        media_item_id=1,
        season_number=season,
        episode_number=episode,
        air_date=air,
    )


def test_explicit_episode_tolerates_early_release() -> None:
    """issue #1044：标题明确写了 S01E15 的单集，比记录播出日早一两天发布照样覆盖；
    早三天以上更像集号错配/远期集，仍剔除。"""
    published = date(2026, 10, 26)
    for days, expected in [(0, True), (1, True), (2, True), (3, False)]:
        open_units = {(1, 15): _dated(1, 15, published + timedelta(days=days))}
        covered = covered_units(
            IdentityMatch(episodes=frozenset({(1, 15)})), open_units, published=published
        )
        assert bool(covered) is expected, days


def test_season_pack_gets_no_early_release_tolerance() -> None:
    """整季包展开不享受提前容错：不拿它批量承诺明天才播的集。"""
    published = date(2026, 10, 26)
    open_units = {
        (1, 14): _dated(1, 14, published),
        (1, 15): _dated(1, 15, published + timedelta(days=1)),
    }
    covered = covered_units(
        IdentityMatch(pack_seasons=frozenset({1})), open_units, published=published
    )
    assert [(w.season_number, w.episode_number) for w in covered] == [(1, 14)]


def test_season_pack_respects_same_day_release_forecast_time() -> None:
    """issue #1459 / P1-2：仅在播出当天按预测窗口下界（window_start，缺失时退回 predicted_at）
    拦截过早发布的整季包；窗口内（早于中位数）与播出次日发布的整季包正常覆盖，
    同日明确集号单集不受阻挡。"""
    day = date(2026, 12, 30)
    forecast = {
        "version": 1,
        "target_air_date": "2026-12-30",
        "window_start": "2026-12-30T08:57:00+00:00",
        "predicted_at": "2026-12-30T09:57:00+00:00",
    }
    e05 = _dated(1, 5, date(2026, 12, 29))
    e07 = _dated(1, 7, day)
    e07.release_forecast = forecast
    e08 = _dated(1, 8, day)
    e08.release_forecast = forecast
    open_units = {(1, 5): e05, (1, 7): e07, (1, 8): e08}

    # 早于窗口下界（07:26 UTC < 08:57 UTC）：整季包只认已播的 E05，不认领 E07/E08
    early_pack = covered_units(
        IdentityMatch(pack_seasons=frozenset({1})),
        open_units,
        published=day,
        published_at=datetime(2026, 12, 30, 7, 26, 33),
    )
    assert [(w.season_number, w.episode_number) for w in early_pack] == [(1, 5)]

    # 全集包同样遵守窗口下界
    early_complete = covered_units(
        IdentityMatch(is_complete_series=True),
        open_units,
        published=day,
        published_at=datetime(2026, 12, 30, 7, 26, 33),
    )
    assert [(w.season_number, w.episode_number) for w in early_complete] == [(1, 5)]

    # 早于中位数 predicted_at 7 分钟、但已进入窗口（09:50 UTC >= 08:57 UTC）：正常覆盖
    in_window_pack = covered_units(
        IdentityMatch(pack_seasons=frozenset({1})),
        open_units,
        published=day,
        published_at=datetime(2026, 12, 30, 9, 50, 0),
    )
    assert [(w.season_number, w.episode_number) for w in in_window_pack] == [
        (1, 5),
        (1, 7),
        (1, 8),
    ]

    # 仅含 predicted_at（无 window_start）时退回 predicted_at 作为下界
    point_only = _dated(1, 10, day)
    point_only.release_forecast = {
        "version": 1,
        "target_air_date": "2026-12-30",
        "predicted_at": "2026-12-30T09:57:00+00:00",
    }
    assert (
        covered_units(
            IdentityMatch(pack_seasons=frozenset({1})),
            {(1, 10): point_only},
            published=day,
            published_at=datetime(2026, 12, 30, 9, 50, 0),
        )
        == []
    )

    # 播出次日发布（air_date=12-29，预测在次日 02:00 UTC，包于次日 00:30 UTC 发布）：
    # 非播出当天，不受时刻下限阻挡
    next_day_ep = _dated(1, 11, date(2026, 12, 29))
    next_day_ep.release_forecast = {
        "version": 1,
        "target_air_date": "2026-12-29",
        "window_start": "2026-12-30T01:00:00+00:00",
        "predicted_at": "2026-12-30T02:00:00+00:00",
    }
    next_day_pack = covered_units(
        IdentityMatch(pack_seasons=frozenset({1})),
        {(1, 11): next_day_ep},
        published=day,
        published_at=datetime(2026, 12, 30, 0, 30, 0),
    )
    assert [(w.season_number, w.episode_number) for w in next_day_pack] == [(1, 11)]

    # 明确集号单集保留 _explicit_airable 口径：同日更早发布仍可正常覆盖
    explicit_single = covered_units(
        IdentityMatch(episodes=frozenset({(1, 7)})),
        open_units,
        published=day,
        published_at=datetime(2026, 12, 30, 7, 26, 33),
    )
    assert [(w.season_number, w.episode_number) for w in explicit_single] == [(1, 7)]

    # 过期预测快照（target_air_date 与当前 air_date 不符）不阻挡覆盖
    stale = _dated(1, 9, day)
    stale.release_forecast = {
        "version": 1,
        "target_air_date": "2026-12-29",
        "window_start": "2026-12-30T22:00:00+00:00",
        "predicted_at": "2026-12-30T23:00:00+00:00",
    }
    stale_pack = covered_units(
        IdentityMatch(pack_seasons=frozenset({1})),
        {(1, 9): stale},
        published=day,
        published_at=datetime(2026, 12, 30, 7, 26, 33),
    )
    assert [(w.season_number, w.episode_number) for w in stale_pack] == [(1, 9)]


# ---------------------------------------------------------------------------
# _rescue_group 完成分支：内容核验端到端
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_missing_episodes_requeued(db, tmp_path, monkeypatch) -> None:
    """真实教训回归：全集包声明覆盖特别篇但内容里没有——缺失集退回 wanted
    （info_hash 清空、冷却后重找），清单里存在的集保持在途等对账。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[0, 1])
    _stub_query(
        monkeypatch,
        _completed_status(tmp_path, ["Show/Show.S01E01.mkv", "Show/Show.S01E02.mkv"]),
    )
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        wanted = await _wanted_map(session, sub_id)
        assert wanted[(0, 1)].status == WantedStatus.WANTED
        assert wanted[(0, 2)].status == WantedStatus.WANTED
        assert wanted[(0, 1)].info_hash is None
        assert wanted[(0, 1)].next_search_at is not None
        assert wanted[(1, 1)].status == WantedStatus.GRABBED
        assert wanted[(1, 2)].status == WantedStatus.GRABBED
        activities = await _dispatch_failed(session, sub_id)
        assert len(activities) == 1
        assert activities[0].payload["reason"] == "content_missing"
        assert "S00E01" in activities[0].message


@pytest.mark.asyncio
async def test_unselected_files_in_pack_are_requeued(db, tmp_path, monkeypatch) -> None:
    """NAS 实例回归：全集包列出了所有集，但下载器里只勾了一部分——没勾的集
    不会下载，必须退回重找，而不是以 grabbed 永远「等待入库」。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[0, 1])
    status = _completed_status(
        tmp_path,
        [
            "Show/Show.S00E01.mkv",
            "Show/Show.S00E02.mkv",
            "Show/Show.S01E01.mkv",
            "Show/Show.S01E02.mkv",
        ],
    )
    # 只勾了第一季两集（特别篇两集列在清单里但未选中）
    status.files = [
        f.model_copy(update={"selected": "S01" in f.path}) for f in status.files
    ]
    _stub_query(monkeypatch, status)
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        wanted = await _wanted_map(session, sub_id)
        assert wanted[(0, 1)].status == WantedStatus.WANTED
        assert wanted[(0, 2)].status == WantedStatus.WANTED
        assert wanted[(1, 1)].status == WantedStatus.GRABBED
        assert wanted[(1, 2)].status == WantedStatus.GRABBED


@pytest.mark.asyncio
async def test_all_episodes_present_untouched(db, tmp_path, monkeypatch) -> None:
    """承诺的集数都在清单里：不退回，继续等库存对账正常关单。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[0, 1])
    _stub_query(
        monkeypatch,
        _completed_status(
            tmp_path,
            [
                "Show/Show.S00E01.mkv",
                "Show/Show.S00E02.mkv",
                "Show/Show.S01E01.mkv",
                "Show/Show.S01E02.mkv",
            ],
        ),
    )
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        wanted = await _wanted_map(session, sub_id)
        assert all(w.status == WantedStatus.GRABBED for w in wanted.values())
        assert await _dispatch_failed(session, sub_id) == []


@pytest.mark.asyncio
async def test_multi_episode_separator_completion_does_not_record_content_missing(
    db, tmp_path, monkeypatch
) -> None:
    """同季多集文件覆盖全部显式单元，不能只看 E01 后把 E02 永久判缺。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[1])
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub_id,
                info_hash=_HASH,
                site_id="testsite",
                torrent_id="multi-separator",
                units=[[1, 1], [1, 2]],
                last_progress_at=utcnow(),
                status=DownloadAttemptStatus.COMPLETED,
            )
        )
        await session.commit()
    _stub_query(
        monkeypatch,
        _completed_status(tmp_path, ["Show/Show.S01E01–E02.mkv"]),
    )

    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        wanted = await _wanted_map(session, sub_id)
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id
                )
            )
        ).scalar_one()
        assert all(row.status == WantedStatus.GRABBED for row in wanted.values())
        assert not attempt.content_missing
        assert await _dispatch_failed(session, sub_id) == []


@pytest.mark.asyncio
async def test_cross_season_completion_is_unresolved_not_content_missing(
    db, tmp_path, monkeypatch
) -> None:
    """跨季范围无法只靠文件名展开；保守退回并留下可重试的解析失败记忆。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[1, 2])
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub_id,
                info_hash=_HASH,
                submission={"season_mapping": []},
                site_id="testsite",
                torrent_id="cross-season",
                units=[[1, 1], [1, 2], [2, 3], [2, 4]],
                last_progress_at=utcnow(),
                status=DownloadAttemptStatus.COMPLETED,
            )
        )
        await session.commit()
    _stub_query(
        monkeypatch,
        _completed_status(tmp_path, ["Show/Show.S01E01-S02E04.mkv"]),
    )

    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        wanted = await _wanted_map(session, sub_id)
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id
                )
            )
        ).scalar_one()
        activities = await _dispatch_failed(session, sub_id)
        assert all(row.status == WantedStatus.WANTED for row in wanted.values())
        assert not attempt.content_missing
        assert activities[-1].payload["reason"] == "unit_unresolved"


@pytest.mark.asyncio
async def test_unrecognized_filenames_untouched(db, tmp_path, monkeypatch) -> None:
    """清单一个集数都认不出（原盘目录）：证据不足，保守不动。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[0, 1])
    _stub_query(
        monkeypatch,
        _completed_status(tmp_path, ["Show/BDMV/STREAM/00001.m2ts"], name="Show"),
    )
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        wanted = await _wanted_map(session, sub_id)
        assert all(w.status == WantedStatus.GRABBED for w in wanted.values())


@pytest.mark.asyncio
async def test_out_of_range_absolute_episode_is_requeued_with_explanation(
    db, tmp_path, monkeypatch
) -> None:
    """旧版已在途任务遇到越界绝对号时不静默挂起，也不误记内容缺失。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[1])
        item = (
            await session.execute(select(MediaItem).where(MediaItem.tmdb_id == 300))
        ).scalar_one()
        item.season_mapping = [
            {"absolute": True, "season": 1, "start": 1, "end": 2},
            {"absolute": True, "season": 2, "start": 3, "end": 4},
        ]
        session.add(item)
        await session.commit()
    _stub_query(
        monkeypatch,
        _completed_status(tmp_path, ["Show/Show.S01E99.mkv"]),
    )
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        wanted = await _wanted_map(session, sub_id)
        assert all(row.status == WantedStatus.WANTED for row in wanted.values())
        activities = await _dispatch_failed(session, sub_id)
        assert activities[-1].payload["reason"] == "unit_unresolved"
        assert "无法安全对应" in activities[-1].message


@pytest.mark.asyncio
async def test_unit_unresolved_source_retries_only_after_mapping_changes(
    db, tmp_path, monkeypatch
) -> None:
    """越界文件证伪来源；同映射不重选，映射快照变化后才允许重新判断。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[2])
        item = (
            await session.execute(select(MediaItem).where(MediaItem.tmdb_id == 300))
        ).scalar_one()
        snapshot = [
            {"absolute": True, "season": 1, "start": 1, "end": 2},
            {"absolute": True, "season": 2, "start": 3, "end": 4},
        ]
        item.season_mapping = snapshot
        attempt = SubscriptionDownloadAttempt(
            subscription_id=sub_id,
            info_hash=_HASH,
            submission={"season_mapping": snapshot},
            site_id="testsite",
            torrent_id="bad-unit",
            units=[[2, 3], [2, 4]],
            last_progress_at=utcnow(),
            status=DownloadAttemptStatus.COMPLETED,
        )
        torrent = SiteTorrent(
            site_id="testsite",
            torrent_id="bad-unit",
            title="Test Show S02E01 1080p WEB-DL",
            attrs={
                "media_type": "tv",
                "seasons": [2],
                "episodes": [1],
                "resolution": "1080p",
            },
            enrich_version=1,
            source=TorrentSource.LIST,
            seeders=10,
            publish_time=utcnow(),
        )
        session.add_all([item, attempt, torrent])
        await session.commit()

    _stub_query(
        monkeypatch,
        _completed_status(tmp_path, ["Show/Show.S02E99.mkv"]),
    )
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    monkeypatch.setenv("SUBSCRIPTION_DISPATCH_DRY_RUN", "true")
    get_settings.cache_clear()
    async with db.session() as session:
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id
                )
            )
        ).scalar_one()
        assert not attempt.content_missing
        unresolved = (attempt.submission or {}).get("unit_unresolved", [])
        assert unresolved == [
            {
                "mapping": snapshot,
                "sources": [["testsite", "bad-unit"]],
                "units": [[2, 3], [2, 4]],
            }
        ]
        assert "season_mapping" not in (attempt.submission or {})

        torrent = (
            await session.execute(
                select(SiteTorrent).where(SiteTorrent.torrent_id == "bad-unit")
            )
        ).scalar_one()
        same_mapping = await evaluate_and_dispatch(session, [torrent], source="主动搜索")
        wanted = await _wanted_map(session, sub_id)
        assert same_mapping.dispatched_units == 0
        assert wanted[(2, 3)].status == WantedStatus.WANTED

        item = (
            await session.execute(select(MediaItem).where(MediaItem.tmdb_id == 300))
        ).scalar_one()
        item.season_mapping = [
            *snapshot,
            {"absolute": True, "season": 3, "start": 5, "end": 6},
        ]
        session.add(item)
        await session.commit()

        changed_mapping = await evaluate_and_dispatch(session, [torrent], source="主动搜索")
        wanted = await _wanted_map(session, sub_id)
        assert changed_mapping.dispatched_units == 1
        assert wanted[(2, 3)].status == WantedStatus.GRABBED


@pytest.mark.asyncio
async def test_partial_unit_unresolved_replaces_snapshot_before_same_hash_retry(
    db, tmp_path, monkeypatch
) -> None:
    """部分单元仍按旧快照在途时拒绝重投；结束后同 hash 重投必须冻结新快照。"""
    old_mapping = [
        {"absolute": True, "season": 1, "start": 1, "end": 2},
        {"absolute": True, "season": 2, "start": 3, "end": 4},
    ]
    # 季边界修正：同一标题 S02E02 从旧快照的 TMDB E04 移到新快照的 E05。
    # 旧 unresolved 记忆因此与新目标没有单元交集，仍必须按同 hash 更新快照。
    new_mapping = [
        {"absolute": True, "season": 1, "start": 1, "end": 3},
        {"absolute": True, "season": 2, "start": 4, "end": 5},
    ]
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[2])
        item = (
            await session.execute(select(MediaItem).where(MediaItem.tmdb_id == 300))
        ).scalar_one()
        item.season_mapping = old_mapping
        attempt = SubscriptionDownloadAttempt(
            subscription_id=sub_id,
            info_hash=_HASH,
            submission={"season_mapping": old_mapping},
            site_id="testsite",
            torrent_id="partial-bad-unit",
            units=[[2, 3], [2, 4]],
            last_progress_at=utcnow(),
            status=DownloadAttemptStatus.COMPLETED,
        )
        torrent = SiteTorrent(
            site_id="testsite",
            torrent_id="partial-bad-unit",
            title="Test Show S02E02 1080p WEB-DL",
            attrs={
                "media_type": "tv",
                "seasons": [2],
                "episodes": [2],
                "resolution": "1080p",
            },
            enrich_version=1,
            source=TorrentSource.LIST,
            seeders=10,
            publish_time=utcnow(),
        )
        mirror = SiteTorrent(
            site_id="mirror",
            torrent_id="partial-bad-unit-mirror",
            title=torrent.title,
            attrs=torrent.attrs,
            enrich_version=1,
            source=TorrentSource.LIST,
            seeders=10,
            publish_time=utcnow(),
        )
        session.add_all([item, attempt, torrent, mirror])
        await session.commit()

    status = _completed_status(
        tmp_path,
        ["Show/Show.S02E01.mkv", "Show/Show.S02E99.mkv"],
    )
    _stub_query(monkeypatch, status)
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    submitted_mappings = []

    async def submit(*args, **kwargs):
        submitted_mappings.append(kwargs["season_mapping"].to_json())
        return (
            SubmitResult(info_hash=_HASH, name="Test.Show", already_exists=True),
            SimpleNamespace(id=None),
        )

    monkeypatch.setenv("SUBSCRIPTION_DISPATCH_DRY_RUN", "false")
    get_settings.cache_clear()
    monkeypatch.setattr(
        import_module("movieclaw_api.services.subscription.dispatch"), "_submit_real", submit
    )
    async with db.session() as session:
        item = (
            await session.execute(select(MediaItem).where(MediaItem.tmdb_id == 300))
        ).scalar_one()
        item.season_mapping = new_mapping
        session.add(item)
        assert item.id is not None
        session.add(
            WantedItem(
                subscription_id=sub_id,
                media_item_id=item.id,
                season_number=2,
                episode_number=5,
                air_date=_TODAY,
            )
        )
        await session.commit()
        torrent = (
            await session.execute(
                select(SiteTorrent).where(SiteTorrent.torrent_id == "partial-bad-unit")
            )
        ).scalar_one()
        mirror = (
            await session.execute(
                select(SiteTorrent).where(
                    SiteTorrent.torrent_id == "partial-bad-unit-mirror"
                )
            )
        ).scalar_one()

        # 已证伪的原来源在匹配层直接挡住新目标，避免无意义地再次提交。
        blocked = await evaluate_and_dispatch(session, [torrent], source="主动搜索")
        wanted = await _wanted_map(session, sub_id)
        assert blocked.dispatched_units == 0
        assert submitted_mappings == []
        assert wanted[(2, 3)].status == WantedStatus.GRABBED
        assert wanted[(2, 5)].status == WantedStatus.WANTED

        # 跨站镜像在拿到 hash 前无法预知是同一内容；真实提交返回相同 hash 后，
        # 投递层必须因 E3 仍受旧快照解释而拒绝挂接，并保持旧快照不变。
        guarded = await evaluate_and_dispatch(session, [mirror], source="主动搜索")
        wanted = await _wanted_map(session, sub_id)
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id
                )
            )
        ).scalar_one()
        assert guarded.dispatched_units == 0
        assert submitted_mappings == [new_mapping]
        assert attempt.submission["season_mapping"] == old_mapping
        assert wanted[(2, 5)].status == WantedStatus.WANTED

        # 旧快照负责的单元结束后，重投同一 hash；此时必须换成新映射。
        wanted[(2, 3)].status = WantedStatus.IMPORTED
        session.add(wanted[(2, 3)])
        await session.commit()
        retried = await evaluate_and_dispatch(session, [mirror], source="主动搜索")
        wanted = await _wanted_map(session, sub_id)
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id
                )
            )
        ).scalar_one()
        assert retried.dispatched_units == 1
        assert submitted_mappings == [new_mapping, new_mapping]
        assert attempt.submission["season_mapping"] == new_mapping
        assert wanted[(2, 5)].status == WantedStatus.GRABBED
        wanted[(2, 5)].grabbed_at = utcnow() - timedelta(minutes=25)
        session.add(wanted[(2, 5)])
        await session.commit()

    # 新映射下再次证伪会写入新版本记忆；同一来源不再完成→退回→重选。
    await _rescue_group(sub_id, _HASH, [(object(), object())])
    async with db.session() as session:
        mirror = (
            await session.execute(
                select(SiteTorrent).where(
                    SiteTorrent.torrent_id == "partial-bad-unit-mirror"
                )
            )
        ).scalar_one()
        repeated = await evaluate_and_dispatch(session, [mirror], source="主动搜索")
        wanted = await _wanted_map(session, sub_id)
        assert repeated.dispatched_units == 0
        assert submitted_mappings == [new_mapping, new_mapping]
        assert wanted[(2, 5)].status == WantedStatus.WANTED


@pytest.mark.asyncio
async def test_movie_units_never_judged(db, tmp_path, monkeypatch) -> None:
    """电影单元没有集号语义：即便清单里认得出别的集数也不判。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.MOVIE, 100)
    _stub_query(
        monkeypatch,
        _completed_status(tmp_path, ["Bonus/Some.Show.S01E01.mkv"]),
    )
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        wanted = await _wanted_map(session, sub_id)
        assert all(w.status == WantedStatus.GRABBED for w in wanted.values())


@pytest.mark.asyncio
async def test_grace_period_defers_judgement(db, tmp_path, monkeypatch) -> None:
    """宽限期内（刚完成）不判：种子可能还在归位，下一轮再看。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[0, 1])
        rows = (
            (await session.execute(select(WantedItem).where(WantedItem.subscription_id == sub_id)))
            .scalars()
            .all()
        )
        for row in rows:
            row.grabbed_at = utcnow()
            session.add(row)
        await session.commit()
    _stub_query(
        monkeypatch,
        _completed_status(tmp_path, ["Show/Show.S01E01.mkv"]),
    )
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        wanted = await _wanted_map(session, sub_id)
        assert all(w.status == WantedStatus.GRABBED for w in wanted.values())


@pytest.mark.asyncio
async def test_missing_episodes_recorded_on_attempt(db, tmp_path, monkeypatch) -> None:
    """真实教训回归：只退回工单不够——下一轮搜索会再次选中同一个种子（它还在
    下载器里且已完成），秒完成 → 再核验 → 再退回，无限循环。缺失结论必须写进
    台账的负面记忆，来源含历次投递过这份内容的站点条目。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[0, 1])
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub_id,
                info_hash=_HASH,
                site_id="ssd",
                torrent_id="302480",
                units=[[0, 1], [0, 2], [1, 1], [1, 2]],
                last_progress_at=utcnow(),
                status=DownloadAttemptStatus.COMPLETED,
            )
        )
        # 同一份内容也曾从别的站点投递过：跨站镜像同样要进排除清单
        session.add(
            SubscriptionActivity(
                subscription_id=sub_id,
                type=ActivityType.GRABBED,
                message="已投递",
                payload={"info_hash": _HASH, "site_id": "chdbits", "torrent_id": "126352"},
            )
        )
        await session.commit()
    _stub_query(
        monkeypatch,
        _completed_status(tmp_path, ["Show/Show.S01E01.mkv", "Show/Show.S01E02.mkv"]),
    )
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id
                )
            )
        ).scalar_one()
        assert attempt.content_missing["units"] == [[0, 1], [0, 2]]
        assert attempt.content_missing["sources"] == [
            ["chdbits", "126352"],
            ["ssd", "302480"],
        ]


@pytest.mark.asyncio
async def test_empty_file_list_untouched(db, tmp_path, monkeypatch) -> None:
    """旧适配器不上报文件清单：无证据，保守不动。"""
    async with db.session() as session:
        sub_id = await _grabbed_subscription(session, MediaKind.TV, 300, selected_seasons=[0, 1])
    _stub_query(monkeypatch, _completed_status(tmp_path, [], name="Show"))
    await _rescue_group(sub_id, _HASH, [(object(), object())])

    async with db.session() as session:
        wanted = await _wanted_map(session, sub_id)
        assert all(w.status == WantedStatus.GRABBED for w in wanted.values())


def test_observed_units_does_not_shift_site_season_pilot() -> None:
    """PR #1176 评审第 4 点：清单里的站点 S02E00 是特辑，不能被认成正片 (1, 12)。

    否则"包里有 E12"的错误结论会让核验放过真正缺的 E12。
    """
    from movieclaw_matcher.seasons import SeasonBlock, SeasonMapping

    mapping = SeasonMapping(blocks=(SeasonBlock(site_season=2, season=1, start=13, end=25),))
    files = _files("Show.S02E00.Special.mkv", "Show.S02E01.mkv")
    assert _observed_units(files, mapping) == {(2, 0), (1, 13)}
