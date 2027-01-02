"""接口工作量预算（docs/design/performance.md §3.2）：各端高频页面用到的接口，一次请求查几次库。

耗时随机器波动，查库次数不会。每个接口守两条：

- **不随数据量增长**：片库放大到 3 倍，查库次数不变——一旦谁在循环里补了一句查询，这里立刻变红；
- **不超预算**：``_BUDGET`` 是当前实测值。改动让它变少就顺手调小；
  确有必要变多，在 PR 里说明换来了什么。

查库之外的计算另守一条：剧越长，每多一集多做的事不能越来越多（``_PER_EPISODE``）。
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from movieclaw_api.core.config import get_settings
from movieclaw_api.settings.store import reset_setting_store
from movieclaw_db.crypto import reset_secret_box
from movieclaw_db.engine import Database, get_database
from movieclaw_db.models import (
    FileSource,
    LibraryFile,
    MediaEpisode,
    MediaItem,
    MediaMetadata,
    PlaybackState,
    RuleSet,
    Subscription,
    WantedItem,
    WantedStatus,
    utcnow,
)
from movieclaw_db.repositories.library_repo import LibraryRepository
from movieclaw_media.genres import genre_names

#: 正在处理第几次请求：只数这次请求自己发出的语句，启动任务、打开详情触发的后台预热都不算
_REQUEST: ContextVar[int] = ContextVar("budget_request", default=0)

_SMALL = 8
_LARGE = _SMALL * 3

#: 接口 → 一次请求的查库次数上限。``{movie}`` / ``{tv}`` 是库，``{film}`` / ``{show}`` 是条目
_BUDGET: dict[str, int] = {
    "/libraries?scope=all": 6,
    "/collections": 3,
    "/ui/preferences": 1,
    "/playback/up-next?limit=20": 9,
    "/playback/favorites?limit=20": 10,
    "/libraries/{movie}/items?limit=60": 11,
    "/libraries/{tv}/items?limit=60&badges=zh,atmos,hdr,progress,unwatched": 16,
    "/libraries/kinds/movie/items?limit=60": 11,
    "/libraries/kinds/tv/genres": 7,
    "/libraries/{movie}/facets": 12,
    "/libraries/{movie}/items/{film}": 15,
    "/libraries/{tv}/items/{show}": 16,
    "/libraries/{tv}/items/{show}/episodes?season_number=1": 9,
    "/search/library?q=预算": 14,
}

#: 三部剧的集数，等距：工作量与集数成正比时，两段的增量相等
_EPISODES = (40, 140, 240)
#: 会把一部剧的每一集都算一遍的接口
_PER_EPISODE = (
    "/libraries/{library}/items/{show}",
    "/libraries/{library}/items/{show}/episodes?season_number=1",
)


async def _seed(url: str, count: int) -> dict[str, int]:
    """电影、剧集各 ``count`` 部（剧集每部 ``count`` 集），全都刮削过、看到一半并收藏。

    元数据要给全：没刮削过的条目一打开详情就当场补刮，量到的不是用户日常的开销。
    """
    database = Database(url)
    try:
        async with database.session() as session:
            libraries = {
                kind: await LibraryRepository(session).create(
                    name=f"预算{kind}", kind=kind, root_paths=[f"/budget/{kind}"]
                )
                for kind in ("movie", "tv")
            }
            first: dict[str, int] = {}
            for kind, library in libraries.items():
                genres = sorted(genre_names(kind))
                for index in range(count):
                    item = MediaItem(
                        kind=kind,
                        tmdb_id=(1 if kind == "movie" else 2) * 10_000 + index,
                        title=f"预算{kind}{index:03}",
                        original_title=f"Budget {kind} {index:03}",
                        year=2024,
                    )
                    session.add(item)
                    await session.flush()
                    first.setdefault(kind, item.id)
                    now = utcnow()
                    session.add(
                        MediaMetadata(
                            media_item_id=item.id,
                            overview="简介",
                            genres=["剧情"],
                            genre_ids=[genres[index % len(genres)]],
                            runtime_minutes=100,
                            scraped_at=now,
                            scrape_language="zh-CN",
                        )
                    )
                    season = 1 if kind == "tv" else 0
                    for episode in range(1, count + 1) if kind == "tv" else [0]:
                        session.add(
                            LibraryFile(
                                library_id=library.id,
                                media_item_id=item.id,
                                season_number=season,
                                episode_number=episode,
                                file_path=f"/budget/{kind}/{index}-{episode}.mkv",
                                size_bytes=1000,
                                source=FileSource.SCANNED,
                            )
                        )
                        if kind == "tv":
                            session.add(
                                MediaEpisode(
                                    media_item_id=item.id,
                                    season_number=season,
                                    episode_number=episode,
                                    name=f"第 {episode} 集",
                                )
                            )
                    session.add(
                        PlaybackState(
                            member_id=0,
                            media_item_id=item.id,
                            season_number=season,
                            episode_number=season,
                            position_ms=60_000,
                            is_favorite=True,
                            favorited_at=now,
                            last_played_at=now - timedelta(minutes=index),
                        )
                    )
            await session.commit()
            await LibraryRepository(session).refresh_stats([x.id for x in libraries.values()])
            return {
                "movie": libraries["movie"].id,
                "tv": libraries["tv"].id,
                "film": first["movie"],
                "show": first["tv"],
            }
    finally:
        await database.dispose()


def _wait_for_search_index(path) -> None:
    """等搜索索引的待更新队列清空：队列里有东西时搜索会多走一段兜底查询，不是稳定状态。"""
    with closing(sqlite3.connect(path)) as connection:
        for _ in range(200):
            if not connection.execute("SELECT count(*) FROM library_search_dirty").fetchone()[0]:
                return
            time.sleep(0.05)
    raise AssertionError("搜索索引 10 秒内没有更新完")


@contextmanager
def _serving(tmp_path, monkeypatch, name: str):
    """全新数据库上的真应用，产出（客户端, 数据库地址, ``visit``）。

    ``visit(path)`` 打开两次并返回第二次的编号（``_REQUEST``）：第一次把进程内缓存热起来，
    第二次才是用户反复打开这一页的开销。
    """
    database = tmp_path / f"{name}.db"
    url = f"sqlite+aiosqlite:///{database}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / f".secret-{name}"))
    monkeypatch.setenv("METADATA_DIR", str(tmp_path / f"metadata-{name}"))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    # 开发机的 .env 可能带着 Key：有没有它详情页走的路径不同，也不该真去外网
    monkeypatch.setenv("TMDB_API_KEY", "")
    get_settings.cache_clear()
    reset_setting_store()
    reset_secret_box()

    from movieclaw_api.app import create_app

    try:
        app = create_app()
        serial = 0

        async def tagged(scope, receive, send) -> None:
            _REQUEST.set(serial)
            await app(scope, receive, send)

        with TestClient(tagged, base_url="http://testserver/api/v1") as client:
            admin = {"username": "admin", "password": "budget-password-2026"}
            assert client.post("/auth/bootstrap", json=admin).status_code == 200

            def visit(path: str) -> int:
                nonlocal serial
                _wait_for_search_index(database)
                for _ in range(2):
                    serial += 1
                    response = client.get(path)
                    assert response.status_code == 200, (path, response.text)
                return serial

            yield client, url, visit
    finally:
        reset_setting_store()
        reset_secret_box()
        get_settings.cache_clear()


@contextmanager
def _counting(visit):
    """产出 ``queries(path)``：打开一次这个接口要查几次库。"""
    owners: list[int] = []

    def record(*_args) -> None:
        owners.append(_REQUEST.get())

    engine = get_database().engine.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield lambda path: owners.count(visit(path))
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _measure(tmp_path, monkeypatch, count: int) -> dict[str, int]:
    with _serving(tmp_path, monkeypatch, f"budget{count}") as (_client, url, visit):
        ids = asyncio.run(_seed(url, count))
        with _counting(visit) as queries:
            return {path: queries(path.format(**ids)) for path in _BUDGET}


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        root = tmp_path_factory.mktemp("budgets")
        return tuple(_measure(root, patch, count) for count in (_SMALL, _LARGE))


@pytest.mark.parametrize("endpoint", _BUDGET)
def test_query_count_is_flat_and_within_budget(measured, endpoint):
    small, large = (counts[endpoint] for counts in measured)
    assert small == large, (
        f"{endpoint}：片库放大 3 倍，查库次数从 {small} 变成 {large}，多半是引入了 N+1"
    )
    assert large <= _BUDGET[endpoint], (
        f"{endpoint}：一次请求查库 {large} 次，超出预算 {_BUDGET[endpoint]} 次"
    )


async def _seed_downloads(url: str, numbers: range) -> None:
    """每个编号添一个电影库，外加一部正在下载的订阅（没指定库，按收藏范围自动选）。"""
    database = Database(url)
    try:
        async with database.session() as session:
            rule = RuleSet(name=f"规则{numbers.start}")
            session.add(rule)
            await session.flush()
            for number in numbers:
                title = f"下载中{number}"
                await LibraryRepository(session).create(
                    name=f"下载库{number}", kind="movie", root_paths=[f"/budget/download/{number}"]
                )
                item = MediaItem(
                    kind="movie", tmdb_id=40_000 + number, title=title, original_title=title
                )
                session.add(item)
                await session.flush()
                subscription = Subscription(
                    media_item_id=item.id, kind="movie", rule_set_id=rule.id
                )
                session.add(subscription)
                await session.flush()
                session.add(
                    WantedItem(
                        subscription_id=subscription.id,
                        media_item_id=item.id,
                        season_number=0,
                        episode_number=0,
                        status=WantedStatus.GRABBED,
                        info_hash=f"{number:040x}",
                    )
                )
            await session.commit()
    finally:
        await database.dispose()


def test_download_tasks_read_shared_settings_once(tmp_path, monkeypatch):
    """网页开着每 10 秒取一次下载任务：监听规则、库列表对所有任务都一样，不能每个任务各读一遍。"""
    tasks, health = "/downloaders/tasks", "/subscriptions/automation-readiness"
    with (
        _serving(tmp_path, monkeypatch, "downloads") as (client, url, visit),
        _counting(visit) as queries,
    ):
        asyncio.run(_seed_downloads(url, range(2)))
        few = {path: queries(path) for path in (tasks, health)}
        asyncio.run(_seed_downloads(url, range(2, 8)))
        many = {path: queries(path) for path in (tasks, health)}
        assert len(client.get(tasks).json()["data"]["items"]) == 8
    # 每部作品只该多出自己那两条：它的刮削档案、按它的档案选库
    assert many[tasks] - few[tasks] <= 6 * 2, (few, many)
    assert many[health] == few[health], (few, many)


async def _seed_long_shows(url: str) -> list[dict[str, int]]:
    """三部长度不同的剧，每集都看过、只在第一集换过音轨字幕（后面各集沿用）。

    观看记录与集数一样多，逐集找「沿用谁的选择」时最容易算成两两相乘。
    """
    tracks = [
        {"codec": "aac", "language": language, "title": None, "channels": 2, "default": index == 0}
        for index, language in enumerate(("jpn", "chi"))
    ]
    database = Database(url)
    try:
        async with database.session() as session:
            library = await LibraryRepository(session).create(
                name="长剧", kind="tv", root_paths=["/budget/long"]
            )
            shows = []
            for number, episodes in enumerate(_EPISODES, start=1):
                title = f"长剧{number}"
                item = MediaItem(
                    kind="tv", tmdb_id=30_000 + number, title=title, original_title=title
                )
                session.add(item)
                await session.flush()
                now = utcnow()
                session.add(MediaMetadata(media_item_id=item.id, scraped_at=now))
                for episode in range(1, episodes + 1):
                    unit = {
                        "media_item_id": item.id,
                        "season_number": 1,
                        "episode_number": episode,
                    }
                    session.add(
                        LibraryFile(
                            **unit,
                            library_id=library.id,
                            file_path=f"/budget/long/{number}/Season 1/{episode}.mkv",
                            size_bytes=1000,
                            source=FileSource.SCANNED,
                            audio_streams=tracks,
                            subtitle_streams=tracks,
                        )
                    )
                    session.add(MediaEpisode(**unit, name=f"第 {episode} 集"))
                    session.add(
                        PlaybackState(
                            **unit,
                            member_id=0,
                            audio_track="embedded:1" if episode == 1 else None,
                            subtitle_track="embedded:1" if episode == 1 else None,
                            last_played_at=now - timedelta(minutes=episode),
                        )
                    )
                shows.append({"library": library.id, "show": item.id})
            await session.commit()
            await LibraryRepository(session).refresh_stats([library.id])
            return shows
    finally:
        await database.dispose()


def test_long_show_costs_the_same_for_every_extra_episode(tmp_path, monkeypatch):
    """数函数调用次数：逐集的活里只要夹着一段「把全部观看记录再扫一遍」，后一段就会明显比前一段贵。"""
    with _serving(tmp_path, monkeypatch, "long") as (client, url, visit):
        shows = asyncio.run(_seed_long_shows(url))
        calls: Counter[int] = Counter()

        def count(_frame, event_name: str, _arg) -> None:
            if event_name in ("call", "c_call"):
                calls[_REQUEST.get()] += 1

        # 只数事件循环线程：它被占住，别的请求就都在等
        client.portal.call(sys.setprofile, count)
        try:
            for endpoint in _PER_EPISODE:
                short, middle, long = (calls[visit(endpoint.format(**show))] for show in shows)
                assert long - middle <= (middle - short) * 1.1, (
                    f"{endpoint}：{_EPISODES} 集各调用函数 {short}、{middle}、{long} 次，"
                    "剧越长每集越贵，多半是逐集的循环里又扫了一遍全部记录"
                )
        finally:
            client.portal.call(sys.setprofile, None)
