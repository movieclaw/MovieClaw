"""生产稳定性回归测试：
1. 真实 QBittorrentDownloader 驱动 extend_owned_pack（整包扩选双向文件勾选 + 回读通过）；
2. 指数退避在极高失败次数（42 / 2000）下绝不触发 OverflowError；
3. wanted_search 即时踢搜任务合并与停机取消回收。
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio

import movieclaw_api.services.subscription.pack_extension as pack_extension
import movieclaw_api.services.subscription.wanted_search as wanted_search
from movieclaw_api.core.config import get_settings
from movieclaw_api.services.auth import LoginThrottle
from movieclaw_api.services.cloud.service import backoff_seconds
from movieclaw_api.services.media_probe import _retry_due
from movieclaw_api.services.subscription.dispatch import dispatch
from movieclaw_api.services.subscription.pack_extension import extend_owned_pack
from movieclaw_api.services.subscription.smart_submission import SMART_RECOVER_MAX_DELAY
from movieclaw_api.settings.store import init_setting_store, reset_setting_store
from movieclaw_db.crypto import init_secret_box, reset_secret_box
from movieclaw_db.engine import dispose_db, get_database, init_db
from movieclaw_db.migrations import run_migrations
from movieclaw_db.models import (
    DownloadAttemptStatus,
    DownloaderClient,
    MediaItem,
    Subscription,
    SubscriptionDownloadAttempt,
    WantedItem,
    WantedStatus,
)
from movieclaw_db.models.base import utcnow
from movieclaw_downloader.models import DownloaderConfig, DownloaderType
from movieclaw_enrich.models import TorrentAttrs
from movieclaw_kernel.observe import Breaker
from movieclaw_matcher import RuleVerdict, TorrentCandidate
from movieclaw_media.models import MediaKind
from movieclaw_plugins.qbittorrent.qbittorrent_downloader.client import QBittorrentDownloader

_REAL_KICK_SEARCH_SOON = wanted_search.kick_search_soon
HASH = "f" * 40


class _StatefulQbtClient:
    """贴近真实 qBittorrent API 的有状态桩：维护每个文件的 priority 并响应回读。"""

    def __init__(self, files: list[dict]) -> None:
        self.files = files
        self.resumed: list[str] = []

    def torrents_info(self, torrent_hashes: str | None = None):
        return [
            SimpleNamespace(
                hash=HASH,
                name="Small.Town.Remedy.S01.2026.2160p",
                state="pausedUP",
                progress=1.0,
                size=5000,
                completed=5000,
                downloaded=5000,
                dlspeed=0,
                eta=8640000,
                content_path="/download/Small.Town.Remedy.S01",
                save_path="/download",
            )
        ]

    def torrents_files(self, torrent_hash: str):
        return [
            SimpleNamespace(
                index=f["index"],
                name=f["name"],
                size=f["size"],
                progress=f["progress"],
                priority=f["priority"],
            )
            for f in self.files
        ]

    def torrents_file_priority(self, torrent_hash: str, file_ids: list[int], priority: int):
        ids = set(file_ids)
        for f in self.files:
            if f["index"] in ids:
                f["priority"] = priority

    def torrents_resume(self, torrent_hashes: str):
        self.resumed.append(torrent_hashes)


@pytest_asyncio.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'reg.db'}")
    monkeypatch.setenv("SUBSCRIPTION_DISPATCH_DRY_RUN", "false")
    get_settings.cache_clear()
    init_secret_box(None, tmp_path / ".secret_key")
    init_db(get_settings().database_url, echo=False)
    await run_migrations()
    init_setting_store()
    yield get_database()
    reset_setting_store()
    await dispose_db()
    reset_secret_box()
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_e2e_extend_owned_pack_with_real_qbittorrent_adapter(db, monkeypatch):
    """端到端复现 NAS #275：整包此前只下了 E01-E02（E03-E05 priority=0），
    扩选 E03-E05 后真实 QBittorrentDownloader 必须把 E03-E05 置回 priority=1，
    使 pack_extension 回读校验通过并恢复下载。
    """
    stateful_qbt = _StatefulQbtClient(
        [
            {
                "index": i,
                "name": f"Pack/Show.S01E{i + 1:02d}.mkv",
                "size": 1000,
                "progress": 1.0 if i < 2 else 0.0,
                "priority": 1 if i < 2 else 0,
            }
            for i in range(5)
        ]
    )

    real_adapter = QBittorrentDownloader(
        DownloaderConfig(
            type=DownloaderType.QBITTORRENT,
            url="http://127.0.0.1:8080",
            username="admin",
            password="pw",
        )
    )
    monkeypatch.setattr(real_adapter, "_client", lambda: stateful_qbt)
    monkeypatch.setattr(pack_extension, "create_downloader", lambda _cfg: real_adapter)

    async with db.session() as session:
        dl = DownloaderClient(
            name="qb",
            client_type=DownloaderType.QBITTORRENT.value,
            url="http://127.0.0.1:8080",
            username="admin",
            password="",
            save_path="/download",
            is_default=True,
            enabled=True,
        )
        item = MediaItem(
            source="tmdb",
            external_id="99999",
            tmdb_id=99999,
            kind=MediaKind.TV,
            title="小城良方",
            original_title="小城良方",
            year=2026,
        )
        session.add_all([dl, item])
        await session.flush()

        sub = Subscription(
            media_item_id=item.id,
            kind="tv",
            selected_seasons=[1],
            selection_mode="smart",
            smart_policy={"resolution": "2160p", "source": "web-dl"},
        )
        session.add(sub)
        await session.flush()

        owned = SubscriptionDownloadAttempt(
            subscription_id=sub.id,
            downloader_id=dl.id,
            info_hash=HASH,
            site_id="hdhome",
            torrent_id="309564",
            torrent_title="Small Town Remedy 2026 S01 Complete 2160p",
            units=[[1, 1], [1, 2]],
            owned_by_movieclaw=True,
            status=DownloadAttemptStatus.IMPORTED,
            last_progress_at=utcnow(),
        )
        session.add(owned)
        await session.commit()

        candidate = TorrentCandidate(
            site_id="hdhome",
            torrent_id="309564",
            title="Small Town Remedy 2026 S01 Complete 2160p",
            subtitle="",
            attrs=TorrentAttrs(media_type="tv", titles_zh=["小城良方"], year=2026, seasons=[1]),
            seeders=10,
            download_url="https://example.invalid/dl",
        )
        result = await extend_owned_pack(
            session,
            subscription=sub,
            candidate=candidate,
            targets={(1, 3), (1, 4), (1, 5)},
        )
        assert result is not None
        submit_res, _row = result
        assert submit_res.info_hash == HASH
        assert [f["priority"] for f in stateful_qbt.files] == [1, 1, 1, 1, 1]
        assert stateful_qbt.resumed == [HASH]


@pytest.mark.asyncio
async def test_e2e_dispatch_high_recover_failures_no_overflow(db, monkeypatch):
    """复现 NAS #275 连续失败 41 次后第 42 次触发 OverflowError：
    必须安全封顶在 SMART_RECOVER_MAX_DELAY，并正常落库 retry_at 与递增 recover_failures。
    """
    async def _always_fail(*_args, **_kwargs):
        raise RuntimeError("transient downloader error")

    monkeypatch.setattr(pack_extension, "extend_owned_pack", _always_fail)

    candidate = TorrentCandidate(
        site_id="hdhome",
        torrent_id="309564",
        title="Small Town Remedy 2026 S01 Complete 2160p",
        subtitle="",
        attrs=TorrentAttrs(media_type="tv", titles_zh=["小城良方"], year=2026, seasons=[1]),
        seeders=10,
        download_url="https://example.invalid/dl",
    )

    async with db.session() as session:
        dl = DownloaderClient(
            name="qb",
            client_type=DownloaderType.QBITTORRENT.value,
            url="http://127.0.0.1:8080",
            username="admin",
            password="",
            save_path="/download",
            is_default=True,
            enabled=True,
        )
        item = MediaItem(
            source="tmdb",
            external_id="88888",
            tmdb_id=88888,
            kind=MediaKind.TV,
            title="小城良方",
            original_title="小城良方",
            year=2026,
        )
        session.add_all([dl, item])
        await session.flush()

        sub = Subscription(
            media_item_id=item.id,
            kind="tv",
            selected_seasons=[1],
            selection_mode="smart",
            smart_policy={"resolution": "2160p", "source": "web-dl"},
        )
        session.add(sub)
        await session.flush()

        wanted = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=1,
            episode_number=27,
            status=WantedStatus.WANTED,
        )
        owned = SubscriptionDownloadAttempt(
            subscription_id=sub.id,
            downloader_id=dl.id,
            info_hash=HASH,
            site_id="hdhome",
            torrent_id="309564",
            torrent_title=candidate.title,
            units=[[1, 1]],
            owned_by_movieclaw=True,
            status=DownloadAttemptStatus.IMPORTED,
            last_progress_at=utcnow(),
        )
        intent = SubscriptionDownloadAttempt(
            subscription_id=sub.id,
            info_hash="pending:test-275",
            site_id="hdhome",
            torrent_id="309564",
            torrent_title=candidate.title,
            units=[[1, 27]],
            owned_by_movieclaw=False,
            status=DownloadAttemptStatus.SUBMITTING,
            last_progress_at=utcnow(),
            submission={
                "candidate": {
                    "site_id": candidate.site_id,
                    "torrent_id": candidate.torrent_id,
                    "title": candidate.title,
                },
                "wanted_ids": [],
                "upgrade_ids": [],
                "stage": "claimed",
                "select_units": [[1, 27]],
                "known_seasons": [1],
                "recover_failures": 41,  # 下一次即 42，此前必抛 OverflowError
                "retry_at": (utcnow() - timedelta(days=30)).isoformat(),
            },
        )
        session.add_all([wanted, owned, intent])
        await session.commit()
        intent.submission = {**intent.submission, "wanted_ids": [wanted.id]}
        await session.commit()

        before = utcnow()
        ok = await dispatch(
            session,
            subscription=sub,
            item=item,
            wanted_rows=[wanted],
            candidate=candidate,
            verdict=RuleVerdict(accepted=True, score=0),
            source="recover",
            upgrade_rows=[],
            submission_intent=intent,
        )
        assert ok is False
        await session.refresh(intent)
        assert intent.submission["recover_failures"] == 42
        retry_at = intent.submission["retry_at"]
        assert retry_at >= (before + SMART_RECOVER_MAX_DELAY - timedelta(seconds=5)).isoformat()


def test_other_exponential_backoffs_never_overflow():
    """全仓其余指数退避在极端失败次数下均封顶返回，不抛 OverflowError。"""
    assert backoff_seconds(2000) == 3600.0

    throttle = LoginThrottle()
    throttle._failures = 2000
    throttle.record_failure()
    assert throttle._locked_until > 0

    breaker = Breaker(threshold=1, base_cooldown=10.0, max_cooldown=300.0)
    breaker.trips = 2000
    assert breaker.failure(now=1000.0) is True
    assert breaker.open_until == 1300.0

    assert _retry_due((2000, 0.0), now=10**9) is True


@pytest.mark.asyncio
async def test_wanted_search_kick_coalesces_and_cancels_on_shutdown(monkeypatch):
    """重复 kick 合并为至多 1 个排队任务；停机调用 close_kicks 后不得在锁释放后继续执行。"""
    runs = 0

    async def _fake_run():
        nonlocal runs
        runs += 1

    monkeypatch.setattr(wanted_search, "_run_search_wanted_locked", _fake_run)
    await wanted_search.close_kicks()

    # 模拟一轮定时搜索正在持有 _tick_lock
    async with wanted_search._tick_lock:
        for _ in range(5):
            _REAL_KICK_SEARCH_SOON()
        assert len(wanted_search._kick_tasks) == 1

        # 停机前回收排队中的 kick，之后释放锁不得唤醒残留搜索
        await wanted_search.close_kicks()
        assert len(wanted_search._kick_tasks) == 0

    await asyncio.sleep(0)
    assert runs == 0

    # 正常运行时 kick 仍可立即触发并执行
    _REAL_KICK_SEARCH_SOON()
    await asyncio.gather(*list(wanted_search._kick_tasks))
    assert runs == 1
