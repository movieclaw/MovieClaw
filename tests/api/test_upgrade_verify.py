"""洗版入库验证测试（quality-upgrade.md §6.3/§7）：实测确认、证伪排除、
熔断、旧版本回收站、旧任务清理通道、手工升级路径。"""

from __future__ import annotations

import os
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlmodel import select

from movieclaw_api.core.config import get_settings
from movieclaw_api.services.download_sources import record_source
from movieclaw_api.services.subscription.wanted_fulfillment import close_fulfilled_wanted
from movieclaw_db.engine import dispose_db, get_database, init_db
from movieclaw_db.migrations import run_migrations
from movieclaw_db.models import (
    DownloadAttemptStatus,
    FileSource,
    FileState,
    LibraryFile,
    MediaItem,
    RuleSet,
    Subscription,
    SubscriptionActivity,
    SubscriptionDownloadAttempt,
    SystemNotice,
    WantedItem,
    WantedStatus,
    utcnow,
)
from movieclaw_db.repositories.library_repo import LibraryRepository


def _write_seeded(path, data: bytes) -> None:
    """写测试文件并挂一个硬链接副本，模拟推荐的硬链入库形态（st_nlink ≥ 2）。

    做种保护上线后（§7.1：唯一硬链接绝不改名），回收站相关断言都以
    硬链形态为前提；单链接（原地下载/复制导入）的行为由专门用例覆盖。
    """
    path.write_bytes(data)
    seed_dir = path.parent / ".seed-copies"
    seed_dir.mkdir(exist_ok=True)
    os.link(path, seed_dir / f"{len(list(seed_dir.iterdir()))}-{path.name}")


_WEBDL = {"resolution": "1080p", "media_source": "WEB-DL"}


@pytest_asyncio.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'verify.db'}")
    get_settings.cache_clear()
    init_db(get_settings().database_url, echo=False)
    await run_migrations()
    yield get_database()
    await dispose_db()
    get_settings.cache_clear()


async def _seed(db, tmp_path, *, quality=_WEBDL, old_hash="old1", rule_spec=None):
    """库(真实 tmp 根)/条目/订阅/imported 工单 + 旧版本物理文件。"""
    root = tmp_path / "tv"
    root.mkdir(exist_ok=True)
    old_file = root / "Testshow.S01E01.1080p.WEB-DL.mkv"
    _write_seeded(old_file, b"old")
    async with db.session() as session:
        library = await LibraryRepository(session).create(
            name="剧集库", kind="tv", root_paths=[str(root)]
        )
        item = MediaItem(
            kind="tv", tmdb_id=200, title="测试剧集", original_title="Testshow", year=2024,
            aliases=["Testshow"],
        )
        rule_set = RuleSet(name="默认", spec=rule_spec or {"upgrade_source": "remux"})
        session.add_all([item, rule_set])
        await session.commit()
        await session.refresh(item)
        await session.refresh(rule_set)
        sub = Subscription(
            media_item_id=item.id, kind="tv", rule_set_id=rule_set.id, library_id=library.id
        )
        session.add(sub)
        await session.commit()
        await session.refresh(sub)
        wanted = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=1,
            status=WantedStatus.IMPORTED,
            quality=quality,
            info_hash=old_hash,
            imported_at=utcnow(),
        )
        session.add(wanted)
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=item.id,
                season_number=1,
                episode_number=1,
                file_path=str(old_file),
                size_bytes=3,
                source=FileSource.IMPORTED,
                resolution="1080p",
                media_source="WEB-DL",
                bit_rate=5_000_000,
            )
        )
        # 旧版本对应的下载 attempt（洗版确认后应进清理通道）
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub.id,
                info_hash=old_hash,
                units=[[1, 1]],
                quality=_WEBDL,
                status=DownloadAttemptStatus.COMPLETED,
                last_progress_at=utcnow(),
            )
        )
        await session.commit()
        await session.refresh(wanted)
        return library, item.id, sub.id, wanted.id, root, old_file


async def _add_upgrade_delivery(
    db, sub_id, item_id, library_id, root, *, claimed_quality, probed, new_hash="new1"
):
    """模拟洗版 attempt + 其下载文件入库：新 library_file 行 + attempt。"""
    new_file = root / "Testshow.S01E01.1080p.REMUX.mkv"
    _write_seeded(new_file, b"new-version")
    async with db.session() as session:
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub_id,
                info_hash=new_hash,
                site_id="site-a",
                torrent_id="up1",
                units=[[1, 1]],
                quality=claimed_quality,
                purpose="upgrade",
                status=DownloadAttemptStatus.COMPLETED,
                last_progress_at=utcnow(),
            )
        )
        session.add(
            LibraryFile(
                library_id=library_id,
                media_item_id=item_id,
                season_number=1,
                episode_number=1,
                file_path=str(new_file),
                size_bytes=11,
                source=FileSource.IMPORTED,
                site_id="site-a",
                torrent_id="up1",
                **probed,
            )
        )
        await session.commit()
    return new_file


@pytest.mark.asyncio
async def test_confirm_upgrade_replaces_old_and_chains_cleanup(db, tmp_path):
    """实测确认：快照刷新、info_hash 切换、旧文件进回收站、旧 attempt 进
    清理通道、UPGRADED 活动。"""
    library, item_id, sub_id, wanted_id, root, old_file = await _seed(db, tmp_path)
    await _add_upgrade_delivery(
        db, sub_id, item_id, library.id, root,
        claimed_quality={"resolution": "1080p", "media_source": "Blu-ray", "remux": True},
        probed={"resolution": "1080p", "bit_rate": 30_000_000},
    )
    async with db.session() as session:
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.quality["remux"] is True
        assert wanted.quality["media_source"] == "Blu-ray"
        assert wanted.info_hash == "new1"
        assert wanted.upgrade_verify_failures == 0
        # 旧文件物理移入回收站
        assert not old_file.exists()
        assert (root / ".movieclaw-trash").is_dir()
        assert len(list((root / ".movieclaw-trash").iterdir())) == 1
        # 旧 attempt 进入清理通道，新 attempt 完结并记录替换关系
        old_attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "old1"
                )
            )
        ).scalar_one()
        new_attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "new1"
                )
            )
        ).scalar_one()
        assert old_attempt.status == DownloadAttemptStatus.CLEANUP_PENDING
        assert new_attempt.status == DownloadAttemptStatus.IMPORTED
        assert new_attempt.replaces_attempt_id == old_attempt.id
        # 活动
        acts = list(
            (
                await session.execute(
                    select(SubscriptionActivity).where(
                        SubscriptionActivity.type == "upgraded"
                    )
                )
            ).scalars()
        )
        assert len(acts) == 1
        assert "1080p WEB-DL → 1080p Remux" in acts[0].message


@pytest.mark.asyncio
async def test_refuted_upgrade_trashes_new_file_and_excludes(db, tmp_path):
    """证伪：标称 Remux 实测仍是 WEB-DL 档 → 新文件进回收站、旧文件不动、
    attempt=FAILED、熔断计数 +1、UPGRADE_VERIFY_FAILED 活动。"""
    library, item_id, sub_id, wanted_id, root, old_file = await _seed(db, tmp_path)
    new_file = await _add_upgrade_delivery(
        db, sub_id, item_id, library.id, root,
        # 纯分辨率虚标：标称 2160p WEB-DL，实测 1080p → 与基线同档，证伪
        # （片源声明如实采信是 §4.2 明确接受的残余风险，不在证伪范围）
        claimed_quality={"resolution": "2160p", "media_source": "WEB-DL"},
        probed={"resolution": "1080p", "bit_rate": 6_000_000},
    )
    async with db.session() as session:
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.quality == _WEBDL  # 基线不动
        assert wanted.info_hash == "old1"
        assert wanted.upgrade_verify_failures == 1
        assert old_file.exists()  # 旧版本原样在位
        assert not new_file.exists()  # 证伪文件移入回收站
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "new1"
                )
            )
        ).scalar_one()
        assert attempt.status == DownloadAttemptStatus.FAILED
        acts = list(
            (
                await session.execute(
                    select(SubscriptionActivity).where(
                        SubscriptionActivity.type == "upgrade_verify_failed"
                    )
                )
            ).scalars()
        )
        assert len(acts) == 1
        assert "实测" in acts[0].message


@pytest.mark.asyncio
async def test_third_refutation_fuses_and_notices(db, tmp_path):
    """连续第 3 次证伪：转入 30 天冷却 + system_notice。"""
    library, item_id, sub_id, wanted_id, root, _old = await _seed(db, tmp_path)
    async with db.session() as session:
        wanted = await session.get(WantedItem, wanted_id)
        wanted.upgrade_verify_failures = 2
        await session.commit()
    await _add_upgrade_delivery(
        db, sub_id, item_id, library.id, root,
        claimed_quality={"resolution": "2160p", "media_source": "WEB-DL"},
        probed={"resolution": "1080p", "bit_rate": 6_000_000},
    )
    async with db.session() as session:
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.upgrade_verify_failures == 3
        assert wanted.next_search_at is not None
        assert (wanted.next_search_at - utcnow()).days >= 29
        notice = (
            await session.execute(
                select(SystemNotice).where(
                    SystemNotice.dedupe_key == f"subscription.upgrade:{sub_id}:1:1"
                )
            )
        ).scalar_one()
        assert "连续 3 次" in notice.message


@pytest.mark.asyncio
async def test_manual_better_file_confirms_without_attempt(db, tmp_path):
    """手工塞入更优文件（无 attempt）：实测为证同样确认，快照刷新、旧文件
    进回收站、info_hash 保持（没有新种子可关联）。"""
    library, item_id, sub_id, wanted_id, root, old_file = await _seed(db, tmp_path)
    manual = root / "Testshow.S01E01.2160p.WEB-DL.mkv"
    _write_seeded(manual, b"manual-4k")
    async with db.session() as session:
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=item_id,
                season_number=1,
                episode_number=1,
                file_path=str(manual),
                size_bytes=9,
                source=FileSource.SCANNED,
                resolution="2160p",
                media_source="WEB-DL",
                bit_rate=20_000_000,
            )
        )
        await session.commit()
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.quality["resolution"] == "2160p"
        assert wanted.info_hash == "old1"  # 无新 attempt 可关联，保持
        assert not old_file.exists() and manual.exists()


@pytest.mark.asyncio
async def test_equal_manual_file_only_collected(db, tmp_path):
    """手工塞入同档文件：仅收编为多版本，不动快照、不触发任何洗版活动。"""
    library, item_id, _sub, wanted_id, root, old_file = await _seed(db, tmp_path)
    dup = root / "Testshow.S01E01.1080p.WEB-DL.DUP.mkv"
    _write_seeded(dup, b"dup")
    async with db.session() as session:
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=item_id,
                season_number=1,
                episode_number=1,
                file_path=str(dup),
                size_bytes=3,
                source=FileSource.SCANNED,
                resolution="1080p",
                media_source="WEB-DL",
                bit_rate=5_000_000,
            )
        )
        await session.commit()
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.quality == _WEBDL
        assert old_file.exists() and dup.exists()  # 两个版本都保留
        acts = list(
            (
                await session.execute(
                    select(SubscriptionActivity).where(
                        SubscriptionActivity.type.in_(("upgraded", "upgrade_verify_failed"))  # type: ignore[attr-defined]
                    )
                )
            ).scalars()
        )
        assert acts == []


@pytest.mark.asyncio
async def test_no_upgrade_rule_never_touches_files(db, tmp_path):
    """未开洗版的规则组：手工塞入更优文件只静默刷新基线，绝不移动/删除
    任何文件（删除性动作必须有洗版目标这个显式 opt-in）。"""
    library, item_id, _sub, wanted_id, root, old_file = await _seed(db, tmp_path)
    async with db.session() as session:
        rule_set = (await session.execute(select(RuleSet))).scalar_one()
        rule_set.spec = {}  # 关掉洗版
        await session.commit()
    better = root / "Testshow.S01E01.2160p.WEB-DL.mkv"
    _write_seeded(better, b"manual-4k")
    async with db.session() as session:
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=item_id,
                season_number=1,
                episode_number=1,
                file_path=str(better),
                size_bytes=9,
                source=FileSource.SCANNED,
                resolution="2160p",
                media_source="WEB-DL",
                bit_rate=20_000_000,
            )
        )
        await session.commit()
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.quality["resolution"] == "2160p"  # 基线静默刷新
        assert old_file.exists() and better.exists()  # 两份文件都原地不动
        assert not (root / ".movieclaw-trash").exists()
        acts = list(
            (
                await session.execute(
                    select(SubscriptionActivity).where(
                        SubscriptionActivity.type.in_(("upgraded", "upgrade_verify_failed"))  # type: ignore[attr-defined]
                    )
                )
            ).scalars()
        )
        assert acts == []


@pytest.mark.asyncio
async def test_mixed_attempt_gap_unit_not_refuted(db, tmp_path):
    """混合投递（purpose=upgrade 的 attempt 同时覆盖缺口单元）：靠这次投递
    才入库的缺口单元不能走证伪分支——判据是单元入库时间晚于 attempt 创建。"""
    from datetime import timedelta as _td

    library, item_id, sub_id, wanted_id, root, _old = await _seed(db, tmp_path)
    async with db.session() as session:
        wanted = await session.get(WantedItem, wanted_id)
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "old1"
                )
            )
        ).scalar_one()
        # 模拟：attempt 是混合洗版投递，单元靠它入库（imported_at 晚于 attempt）
        attempt.purpose = "upgrade"
        attempt.created_at = utcnow() - _td(minutes=10)
        wanted.imported_at = utcnow()
        await session.commit()
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "old1"
                )
            )
        ).scalar_one()
        assert wanted.upgrade_verify_failures == 0  # 没有被误证伪
        assert attempt.status == DownloadAttemptStatus.COMPLETED  # 未被打成 FAILED


@pytest.mark.asyncio
async def test_honest_resource_superseded_is_cancelled_not_refuted(db, tmp_path):
    """诚实资源被抢先 ≠ 证伪：下载期间基线被手工入库的更优版本刷高，
    洗版结果落地时已不再需要——attempt 收口为 CANCELLED，不计熔断、
    不进排除清单、不写证伪活动。"""
    library, item_id, sub_id, wanted_id, root, old_file = await _seed(db, tmp_path)
    async with db.session() as session:
        # 基线已被手工 Remux 抢先刷高
        wanted = await session.get(WantedItem, wanted_id)
        wanted.quality = {"resolution": "1080p", "media_source": "Blu-ray", "remux": True}
        await session.commit()
    # 洗版 attempt 诚实交付了它声称的 Blu-ray 重编码（低于新基线但符合声称）
    new_file = await _add_upgrade_delivery(
        db, sub_id, item_id, library.id, root,
        claimed_quality={"resolution": "1080p", "media_source": "Blu-ray"},
        probed={"resolution": "1080p", "bit_rate": 15_000_000},
    )
    async with db.session() as session:
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.upgrade_verify_failures == 0  # 不计熔断
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "new1"
                )
            )
        ).scalar_one()
        assert attempt.status == DownloadAttemptStatus.CANCELLED  # 不是 FAILED
        assert "抢先" in (attempt.cleanup_note or "")
        assert not new_file.exists()  # 不需要的结果仍进回收站
        acts = list(
            (
                await session.execute(
                    select(SubscriptionActivity).where(
                        SubscriptionActivity.type == "upgrade_verify_failed"
                    )
                )
            ).scalars()
        )
        assert acts == []  # 没有错误的证伪指控


@pytest.mark.asyncio
async def test_pack_confirm_retains_extra_old_attempts(db, tmp_path):
    """整季包一次替换多个来源不同的旧单集：replaces 指针只能指一个，
    其余旧 attempt 保守 RETAINED（绝不悬空 CLEANUP_PENDING 等不到清理）。"""
    library, item_id, sub_id, _w1, root, _old1 = await _seed(db, tmp_path)
    # 第二个单元 E02：独立旧文件 + 独立旧 attempt（old2）
    old_file2 = root / "Testshow.S01E02.1080p.WEB-DL.mkv"
    _write_seeded(old_file2, b"old2")
    async with db.session() as session:
        session.add(
            WantedItem(
                subscription_id=sub_id,
                media_item_id=item_id,
                season_number=1,
                episode_number=2,
                status=WantedStatus.IMPORTED,
                quality=_WEBDL,
                info_hash="old2",
                imported_at=utcnow(),
            )
        )
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=item_id,
                season_number=1,
                episode_number=2,
                file_path=str(old_file2),
                size_bytes=4,
                source=FileSource.IMPORTED,
                resolution="1080p",
                media_source="WEB-DL",
                bit_rate=5_000_000,
            )
        )
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub_id,
                info_hash="old2",
                units=[[1, 2]],
                quality=_WEBDL,
                status=DownloadAttemptStatus.COMPLETED,
                last_progress_at=utcnow(),
            )
        )
        # 整季包洗版 attempt 覆盖 E01+E02，两个新文件已入库
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub_id,
                info_hash="packhash",
                site_id="site-a",
                torrent_id="pack1",
                units=[[1, 1], [1, 2]],
                quality={"resolution": "1080p", "media_source": "Blu-ray", "remux": True},
                purpose="upgrade",
                status=DownloadAttemptStatus.COMPLETED,
                last_progress_at=utcnow(),
            )
        )
        for episode in (1, 2):
            new_file = root / f"Testshow.S01E0{episode}.REMUX.mkv"
            _write_seeded(new_file, b"remux")
            session.add(
                LibraryFile(
                    library_id=library.id,
                    media_item_id=item_id,
                    season_number=1,
                    episode_number=episode,
                    file_path=str(new_file),
                    size_bytes=5,
                    source=FileSource.IMPORTED,
                    site_id="site-a",
                    torrent_id="pack1",
                    resolution="1080p",
                    bit_rate=30_000_000,
                )
            )
        await session.commit()
        await close_fulfilled_wanted(session, item_id)
        old1 = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "old1"
                )
            )
        ).scalar_one()
        old2 = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "old2"
                )
            )
        ).scalar_one()
        statuses = {old1.status, old2.status}
        # 一个走清理通道（被 replaces 指针指到），另一个保守保留
        assert DownloadAttemptStatus.CLEANUP_PENDING in statuses
        assert DownloadAttemptStatus.RETAINED in statuses


@pytest.mark.asyncio
async def test_trash_failure_keeps_ledger_row(db, tmp_path, monkeypatch):
    """回收站移动失败：台账行必须保留（行删了文件还在，扫描会把它当新
    文件重新收编，台账必须与磁盘一致）。"""
    import shutil as _shutil

    library, item_id, sub_id, wanted_id, root, old_file = await _seed(db, tmp_path)
    await _add_upgrade_delivery(
        db, sub_id, item_id, library.id, root,
        claimed_quality={"resolution": "1080p", "media_source": "Blu-ray", "remux": True},
        probed={"resolution": "1080p", "bit_rate": 30_000_000},
    )

    def broken_move(*args, **kwargs):
        raise OSError("模拟移动失败")

    monkeypatch.setattr(_shutil, "move", broken_move)
    async with db.session() as session:
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.quality["remux"] is True  # 升级本身确认
        assert old_file.exists()  # 移动失败，文件在原位
        rows = list(
            (
                await session.execute(
                    select(LibraryFile).where(LibraryFile.media_item_id == item_id)
                )
            ).scalars()
        )
        # 旧文件的台账行保留（与磁盘一致），新文件行在位
        assert {r.file_path for r in rows} >= {str(old_file)}


@pytest.mark.asyncio
async def test_refuted_residue_file_quarantined_not_reborn(db, tmp_path):
    """证伪残留文件（FAILED attempt 的来源）重新出现在台账时：隔离清理，
    绝不参与最优选择——否则会借文件名解析"重生"为手工升级。"""
    library, item_id, sub_id, wanted_id, root, old_file = await _seed(db, tmp_path)
    residue = root / "Testshow.S01E01.FAKE.REMUX.mkv"
    _write_seeded(residue, b"fake")
    async with db.session() as session:
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub_id,
                info_hash="fakehash",
                site_id="site-a",
                torrent_id="fake1",
                units=[[1, 1]],
                quality={"resolution": "2160p", "media_source": "WEB-DL"},
                purpose="upgrade",
                status=DownloadAttemptStatus.FAILED,
                last_progress_at=utcnow(),
            )
        )
        residue_row = LibraryFile(
            library_id=library.id,
            media_item_id=item_id,
            season_number=1,
            episode_number=1,
            file_path=str(residue),
            size_bytes=4,
            source=FileSource.IMPORTED,
            site_id="site-a",
            torrent_id="fake1",
            resolution="1080p",
            media_source="Blu-ray",  # 文件名/来源声称高档——不能被采信
            bit_rate=6_000_000,
        )
        session.add(residue_row)
        await session.flush()
        # 入库同时把来源记进下载领域的来源记录（library-boundary.md §5），洗版验证从那里读
        await record_source(
            session,
            residue_row.id,
            info_hash="fakehash",
            downloader_id=None,
            site_id="site-a",
            torrent_id="fake1",
        )
        await session.commit()
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.quality == _WEBDL  # 基线纹丝不动
        assert not residue.exists()  # 残留文件被隔离进回收站
        assert old_file.exists()


@pytest.mark.asyncio
async def test_failed_source_better_file_is_not_quarantined(db, tmp_path):
    """整季包某集被证伪后，同来源的另一集实测严格更优（4K 洗 1080p）
    不能被连坐隔离：应正常走确认升级，旧 1080p 进回收站。"""
    library, item_id, sub_id, wanted_id, root, old_file = await _seed(db, tmp_path)
    upgrade_file = root / "Testshow.S01E01.2160p.WEB-DL.mkv"
    _write_seeded(upgrade_file, b"real4k")
    async with db.session() as session:
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub_id,
                info_hash="packhash",
                site_id="site-a",
                torrent_id="pack1",
                units=[[1, 1]],
                quality={"resolution": "2160p", "media_source": "WEB-DL"},
                purpose="upgrade",
                status=DownloadAttemptStatus.FAILED,
                last_progress_at=utcnow(),
            )
        )
        row = LibraryFile(
            library_id=library.id,
            media_item_id=item_id,
            season_number=1,
            episode_number=1,
            file_path=str(upgrade_file),
            size_bytes=6,
            source=FileSource.IMPORTED,
            site_id="site-a",
            torrent_id="pack1",
            resolution="2160p",
            media_source="WEB-DL",
            bit_rate=20_000_000,
        )
        session.add(row)
        await session.flush()
        await record_source(
            session,
            row.id,
            info_hash="packhash",
            downloader_id=None,
            site_id="site-a",
            torrent_id="pack1",
        )
        await session.commit()
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.quality["resolution"] == "2160p"
        assert not old_file.exists()
        assert upgrade_file.exists()


@pytest.mark.asyncio
async def test_pack_attempt_imported_only_after_all_units_confirmed(db, tmp_path):
    """整季包分批入库：第一集确认后 attempt 不能提前收口为 IMPORTED，
    否则后续集验证丢失投递定格的快照信息并脱离 attempt 追踪。"""
    library, item_id, sub_id, _wanted_id, root, _old1 = await _seed(db, tmp_path)
    new1 = root / "Testshow.S01E01.2160p.WEB-DL.mkv"
    _write_seeded(new1, b"new1")
    old2 = root / "Testshow.S01E02.1080p.WEB-DL.mkv"
    _write_seeded(old2, b"old2")
    async with db.session() as session:
        session.add(
            WantedItem(
                subscription_id=sub_id,
                media_item_id=item_id,
                season_number=1,
                episode_number=2,
                status=WantedStatus.IMPORTED,
                quality=_WEBDL,
                info_hash="old2",
                imported_at=utcnow(),
            )
        )
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=item_id,
                season_number=1,
                episode_number=2,
                file_path=str(old2),
                size_bytes=4,
                source=FileSource.IMPORTED,
                resolution="1080p",
                media_source="WEB-DL",
                bit_rate=5_000_000,
                created_at=utcnow() - timedelta(minutes=5),
            )
        )
        session.add(
            SubscriptionDownloadAttempt(
                subscription_id=sub_id,
                info_hash="pack1",
                site_id="site-a",
                torrent_id="pack1",
                units=[[1, 1], [1, 2]],
                quality={"resolution": "2160p", "media_source": "WEB-DL"},
                purpose="upgrade",
                status=DownloadAttemptStatus.COMPLETED,
                last_progress_at=utcnow(),
            )
        )
        row1 = LibraryFile(
            library_id=library.id,
            media_item_id=item_id,
            season_number=1,
            episode_number=1,
            file_path=str(new1),
            size_bytes=6,
            source=FileSource.IMPORTED,
            site_id="site-a",
            torrent_id="pack1",
            resolution="2160p",
            media_source="WEB-DL",
            bit_rate=20_000_000,
        )
        session.add(row1)
        await session.flush()
        await record_source(
            session,
            row1.id,
            info_hash="pack1",
            downloader_id=None,
            site_id="site-a",
            torrent_id="pack1",
        )
        await session.commit()
        await close_fulfilled_wanted(session, item_id)
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "pack1"
                )
            )
        ).scalar_one()
        assert attempt.status == DownloadAttemptStatus.COMPLETED
        assert old2.exists()
        # 第二集到齐并确认后，整包 attempt 才收口
        new2 = root / "Testshow.S01E02.2160p.WEB-DL.mkv"
        _write_seeded(new2, b"new2")
        row2 = LibraryFile(
            library_id=library.id,
            media_item_id=item_id,
            season_number=1,
            episode_number=2,
            file_path=str(new2),
            size_bytes=6,
            source=FileSource.IMPORTED,
            site_id="site-a",
            torrent_id="pack1",
            resolution="2160p",
            media_source="WEB-DL",
            bit_rate=20_000_000,
        )
        session.add(row2)
        await session.flush()
        await record_source(
            session,
            row2.id,
            info_hash="pack1",
            downloader_id=None,
            site_id="site-a",
            torrent_id="pack1",
        )
        await session.commit()
        await close_fulfilled_wanted(session, item_id)
        await session.refresh(attempt)
        assert attempt.status == DownloadAttemptStatus.IMPORTED
        assert not old2.exists()


def test_renamed_file_snapshot_keeps_release_name_attributes():
    """整理改名后快照从入库原始发布名补齐平台/编码等名称维度。"""
    from movieclaw_api.services.library.quality import snapshot_from_file

    row = LibraryFile(
        library_id=1,
        media_item_id=1,
        season_number=2,
        episode_number=2,
        file_path="/tv/信号 (2016)/Season 02/信号 (2016) - S02E02 - 2160p.mkv",
        release_name="Signal.S02E02.2016.2160p.HMAX.WEB-DL.H.264.DDP2.0",
        resolution="2160p",
        media_source="WEB-DL",
        bit_rate=16_000_000,
        source=FileSource.IMPORTED,
    )
    snapshot = snapshot_from_file(row, None)
    assert snapshot.resolution == "2160p"
    assert snapshot.platforms == ["hbo_max"]
    assert snapshot.video_codec == "H.264"


@pytest.mark.asyncio
async def test_old_pack_attempt_kept_while_serving_other_units(db, tmp_path):
    """旧整季包 attempt 仍服务其他单元（E02 还指着它）时，只洗 E01 绝不把
    整包送进清理通道——否则会杀掉其余集的做种。"""
    library, item_id, sub_id, _w1, root, _old1 = await _seed(db, tmp_path, old_hash="packold")
    # E02 也来自同一个旧整季包（info_hash 同为 packold），不参与本次洗版
    old_file2 = root / "Testshow.S01E02.1080p.WEB-DL.mkv"
    _write_seeded(old_file2, b"old2")
    async with db.session() as session:
        session.add(
            WantedItem(
                subscription_id=sub_id,
                media_item_id=item_id,
                season_number=1,
                episode_number=2,
                status=WantedStatus.IMPORTED,
                quality={"resolution": "1080p", "media_source": "Blu-ray", "remux": True},
                info_hash="packold",  # 已到顶，但仍靠旧包做种
                imported_at=utcnow(),
            )
        )
        session.add(
            LibraryFile(
                library_id=library.id,
                media_item_id=item_id,
                season_number=1,
                episode_number=2,
                file_path=str(old_file2),
                size_bytes=4,
                source=FileSource.IMPORTED,
                resolution="1080p",
                bit_rate=30_000_000,
            )
        )
        old_pack = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "packold"
                )
            )
        ).scalar_one()
        old_pack.units = [[1, 1], [1, 2]]
        await session.commit()
    await _add_upgrade_delivery(
        db, sub_id, item_id, library.id, root,
        claimed_quality={"resolution": "1080p", "media_source": "Blu-ray", "remux": True},
        probed={"resolution": "1080p", "bit_rate": 30_000_000},
    )
    async with db.session() as session:
        await close_fulfilled_wanted(session, item_id)
        wanted = (
            await session.execute(
                select(WantedItem).where(
                    WantedItem.season_number == 1, WantedItem.episode_number == 1
                )
            )
        ).scalar_one()
        assert wanted.info_hash == "new1"  # E01 升级确认
        old_pack = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "packold"
                )
            )
        ).scalar_one()
        # E02 仍指着旧包 → 旧包保持原状态，不进清理通道
        assert old_pack.status == DownloadAttemptStatus.COMPLETED


@pytest.mark.asyncio
async def test_confirm_recycles_single_link_old_file_too(db, tmp_path):
    """唯一硬链接的旧文件（复制导入形态）同样移入回收站并倒计时
    （2026-08-17 收敛）：copy 入库下库文件 nlink 恒为 1，旧的做种保护判据
    必然全命中、旧版本永久滞留；做种原始文件在下载目录，不受库内移动影响。"""
    library, item_id, sub_id, wanted_id, root, old_file = await _seed(db, tmp_path)
    # 拆掉硬链接副本，模拟复制导入：old_file 变成唯一副本（st_nlink == 1）
    for entry in (root / ".seed-copies").iterdir():
        if entry.name.endswith(old_file.name):
            entry.unlink()
    assert old_file.stat().st_nlink == 1
    await _add_upgrade_delivery(
        db,
        sub_id,
        item_id,
        library.id,
        root,
        claimed_quality={"resolution": "1080p", "media_source": "Blu-ray", "remux": True},
        probed={"resolution": "1080p", "bit_rate": 30_000_000},
    )
    async with db.session() as session:
        from movieclaw_api.services.subscription.upgrade import verify_upgrades

        await verify_upgrades(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.info_hash == "new1"  # 升级本身照常确认
        assert wanted.quality["remux"] is True
        files = list(
            (
                await session.execute(
                    select(LibraryFile).where(LibraryFile.media_item_id == item_id)
                )
            ).scalars()
        )
        assert len(files) == 2  # 旧行保留为待回收行（可恢复）
        trashed = [f for f in files if f.state == FileState.TRASHED]
        assert len(trashed) == 1
        assert trashed[0].purge_after is not None  # 一律按保留期倒计时
        assert ".movieclaw-trash" in trashed[0].file_path
        activities = list(
            (
                await session.execute(
                    select(SubscriptionActivity).where(
                        SubscriptionActivity.subscription_id == sub_id
                    )
                )
            ).scalars()
        )
        assert any(a.payload.get("trash_paths") for a in activities)
        assert all(not a.payload.get("kept_in_place") for a in activities)
    assert not old_file.exists()  # 旧文件已进回收站


@pytest.mark.asyncio
async def test_confirm_keep_old_coexists(db, tmp_path):
    """「保留共存」（upgrade_keep_old，收藏家模式）：升级照常确认，
    旧版本既不进回收站也不转待回收——两个在位版本并存。"""
    library, item_id, sub_id, wanted_id, root, old_file = await _seed(
        db, tmp_path, rule_spec={"upgrade_source": "remux", "upgrade_keep_old": True}
    )
    await _add_upgrade_delivery(
        db,
        sub_id,
        item_id,
        library.id,
        root,
        claimed_quality={"resolution": "1080p", "media_source": "Blu-ray", "remux": True},
        probed={"resolution": "1080p", "bit_rate": 30_000_000},
    )
    async with db.session() as session:
        from movieclaw_api.services.subscription.upgrade import verify_upgrades

        await verify_upgrades(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.info_hash == "new1"  # 升级本身照常确认
        rows = list(
            (
                await session.execute(
                    select(LibraryFile).where(LibraryFile.media_item_id == item_id)
                )
            ).scalars()
        )
        assert len(rows) == 2
        assert all(r.state == FileState.IN_PLACE for r in rows)  # 都在位，无待回收
        activities = list(
            (
                await session.execute(
                    select(SubscriptionActivity).where(
                        SubscriptionActivity.subscription_id == sub_id
                    )
                )
            ).scalars()
        )
        assert any(a.payload.get("kept_coexisting") for a in activities)
    assert old_file.exists()


_LADDER_SPEC = {
    "upgrade_source": "web-dl",
    "resolutions": ["1080p"],
    "video_codecs": ["x265", "x264"],  # 顺序即偏好：x265 更优
    "upgrade_ladder": ["resolution", "source", "video_codec"],
}
_WEBDL_X264 = {
    "v": 2,
    "resolution": "1080p",
    "media_source": "WEB-DL",
    "video_codec": "x264",
}


@pytest.mark.asyncio
async def test_codec_only_upgrade_is_confirmed_not_refuted(db, tmp_path):
    """只在低位维度（编码）上更优的洗版，实测验证必须确认而不是判否。

    验证走的是**同一条档位阶梯**——它此前只比分辨率与片源，对 §14 新加的
    维度视而不见。后果不是"少确认一次"：判否会把刚下完的文件扔进回收站，
    而"诚实资源"判定又不会把它拉黑，于是下一轮搜索再抓同一个候选，
    下载 → 回收 → 再下载 无限循环，每轮都在烧上传量。
    """
    library, item_id, sub_id, wanted_id, root, old_file = await _seed(
        db, tmp_path, quality=_WEBDL_X264, rule_spec=_LADDER_SPEC
    )
    new_file = await _add_upgrade_delivery(
        db,
        sub_id,
        item_id,
        library.id,
        root,
        claimed_quality={
            "resolution": "1080p",
            "media_source": "WEB-DL",
            "video_codec": "x265",
        },
        # probe 给 ffprobe 命名空间的 hevc，与标题的 x265 同族 → 快照留 x265
        probed={"resolution": "1080p", "bit_rate": 9_000_000, "video_codec": "hevc"},
    )
    async with db.session() as session:
        await close_fulfilled_wanted(session, item_id)
        wanted = await session.get(WantedItem, wanted_id)
        assert wanted.quality["video_codec"] == "x265"  # 基线前进
        assert wanted.info_hash == "new1"
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.info_hash == "new1"
                )
            )
        ).scalar_one()
        assert attempt.status == DownloadAttemptStatus.IMPORTED
    assert new_file.exists()  # 新文件没有被当成证伪扔进回收站


# ---------------------------------------------------------------------------
# Issue #1371：洗版确认后退让名安全改回主名（含附属文件）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_upgrade_reclaims_canonical_name_with_sidecars_and_idempotent_ingest(db, tmp_path):
    """完整端到端洗版路径：旧版占基础主名 → 新版经 _transfer 落退让名 `` - 2160p`` →
    洗版确认将旧版送进回收站后，最佳版本连同 NFO/缩略图/字幕/trickplay 一起安全改回
    基础主名，台账同步更新，重复入库幂等跳过，存量整理识别为已规范。"""
    from movieclaw_api.services.library.ingest import _resolve_transfer_target, _transfer
    from movieclaw_api.services.library.organize import build_organize_plan
    from movieclaw_api.services.library.subtitles import discover_external_subtitles_async
    from movieclaw_db.models import Library

    root = tmp_path / "tv"
    season_dir = root / "罗小黑战记 (2011)" / "Season 01"
    season_dir.mkdir(parents=True)
    base_target = season_dir / "罗小黑战记 (2011) - S01E01.mkv"
    _write_seeded(base_target, b"old-1080p-bytes")
    # 旧版附属文件：回收时应随旧版一起进回收站，空出主名附属位置
    (season_dir / "罗小黑战记 (2011) - S01E01.nfo").write_text("old-nfo", encoding="utf-8")
    (season_dir / "罗小黑战记 (2011) - S01E01-thumb.jpg").write_bytes(b"old-thumb")
    (season_dir / "罗小黑战记 (2011) - S01E01.zh.srt").write_text("old-srt", encoding="utf-8")

    # 模拟下载源并通过真实入库搬运 _transfer 落位：因基础名被旧版占用，退让到 " - 2160p"
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()
    incoming_src = dl_dir / "LUOXIAOHEI.S01E01.2160p.WEB-DL.mkv"
    incoming_src.write_bytes(b"new-2160p-bytes-much-better")
    fallback_file = _transfer(incoming_src, base_target, "hardlink", "2160p")
    assert fallback_file == season_dir / "罗小黑战记 (2011) - S01E01 - 2160p.mkv"
    # 新版附属文件（NFO / 剧照 / 字幕 / trickplay）
    (season_dir / "罗小黑战记 (2011) - S01E01 - 2160p.nfo").write_text("new-nfo", encoding="utf-8")
    (season_dir / "罗小黑战记 (2011) - S01E01 - 2160p-thumb.jpg").write_bytes(b"new-thumb")
    (season_dir / "罗小黑战记 (2011) - S01E01 - 2160p.zh.srt").write_text(
        "new-srt", encoding="utf-8"
    )
    (season_dir / "罗小黑战记 (2011) - S01E01 - 2160p-320-10.bif").write_bytes(b"new-bif")

    async with db.session() as session:
        library = await LibraryRepository(session).create(
            name="剧集库", kind="tv", root_paths=[str(root)]
        )
        item = MediaItem(
            kind="tv",
            tmdb_id=407,
            title="罗小黑战记",
            original_title="罗小黑战记",
            year=2011,
            aliases=["The Legend of LUOXIAOHEI"],
        )
        rule_set = RuleSet(
            name="4K洗版",
            spec={"upgrade_source": "web-dl", "resolutions": ["2160p", "1080p"]},
        )
        session.add_all([item, rule_set])
        await session.commit()
        await session.refresh(item)
        await session.refresh(rule_set)
        sub = Subscription(
            media_item_id=item.id, kind="tv", rule_set_id=rule_set.id, library_id=library.id
        )
        session.add(sub)
        await session.commit()
        await session.refresh(sub)
        wanted = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=1,
            status=WantedStatus.IMPORTED,
            quality=_WEBDL,
            info_hash="old1",
            imported_at=utcnow(),
        )
        old_row = LibraryFile(
            library_id=library.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=1,
            file_path=str(base_target),
            size_bytes=base_target.stat().st_size,
            source=FileSource.SCANNED,
            resolution="1080p",
            media_source="WEB-DL",
            bit_rate=5_000_000,
        )
        new_row = LibraryFile(
            library_id=library.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=1,
            file_path=str(fallback_file),
            size_bytes=fallback_file.stat().st_size,
            source=FileSource.IMPORTED,
            site_id="mteam",
            torrent_id="up2160",
            resolution="2160p",
            media_source="WEB-DL",
            bit_rate=20_000_000,
            release_name=incoming_src.stem,
            external_subtitles=await discover_external_subtitles_async(fallback_file),
        )
        attempt = SubscriptionDownloadAttempt(
            subscription_id=sub.id,
            info_hash="new2160",
            site_id="mteam",
            torrent_id="up2160",
            units=[[1, 1]],
            quality={"resolution": "2160p", "media_source": "WEB-DL"},
            purpose="upgrade",
            status=DownloadAttemptStatus.COMPLETED,
            last_progress_at=utcnow(),
        )
        session.add_all([wanted, old_row, new_row, attempt])
        await session.commit()
        await session.refresh(new_row)
        library_id, item_id, new_row_id, old_row_id = library.id, item.id, new_row.id, old_row.id

    async with db.session() as session:
        await close_fulfilled_wanted(session, item_id)
        updated_new = await session.get(LibraryFile, new_row_id)
        updated_old = await session.get(LibraryFile, old_row_id)
        assert updated_old is not None and updated_old.state == FileState.TRASHED
        assert updated_new is not None and updated_new.state == FileState.IN_PLACE
        assert updated_new.file_path == str(base_target)
        # 外挂字幕台账同步刷新为改回主名后的新文件名，避免播放器按旧路径 404
        assert [s["filename"] for s in (updated_new.external_subtitles or [])] == [
            "罗小黑战记 (2011) - S01E01.zh.srt"
        ]
        # 整理器确认已规范（零待改名）
        lib = await session.get(Library, library_id)
        plan = await build_organize_plan(session, lib)
        assert plan.already_ok == 1 and plan.renames == []

    # 磁盘验证：主文件与全部附属文件均已安全改回基础主名，退让名与旧附属均不在原地
    assert base_target.read_bytes() == b"new-2160p-bytes-much-better"
    assert not fallback_file.exists()
    assert (season_dir / "罗小黑战记 (2011) - S01E01.nfo").read_text(encoding="utf-8") == "new-nfo"
    assert (season_dir / "罗小黑战记 (2011) - S01E01-thumb.jpg").read_bytes() == b"new-thumb"
    assert (
        (season_dir / "罗小黑战记 (2011) - S01E01.zh.srt").read_text(encoding="utf-8") == "new-srt"
    )
    assert (season_dir / "罗小黑战记 (2011) - S01E01-320-10.bif").read_bytes() == b"new-bif"
    assert not (season_dir / "罗小黑战记 (2011) - S01E01 - 2160p.nfo").exists()
    assert not (season_dir / "罗小黑战记 (2011) - S01E01 - 2160p-thumb.jpg").exists()
    assert not (season_dir / "罗小黑战记 (2011) - S01E01 - 2160p.zh.srt").exists()
    assert not (season_dir / "罗小黑战记 (2011) - S01E01 - 2160p-320-10.bif").exists()
    # 同内容再次走入库目标计算：识别已在基础主名，幂等返回 None 不重复复制
    assert _resolve_transfer_target(incoming_src, base_target, "2160p") is None


@pytest.mark.asyncio
async def test_upgrade_movie_reclaims_canonical_name(db, tmp_path):
    """电影洗版确认后同样把退让名（`` - 2160p``）改回电影主名。"""
    root = tmp_path / "movies"
    entry_dir = root / "九门 (2025)"
    entry_dir.mkdir(parents=True)
    old_file = entry_dir / "九门 (2025).mkv"
    new_file = entry_dir / "九门 (2025) - 2160p.mkv"
    _write_seeded(old_file, b"old-1080p")
    _write_seeded(new_file, b"new-2160p")
    (entry_dir / "九门 (2025) - 2160p.nfo").write_text("movie-nfo", encoding="utf-8")

    async with db.session() as session:
        library = await LibraryRepository(session).create(
            name="电影库", kind="movie", root_paths=[str(root)]
        )
        item = MediaItem(
            kind="movie", tmdb_id=501, title="九门", original_title="Nine Gates", year=2025
        )
        rule_set = RuleSet(name="洗版", spec={"upgrade_source": "remux"})
        session.add_all([item, rule_set])
        await session.commit()
        await session.refresh(item)
        await session.refresh(rule_set)
        sub = Subscription(
            media_item_id=item.id, kind="movie", rule_set_id=rule_set.id, library_id=library.id
        )
        session.add(sub)
        await session.commit()
        await session.refresh(sub)
        wanted = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=0,
            episode_number=0,
            status=WantedStatus.IMPORTED,
            quality=_WEBDL,
            info_hash="old1",
            imported_at=utcnow(),
        )
        old_row = LibraryFile(
            library_id=library.id,
            media_item_id=item.id,
            season_number=0,
            episode_number=0,
            file_path=str(old_file),
            size_bytes=9,
            source=FileSource.IMPORTED,
            resolution="1080p",
            media_source="WEB-DL",
        )
        new_row = LibraryFile(
            library_id=library.id,
            media_item_id=item.id,
            season_number=0,
            episode_number=0,
            file_path=str(new_file),
            size_bytes=9,
            source=FileSource.IMPORTED,
            resolution="2160p",
            media_source="WEB-DL",
            bit_rate=25_000_000,
        )
        session.add_all([wanted, old_row, new_row])
        await session.commit()
        await session.refresh(new_row)
        item_id, new_row_id = item.id, new_row.id

    async with db.session() as session:
        await close_fulfilled_wanted(session, item_id)
        refreshed = await session.get(LibraryFile, new_row_id)
        assert refreshed is not None and refreshed.file_path == str(old_file)

    assert old_file.read_bytes() == b"new-2160p"
    assert not new_file.exists()
    assert (entry_dir / "九门 (2025).nfo").read_text(encoding="utf-8") == "movie-nfo"


@pytest.mark.asyncio
async def test_upgrade_keep_old_and_custom_template_do_not_strip_suffix(db, tmp_path):
    """边界保护：
    1. 保留共存（upgrade_keep_old=True）时不改名；
    2. 库命名模板本身含 `` - {resolution}`` 时不误剥后缀；
    3. 非版本标签的自定义后缀（如 `` - 导演剪辑版``）不误改名。
    """
    from movieclaw_api.services.library.organize import reclaim_canonical_name

    # 场景 1：保留共存模式，旧版还在位，退让名原样保留
    root1 = tmp_path / "tv_keep"
    season1 = root1 / "保留剧 (2024)" / "Season 01"
    season1.mkdir(parents=True)
    old1 = season1 / "保留剧 (2024) - S01E01.mkv"
    new1 = season1 / "保留剧 (2024) - S01E01 - 2160p.mkv"
    _write_seeded(old1, b"old")
    _write_seeded(new1, b"new")

    async with db.session() as session:
        lib1 = await LibraryRepository(session).create(
            name="共存剧集库", kind="tv", root_paths=[str(root1)]
        )
        item1 = MediaItem(
            kind="tv", tmdb_id=601, title="保留剧", original_title="KeepShow", year=2024
        )
        rule1 = RuleSet(name="共存", spec={"upgrade_source": "remux", "upgrade_keep_old": True})
        session.add_all([item1, rule1])
        await session.commit()
        await session.refresh(item1)
        await session.refresh(rule1)
        sub1 = Subscription(
            media_item_id=item1.id, kind="tv", rule_set_id=rule1.id, library_id=lib1.id
        )
        session.add(sub1)
        await session.commit()
        await session.refresh(sub1)
        session.add_all(
            [
                WantedItem(
                    subscription_id=sub1.id,
                    media_item_id=item1.id,
                    season_number=1,
                    episode_number=1,
                    status=WantedStatus.IMPORTED,
                    quality=_WEBDL,
                    info_hash="h1",
                    imported_at=utcnow(),
                ),
                LibraryFile(
                    library_id=lib1.id,
                    media_item_id=item1.id,
                    season_number=1,
                    episode_number=1,
                    file_path=str(old1),
                    size_bytes=3,
                    source=FileSource.IMPORTED,
                    resolution="1080p",
                    media_source="WEB-DL",
                ),
                LibraryFile(
                    library_id=lib1.id,
                    media_item_id=item1.id,
                    season_number=1,
                    episode_number=1,
                    file_path=str(new1),
                    size_bytes=3,
                    source=FileSource.IMPORTED,
                    resolution="2160p",
                    media_source="WEB-DL",
                ),
            ]
        )
        await session.commit()
        await close_fulfilled_wanted(session, item1.id)
    assert old1.exists() and new1.exists()

    # 场景 2：库模板本身以 " - {resolution}" 结尾 → 已经是主名，不剥离
    root2 = tmp_path / "movies_tpl"
    entry2 = root2 / "模板片 (2024)"
    entry2.mkdir(parents=True)
    tpl_file = entry2 / "模板片 (2024) - 2160p.mkv"
    tpl_file.write_bytes(b"tpl")
    # 场景 3：非版本标签后缀（如 " - 导演剪辑版"）→ 不误改名
    custom_dir = root2 / "自定义片 (2024)"
    custom_dir.mkdir(parents=True)
    custom_file = custom_dir / "自定义片 (2024) - 导演剪辑版.mkv"
    custom_file.write_bytes(b"custom")

    async with db.session() as session:
        lib2 = await LibraryRepository(session).create(
            name="模板电影库", kind="movie", root_paths=[str(root2)]
        )
        lib2.scrape_overrides = {"naming_movie_file": "{title} ({year}) - {resolution}"}
        lib3 = await LibraryRepository(session).create(
            name="默认电影库", kind="movie", root_paths=[str(root2)]
        )
        item2 = MediaItem(
            kind="movie", tmdb_id=602, title="模板片", original_title="Tpl", year=2024
        )
        item3 = MediaItem(
            kind="movie", tmdb_id=603, title="自定义片", original_title="Cust", year=2024
        )
        session.add_all([lib2, item2, item3])
        await session.commit()
        await session.refresh(item2)
        await session.refresh(item3)
        row2 = LibraryFile(
            library_id=lib2.id,
            media_item_id=item2.id,
            file_path=str(tpl_file),
            size_bytes=3,
            source=FileSource.IMPORTED,
            resolution="2160p",
        )
        row3 = LibraryFile(
            library_id=lib3.id,
            media_item_id=item3.id,
            file_path=str(custom_file),
            size_bytes=6,
            source=FileSource.SCANNED,
            resolution="2160p",
        )
        session.add_all([row2, row3])
        await session.commit()
        await session.refresh(row2)
        await session.refresh(row3)
        assert await reclaim_canonical_name(session, row2, item=item2) is None
        assert await reclaim_canonical_name(session, row3, item=item3) is None
    assert tpl_file.exists() and custom_file.exists()


@pytest.mark.asyncio
async def test_upgrade_reclaim_skips_when_base_path_occupied_in_ledger(db, tmp_path):
    """目标主名在台账里仍被其他行（如 missing 行）占用时，跳过改名，
    不报唯一键冲突、不阻断洗版确认。"""
    root = tmp_path / "movies_occ"
    entry = root / "占位片 (2024)"
    entry.mkdir(parents=True)
    old_file = entry / "占位片 (2024) - 1080p.mkv"
    new_file = entry / "占位片 (2024) - 2160p.mkv"
    base_path = entry / "占位片 (2024).mkv"
    _write_seeded(old_file, b"old")
    _write_seeded(new_file, b"new")

    async with db.session() as session:
        lib = await LibraryRepository(session).create(
            name="电影库-占位", kind="movie", root_paths=[str(root)]
        )
        item = MediaItem(
            kind="movie", tmdb_id=604, title="占位片", original_title="Occ", year=2024
        )
        rule = RuleSet(name="洗版", spec={"upgrade_source": "remux"})
        session.add_all([item, rule])
        await session.commit()
        await session.refresh(item)
        await session.refresh(rule)
        sub = Subscription(
            media_item_id=item.id, kind="movie", rule_set_id=rule.id, library_id=lib.id
        )
        session.add(sub)
        await session.commit()
        await session.refresh(sub)
        missing_row = LibraryFile(
            library_id=lib.id,
            media_item_id=item.id,
            file_path=str(base_path),
            size_bytes=1,
            source=FileSource.SCANNED,
            state=FileState.MISSING,
            missing_since=utcnow(),
        )
        old_row = LibraryFile(
            library_id=lib.id,
            media_item_id=item.id,
            file_path=str(old_file),
            size_bytes=3,
            source=FileSource.IMPORTED,
            resolution="1080p",
            media_source="WEB-DL",
        )
        new_row = LibraryFile(
            library_id=lib.id,
            media_item_id=item.id,
            file_path=str(new_file),
            size_bytes=3,
            source=FileSource.IMPORTED,
            resolution="2160p",
            media_source="WEB-DL",
        )
        wanted = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=0,
            episode_number=0,
            status=WantedStatus.IMPORTED,
            quality=_WEBDL,
            info_hash="old1",
            imported_at=utcnow(),
        )
        session.add_all([missing_row, old_row, new_row, wanted])
        await session.commit()
        await session.refresh(new_row)
        item_id, new_row_id, wanted_id = item.id, new_row.id, wanted.id

    async with db.session() as session:
        await close_fulfilled_wanted(session, item_id)
        assert (await session.get(WantedItem, wanted_id)).quality["resolution"] == "2160p"
        assert (await session.get(LibraryFile, new_row_id)).file_path == str(new_file)
    assert not old_file.exists() and new_file.exists() and not base_path.exists()


@pytest.mark.asyncio
async def test_upgrade_reclaim_during_scan_only_reclaims_vacated_path(db, tmp_path):
    """扫描进行中触发洗版时：只认本轮刚腾空的主名路径（保证该路径在 scan seen_paths 内），
    不盲改到扫描未遍历过的新路径以避免收尾误标 missing。"""
    import movieclaw_api.services.library.scan as scan_mod
    from movieclaw_api.services.library.organize import reclaim_canonical_name

    root = tmp_path / "movies_scan"
    entry = root / "扫描片 (2024)"
    entry.mkdir(parents=True)
    base = entry / "扫描片 (2024).mkv"
    fallback = entry / "扫描片 (2024) - 2160p.mkv"
    fallback.write_bytes(b"4k")

    async with db.session() as session:
        lib = await LibraryRepository(session).create(
            name="电影库-扫描中", kind="movie", root_paths=[str(root)]
        )
        item = MediaItem(
            kind="movie", tmdb_id=605, title="扫描片", original_title="Scan", year=2024
        )
        session.add(item)
        await session.commit()
        await session.refresh(item)
        row = LibraryFile(
            library_id=lib.id,
            media_item_id=item.id,
            file_path=str(fallback),
            size_bytes=2,
            source=FileSource.IMPORTED,
            resolution="2160p",
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)

        scan_mod._scan_tasks.try_start(
            lib.id, scan_mod.ScanState(phase=scan_mod.ScanPhase.INGESTING)
        )
        try:
            # 未在 vacated_paths 中：扫描进行中不改名
            assert (
                await reclaim_canonical_name(session, row, item=item, vacated_paths=set()) is None
            )
            assert fallback.exists() and not base.exists()
            # 在 vacated_paths 中：允许安全改回主名
            reclaimed = await reclaim_canonical_name(
                session, row, item=item, vacated_paths={str(base)}
            )
            assert reclaimed == str(base)
        finally:
            scan_mod._scan_tasks.finish(lib.id)
    assert base.read_bytes() == b"4k" and not fallback.exists()


@pytest.mark.asyncio
async def test_scan_library_backfill_upgrade_reclaim_does_not_overwrite_trashed_old_row(
    db, tmp_path, monkeypatch
):
    """端到端回归：真实 scan_library(..., backfill_existing_specs=True) 遍历同目录
    新旧双文件（退让名 `` - 2160p.mkv`` 字典序排在主名 ``.mkv`` 之前）：
    1. 扫描先处理退让名新版，触发洗版确认把旧版送进回收站，并将新版改回主名；
    2. 紧接着遍历到主名时，known 快照仍指向已 TRASHED 的旧行——必须直接跳过，
       绝不能把新版 2160p/hevc/size_bytes 覆写到回收站旧行上，且新版不误标 missing。"""
    import httpx

    import movieclaw_api.services.library.scan as scan_mod
    from movieclaw_api.services.library.scan import scan_library
    from movieclaw_api.services.media_probe import MediaSpec
    from movieclaw_media.tmdb import TmdbClient

    root = tmp_path / "tv_scan_reclaim"
    season_dir = root / "罗小黑战记 (2011)" / "Season 01"
    season_dir.mkdir(parents=True)
    base_file = season_dir / "罗小黑战记 (2011) - S01E01.mkv"
    fallback_file = season_dir / "罗小黑战记 (2011) - S01E01 - 2160p.mkv"
    old_bytes = b"old-1080p-h264"
    new_bytes = b"new-2160p-hevc-much-larger-payload"
    _write_seeded(base_file, old_bytes)
    _write_seeded(fallback_file, new_bytes)
    assert fallback_file.name < base_file.name  # 确认字典序：退让名排在主名之前

    routes = {
        "/3/tv/407": {
            "id": 407,
            "name": "罗小黑战记",
            "original_name": "罗小黑战记",
            "first_air_date": "2011-03-17",
            "status": "Returning Series",
            "external_ids": {},
            "alternative_titles": {"results": []},
            "translations": {"translations": []},
            "seasons": [{"season_number": 1}],
        },
        "/3/tv/407/season/1": {
            "name": "第 1 季",
            "air_date": "2011-03-17",
            "episodes": [{"episode_number": 1, "name": "E1", "air_date": "2011-03-17"}],
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/3/search/tv":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 407,
                            "name": "罗小黑战记",
                            "original_name": "罗小黑战记",
                            "first_air_date": "2011-03-17",
                        }
                    ]
                },
            )
        payload = routes.get(request.url.path)
        return httpx.Response(200 if payload else 404, json=payload or {})

    fake_tmdb = TmdbClient(
        "0123456789abcdef0123456789abcdef", transport=httpx.MockTransport(handler)
    )
    monkeypatch.setattr(scan_mod, "get_tmdb_client", lambda: fake_tmdb)
    monkeypatch.setattr(scan_mod, "NEW_FILE_QUIET_SECONDS", 0)
    # 探测桩：对任何落到主名或退让名的新版字节返回 2160p hevc，验证若未跳过旧行会被覆写
    monkeypatch.setattr(
        scan_mod,
        "probe_media",
        lambda _path: MediaSpec(
            resolution="2160p",
            video_codec="hevc",
            hdr="HDR10",
            bit_depth=10,
            bit_rate=24_000_000,
            duration_seconds=360,
            audio_streams=[{"codec": "aac", "channels": 2, "default": True}],
        ),
    )

    old_mtime_ns = base_file.stat().st_mtime_ns - 10_000_000_000  # 与新版 mtime 不同
    async with db.session() as session:
        lib = await LibraryRepository(session).create(
            name="剧集库-扫描洗版", kind="tv", root_paths=[str(root)]
        )
        item = MediaItem(
            kind="tv",
            tmdb_id=407,
            title="罗小黑战记",
            original_title="罗小黑战记",
            year=2011,
            aliases=["罗小黑战记"],
        )
        rule = RuleSet(
            name="4K洗版",
            spec={"upgrade_source": "web-dl", "resolutions": ["2160p", "1080p"]},
        )
        session.add_all([item, rule])
        await session.commit()
        await session.refresh(item)
        await session.refresh(rule)
        sub = Subscription(
            media_item_id=item.id, kind="tv", rule_set_id=rule.id, library_id=lib.id
        )
        session.add(sub)
        await session.commit()
        await session.refresh(sub)
        wanted = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=1,
            status=WantedStatus.IMPORTED,
            quality=_WEBDL,
            info_hash="old1",
            imported_at=utcnow(),
        )
        old_row = LibraryFile(
            library_id=lib.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=1,
            file_path=str(base_file),
            size_bytes=len(old_bytes),
            file_mtime_ns=old_mtime_ns,
            source=FileSource.SCANNED,
            resolution="1080p",
            media_source="WEB-DL",
            video_codec="h264",
            bit_rate=5_000_000,
            resolved_version=0,  # 同时验证旧行不会触发 _review_identity
        )
        session.add_all([wanted, old_row])
        await session.commit()
        await session.refresh(old_row)
        library_id, old_row_id = lib.id, old_row.id

    summary = await scan_library(library_id, backfill_existing_specs=True)
    assert summary.marked_missing == 0

    assert base_file.read_bytes() == new_bytes
    assert not fallback_file.exists()
    async with db.session() as session:
        rows = list(
            (
                await session.execute(
                    select(LibraryFile).where(LibraryFile.library_id == library_id)
                )
            ).scalars()
        )
        trashed = next(r for r in rows if r.id == old_row_id)
        in_place = next(r for r in rows if r.id != old_row_id)
        # 回收站旧行原规格完整保留，绝不被新版 2160p/hevc 覆写
        assert trashed.state == FileState.TRASHED
        assert ".movieclaw-trash" in trashed.file_path
        assert trashed.resolution == "1080p"
        assert trashed.video_codec == "h264"
        assert trashed.size_bytes == len(old_bytes)
        assert trashed.bit_rate == 5_000_000
        assert trashed.file_mtime_ns == old_mtime_ns
        # 新版在位并已占回基础主名
        assert in_place.state == FileState.IN_PLACE
        assert in_place.file_path == str(base_file)
        assert in_place.resolution == "2160p"
        assert in_place.video_codec == "hevc"
        assert in_place.size_bytes == len(new_bytes)
