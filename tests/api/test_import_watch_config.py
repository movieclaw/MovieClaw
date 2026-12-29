"""监听导入规则保存时校验的专项测试——聚焦 auto + hardlink 的同盘检测口径。

同盘检测只覆盖**路由可达**的库（声明收藏范围的库 + 默认库，与 route()
及 docs/design/library-routing.md 2.3 同一口径）：无声明且非默认的库
（典型如跨盘的 strm 归档库）路由永远不会选中，不该有资格否决规则创建
（issue #79 的误伤正源于此）。

同盘判定走真实 link 探针 ``probe_hardlink``（不比 st_dev——极空间 kufs
等自研 FUSE 上 st_dev 不一致但 link 能成）。现有测试的目录全在 tmp 下、
探针恒为同盘，跨盘分支天然测不到——这里把探针在被测模块的命名空间内
替换为按路径前缀返回三态结论的桩，目录布局直接复用 issue 的真实场景
（/video 与 /strm 两块盘）。
"""
from __future__ import annotations

import pytest
import pytest_asyncio

from movieclaw_api.core.config import get_settings
from movieclaw_api.exceptions import BadRequestException
from movieclaw_api.services import import_watch_config
from movieclaw_api.services.import_watch_config import ImportWatchConfigService
from movieclaw_db.engine import dispose_db, get_database, init_db
from movieclaw_db.migrations import run_migrations
from movieclaw_db.repositories.library_repo import LibraryRepository


@pytest_asyncio.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'watch.db'}")
    get_settings.cache_clear()
    init_db(get_settings().database_url, echo=False)
    await run_migrations()
    yield get_database()
    await dispose_db()
    get_settings.cache_clear()


def _fake_probe(verdicts: dict[str, bool | None]):
    """按**目标路径**前缀返回三态结论的探针桩；源目录视为始终可用。

    源目录不可用（探针恒返回 None）的场景由 ``disk_unavailable`` 夹具单独
    覆盖，这里只模拟"源 OK、落点各在不同盘"的布局。
    """

    def probe(source_dir, target_dir):  # noqa: ANN001 -- 与 probe_hardlink 签名对齐即可
        p = str(target_dir).rstrip("/")
        for prefix, verdict in verdicts.items():
            root = prefix.rstrip("/")
            if p == root or p.startswith(root + "/"):
                return verdict
        raise AssertionError(f"探针桩未覆盖目标路径：{p}")

    return probe


@pytest.fixture
def two_disks(monkeypatch):
    """issue #79 的存储布局：/video 与 /strm 是两块不同的盘。"""
    monkeypatch.setattr(
        import_watch_config, "probe_hardlink", _fake_probe({"/video": True, "/strm": False})
    )


@pytest.fixture
def disk_unavailable(monkeypatch):
    """目录未就绪（挂载中/不可写）：探针对任何落点都给不出结论。"""
    monkeypatch.setattr(import_watch_config, "probe_hardlink", lambda *_: None)


async def _make_library(db, *, name: str, root: str, kind="movie", match_rules=None):
    async with db.session() as session:
        row = await LibraryRepository(session).create(
            name=name, kind=kind, root_paths=[root], match_rules=match_rules or []
        )
        await session.refresh(row)
        return row


_US_RULE = [{"field": "origin_countries", "op": "any_of", "values": ["US"]}]


async def test_cross_disk_unroutable_library_allowed(db, two_disks):
    """issue #79 场景：跨盘库无收藏范围且非默认——路由不可达，不参与
    同盘检测，auto 硬链规则应能创建。"""
    # 第一个库自动成为默认库（同盘），strm 归档库随后创建（跨盘、不可路由）
    await _make_library(db, name="MR电影", root="/video/MR/电影")
    await _make_library(db, name="strm库", root="/strm/video/电影")
    async with db.session() as session:
        rule = await ImportWatchConfigService(session).create(
            source_path="/video/MP", strategy="hardlink", library_id=None, kind="movie"
        )
        assert rule.id is not None
        assert rule.kind == "movie"


async def test_cross_disk_declared_library_rejected(db, two_disks):
    """跨盘库声明了收藏范围——路由可达，必须拦截，且文案讲明成因。"""
    await _make_library(db, name="MR电影", root="/video/MR/电影")
    await _make_library(db, name="strm库", root="/strm/video/电影", match_rules=_US_RULE)
    async with db.session() as session:
        with pytest.raises(BadRequestException) as exc:
            await ImportWatchConfigService(session).create(
                source_path="/video/MP", strategy="hardlink", library_id=None, kind="movie"
            )
    assert "strm库" in str(exc.value)
    assert "声明了收藏范围" in str(exc.value)


async def test_cross_disk_default_library_rejected(db, two_disks):
    """跨盘库恰是该类型默认库——路由兜底会落到它，必须拦截并讲明成因。"""
    await _make_library(db, name="strm库", root="/strm/video/电影")  # 首库自动成默认
    async with db.session() as session:
        with pytest.raises(BadRequestException) as exc:
            await ImportWatchConfigService(session).create(
                source_path="/video/MP", strategy="hardlink", library_id=None, kind="movie"
            )
    assert "strm库" in str(exc.value)
    assert "默认库" in str(exc.value)


async def test_copy_strategy_skips_disk_check(db, two_disks):
    """复制策略不做同盘检测：跨盘的可路由库不影响 copy 规则创建。"""
    await _make_library(db, name="strm库", root="/strm/video/电影", match_rules=_US_RULE)
    async with db.session() as session:
        rule = await ImportWatchConfigService(session).create(
            source_path="/video/MP", strategy="copy", library_id=None, kind="movie"
        )
        assert rule.id is not None


async def test_custom_target_same_disk_allowed(db, monkeypatch):
    """自定义目录规则：探针判同盘（True）→ 硬链规则可创建。"""
    monkeypatch.setattr(import_watch_config, "probe_hardlink", _fake_probe({"/video": True}))
    await _make_library(db, name="MR电影", root="/video/MR/电影")
    async with db.session() as session:
        rule = await ImportWatchConfigService(session).create(
            source_path="/video/MP",
            strategy="hardlink",
            library_id=None,
            kind="movie",
            target_path="/video/整理",
        )
        assert rule.target_path == "/video/整理"


async def test_custom_target_cross_disk_rejected(db, two_disks):
    """自定义目录规则：探针判跨盘（False / EXDEV）→ 报 targetFilesystemMismatch。"""
    await _make_library(db, name="MR电影", root="/video/MR/电影")
    async with db.session() as session:
        with pytest.raises(BadRequestException) as exc:
            await ImportWatchConfigService(session).create(
                source_path="/video/MP",
                strategy="hardlink",
                library_id=None,
                kind="movie",
                target_path="/strm/整理",
            )
    assert "/video/MP" in str(exc.value) and "/strm/整理" in str(exc.value)


async def test_cross_disk_library_rejected_via_library_rule(db, two_disks):
    """指定库规则：目标库跨盘 → 报 libraryFilesystemMismatch 并点名库名。"""
    lib = await _make_library(db, name="strm库", root="/strm/video/电影")
    async with db.session() as session:
        with pytest.raises(BadRequestException) as exc:
            await ImportWatchConfigService(session).create(
                source_path="/video/MP", strategy="hardlink", library_id=lib.id
            )
    assert "strm库" in str(exc.value)


async def test_disk_unavailable_skips_check(db, disk_unavailable):
    """目录未就绪（探针 None）：跳过同盘检测、不拒绝规则，留搬运失败兜底。

    布局故意做成"若能判断就是跨盘"——确保放行是因为**无法判断**而非误判同盘。
    """
    await _make_library(db, name="MR电影", root="/video/MR/电影")
    await _make_library(db, name="strm库", root="/strm/video/电影", match_rules=_US_RULE)
    async with db.session() as session:
        rule = await ImportWatchConfigService(session).create(
            source_path="/video/MP",
            strategy="hardlink",
            library_id=None,
            kind="movie",
        )
        assert rule.id is not None

    # 自定义目录落点不可用：同样跳过
    async with db.session() as session:
        rule = await ImportWatchConfigService(session).create(
            source_path="/video/MP2",
            strategy="hardlink",
            library_id=None,
            kind="tv",
            target_path="/strm/剧集",
        )
        assert rule.target_path == "/strm/剧集"
