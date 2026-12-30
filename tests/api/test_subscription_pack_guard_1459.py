"""issue #1459 端到端回归测试：规则模式整季包发布时间粒度与文件清单缺集拦截。

构造完整用户场景（真实 SQLite 迁移库 + 规则模式订阅 + evaluate_and_dispatch +
真实 submit_torrent 编排 + 合法 bencode .torrent + 模拟下载器文件清单）：
1. 规则模式下，S01 整季包发布早于当天某集预计播出时间 → 该集不被认领；
   同日明确集号单集仍可正常投递；
2. 规则模式下，文件清单全部视频可解析但明确缺少所需集 → 删除刚创建的暂停任务
   （delete_files=False）、不恢复下载、工单退回 wanted、记录 content_missing
   负面记忆与活动记录，后续轮次不再重复选中该种子；
3. 规则模式下，部分集存在而部分集明确缺失 → 先不下载并仅对缺失集记负面记忆，
   下一轮仅认领存在集并选择性只下该集；
4. 规则模式下，文件清单存在无法解析季集或合并多集的视频文件 → 维持全量兜底。
"""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest
import pytest_asyncio
from sqlmodel import select

import movieclaw_api.services.torrent_submit as torrent_submit_service
from movieclaw_api.core.config import get_settings
from movieclaw_api.services.media_library import MediaLibraryService
from movieclaw_api.services.rule_sets import RuleSetService
from movieclaw_api.services.subscription import SubscriptionService
from movieclaw_api.services.subscription.matching import evaluate_and_dispatch
from movieclaw_db.engine import dispose_db, get_database, init_db
from movieclaw_db.models import (
    ActivityType,
    DownloadAttemptStatus,
    DownloaderClient,
    SiteTorrent,
    SubscriptionActivity,
    SubscriptionDownloadAttempt,
    TorrentSource,
    WantedItem,
    WantedStatus,
)
from movieclaw_db.models.site_credential import ConfigStatus
from movieclaw_downloader.models import SubmitResult, TorrentFile, TorrentStatus
from movieclaw_downloader.torrent import compute_info_hash
from movieclaw_media.models import MediaKind
from movieclaw_media.tmdb import TmdbClient


def _make_torrent_bytes(name: bytes = b"Whispers.of.Time.S01") -> bytes:
    """构造可通过 compute_info_hash 解析的最小合法 bencode .torrent。"""
    info = (
        b"d6:lengthi1024e4:name"
        + str(len(name)).encode()
        + b":"
        + name
        + b"12:piece lengthi16384e6:pieces20:"
        + (b"x" * 20)
        + b"e"
    )
    return b"d4:info" + info + b"e"


def _fake_tmdb() -> TmdbClient:
    air_dates = {
        1: "2026-12-26",
        2: "2026-12-26",
        3: "2026-12-27",
        4: "2026-12-28",
        5: "2026-12-29",
        6: "2026-12-29",
        7: "2026-12-30",
        8: "2026-12-30",
    }
    routes = {
        "/3/tv/1459": {
            "id": 1459,
            "name": "Whispers of Time",
            "original_name": "Whispers of Time",
            "first_air_date": "2026-12-26",
            "status": "Returning Series",
            "external_ids": {},
            "alternative_titles": {"results": []},
            "translations": {"translations": []},
            "seasons": [{"season_number": 1, "name": "Season 1", "episode_count": 8}],
        },
        "/3/tv/1459/season/1": {
            "season_number": 1,
            "name": "Season 1",
            "air_date": "2026-12-26",
            "episodes": [
                {"episode_number": ep, "name": f"E{ep:02d}", "air_date": air_dates[ep]}
                for ep in range(1, 9)
            ],
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        payload = routes.get(request.url.path)
        if payload is None:
            return httpx.Response(404, json={"status_message": "not found"})
        return httpx.Response(200, json=payload)

    return TmdbClient(
        api_key="0123456789abcdef0123456789abcdef",
        transport=httpx.MockTransport(handler),
    )


class _FakeSite:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self.download_calls: list[str] = []

    async def download_torrent(self, url: str) -> bytes:
        self.download_calls.append(url)
        return self._payload


class _FakeSiteAccess:
    def __init__(self, site: _FakeSite) -> None:
        self._site = site

    async def get(self, site_id: str) -> _FakeSite:
        return self._site


class _FakeDownloader:
    def __init__(self, files: list[tuple[str, int]]) -> None:
        self._files = files
        self.submit_calls: list = []
        self.selection_calls: list[tuple[str, list[int]]] = []
        self.resume_calls: list[str] = []
        self.delete_calls: list[tuple[str, bool]] = []

    async def submit(self, request) -> SubmitResult:
        self.submit_calls.append(request)
        info_hash = compute_info_hash(request.torrent_bytes)
        return SubmitResult(info_hash=info_hash, name="Whispers.of.Time.S01", already_exists=False)

    async def get_torrent(self, info_hash: str, *, include_files: bool = True) -> TorrentStatus:
        return TorrentStatus(
            info_hash=info_hash,
            name="Whispers.of.Time.S01",
            progress=0.0,
            completed=False,
            save_path="/downloads",
            files=[TorrentFile(path=path, size_bytes=size) for path, size in self._files],
        )

    async def set_file_selection(self, info_hash: str, selected_indices: list[int]) -> None:
        self.selection_calls.append((info_hash, selected_indices))

    async def resume(self, info_hash: str) -> None:
        self.resume_calls.append(info_hash)

    async def delete_torrent(self, info_hash: str, *, delete_files: bool = False) -> None:
        self.delete_calls.append((info_hash, delete_files))

    async def close(self) -> None:
        pass


@pytest_asyncio.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'issue1459.db'}")
    monkeypatch.setenv("SUBSCRIPTION_DISPATCH_DRY_RUN", "false")
    get_settings.cache_clear()
    init_db(get_settings().database_url, echo=False)
    from movieclaw_db.migrations import run_migrations

    await run_migrations()
    yield get_database()
    await dispose_db()
    get_settings.cache_clear()


async def _setup_rule_subscription(
    session,
    *,
    wanted_episodes: set[int],
    forecast_for: set[int] | None = None,
) -> int:
    rule_set = await RuleSetService(session).create("兜底", {})
    downloader = DownloaderClient(
        name="qBittorrent",
        client_type="qbittorrent",
        url="http://127.0.0.1:8080",
        save_path="/downloads",
        enabled=True,
        is_default=True,
        status=ConfigStatus.ACTIVE,
    )
    session.add(downloader)
    await session.commit()

    sub = await SubscriptionService(
        session, MediaLibraryService(session, _fake_tmdb())
    ).create(
        MediaKind.TV,
        1459,
        selected_seasons=[1],
        rule_set_id=rule_set.id,
    )
    assert sub.id is not None
    rows = (
        await session.execute(select(WantedItem).where(WantedItem.subscription_id == sub.id))
    ).scalars().all()
    for row in rows:
        if row.episode_number not in wanted_episodes:
            row.status = WantedStatus.IMPORTED
        if forecast_for and row.episode_number in forecast_for:
            row.release_forecast = {
                "version": 1,
                "target_air_date": "2026-12-30",
                "predicted_at": "2026-12-30T09:57:00+00:00",
            }
        session.add(row)
    await session.commit()
    return sub.id


async def _insert_torrent(
    session,
    *,
    torrent_id: str,
    title: str,
    attrs: dict,
    publish_time: datetime,
    site_id: str = "mteam",
) -> SiteTorrent:
    row = SiteTorrent(
        site_id=site_id,
        torrent_id=torrent_id,
        title=title,
        subtitle="",
        attrs=attrs,
        enrich_version=1,
        source=TorrentSource.LIST,
        size_bytes=42_910_000_000,
        seeders=25,
        download_volume_factor=0.0,
        is_free=True,
        download_url=f"https://example.org/download.php?id={torrent_id}",
        publish_time=publish_time,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def _wanted_by_ep(session, sub_id: int) -> dict[int, WantedItem]:
    rows = (
        await session.execute(
            select(WantedItem)
            .where(WantedItem.subscription_id == sub_id)
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    return {row.episode_number: row for row in rows}


_PACK_FILES_E01_E05 = [
    (f"Whispers.of.Time.S01/Whispers.of.Time.S01E{ep:02d}.2160p.WEB-DL.mkv", 8_500_000_000)
    for ep in range(1, 6)
]


async def test_rule_mode_pack_before_predicted_time_skips_episode_single_dispatches(
    db, monkeypatch
) -> None:
    """验收用例 1：规则模式下，S01 整季包发布早于当天某集预计播出时间 → 该集不被认领；
    同日明确集号单集仍可正常投递。"""
    torrent_bytes = _make_torrent_bytes()
    fake_site = _FakeSite(torrent_bytes)
    fake_dl = _FakeDownloader(_PACK_FILES_E01_E05)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    async with db.session() as session:
        sub_id = await _setup_rule_subscription(
            session, wanted_episodes={7, 8}, forecast_for={7, 8}
        )
        # M-Team #1324477 复现：同日 07:26 UTC（早于 09:57 UTC 预计播出）发布 S01 整季包
        pack = await _insert_torrent(
            session,
            torrent_id="1324477",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs={
                "media_type": "tv",
                "year": 2026,
                "seasons": [1],
                "resolution": "2160p",
                "media_source": "WEB-DL",
            },
            publish_time=datetime(2026, 12, 30, 7, 26, 33),
        )

        summary = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary.dispatched_units == 0
        assert fake_dl.submit_calls == []
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[7].status == WantedStatus.WANTED
        assert wanted[8].status == WantedStatus.WANTED

        # 同日明确集号单集 S01E07（同样在 07:26 UTC 发布）仍可正常投递
        single_e07 = await _insert_torrent(
            session,
            torrent_id="1324499",
            title="Whispers of Time S01E07 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs={
                "media_type": "tv",
                "year": 2026,
                "seasons": [1],
                "episodes": [7],
                "resolution": "2160p",
                "media_source": "WEB-DL",
            },
            publish_time=datetime(2026, 12, 30, 7, 26, 33),
        )
        summary2 = await evaluate_and_dispatch(session, [single_e07], source="被动匹配")
        assert summary2.dispatched_units == 1
        assert len(fake_dl.submit_calls) == 1
        assert fake_dl.submit_calls[0].paused is False  # 单集直投，不进暂停选择
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[7].status == WantedStatus.GRABBED
        assert wanted[8].status == WantedStatus.WANTED


async def test_rule_mode_confirmed_missing_files_removes_paused_task_and_records_negative_memory(
    db, monkeypatch
) -> None:
    """验收用例 2：规则模式下，文件清单明确缺少所需集且其余文件可解析 →
    移除刚建暂停任务（delete_files=False）、不恢复下载、工单退回 wanted、
    记录 content_missing 负面记忆，后续轮次不再重复投递。"""
    torrent_bytes = _make_torrent_bytes()
    expected_hash = compute_info_hash(torrent_bytes).lower()
    fake_site = _FakeSite(torrent_bytes)
    fake_dl = _FakeDownloader(_PACK_FILES_E01_E05)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    async with db.session() as session:
        # 不设 release_forecast，让整季包走入文件清单校验阀门
        sub_id = await _setup_rule_subscription(session, wanted_episodes={7, 8})
        pack = await _insert_torrent(
            session,
            torrent_id="1324477",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs={
                "media_type": "tv",
                "year": 2026,
                "seasons": [1],
                "resolution": "2160p",
                "media_source": "WEB-DL",
            },
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )

        summary = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary.dispatched_units == 0
        assert len(fake_dl.submit_calls) == 1
        assert fake_dl.submit_calls[0].paused is True
        assert fake_dl.delete_calls == [(expected_hash, False)]
        assert fake_dl.resume_calls == []
        assert fake_dl.selection_calls == []

        wanted = await _wanted_by_ep(session, sub_id)
        for ep in (7, 8):
            assert wanted[ep].status == WantedStatus.WANTED
            assert wanted[ep].info_hash is None
            assert wanted[ep].grabbed_at is None
            assert wanted[ep].grab_title is None

        attempts = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id
                )
            )
        ).scalars().all()
        assert len(attempts) == 1
        assert attempts[0].status == DownloadAttemptStatus.FAILED
        assert attempts[0].info_hash == expected_hash
        assert attempts[0].content_missing == {
            "units": [[1, 7], [1, 8]],
            "sources": [["mteam", "1324477"]],
        }

        activities = (
            await session.execute(
                select(SubscriptionActivity).where(
                    SubscriptionActivity.subscription_id == sub_id,
                    SubscriptionActivity.type == ActivityType.DISPATCH_FAILED,
                )
            )
        ).scalars().all()
        assert len(activities) == 1
        assert activities[0].payload["reason"] == "content_missing"
        assert activities[0].payload["units"] == [[1, 7], [1, 8]]

        # 第二轮再评估同一颗种子：负面记忆生效，选种阶段直接跳过，不再访问站点或下载器
        summary2 = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary2.dispatched_units == 0
        assert len(fake_dl.submit_calls) == 1
        assert len(fake_site.download_calls) == 1


async def test_rule_mode_partial_missing_only_memorizes_missing_unit_then_selects_present_unit(
    db, monkeypatch
) -> None:
    """部分缺集（缺 E05 与 E07，包里只有 E01-E05）：首轮不下载且仅对 E07 记负面记忆；
    次轮自动剔除 E07，仅认领 E05 并选择性只下 S01E05.mkv。"""
    torrent_bytes = _make_torrent_bytes()
    expected_hash = compute_info_hash(torrent_bytes).lower()
    fake_site = _FakeSite(torrent_bytes)
    fake_dl = _FakeDownloader(_PACK_FILES_E01_E05)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    async with db.session() as session:
        sub_id = await _setup_rule_subscription(session, wanted_episodes={5, 7})
        pack = await _insert_torrent(
            session,
            torrent_id="1324477",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs={
                "media_type": "tv",
                "year": 2026,
                "seasons": [1],
                "resolution": "2160p",
                "media_source": "WEB-DL",
            },
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )

        # 第一轮：同时认领 E05、E07 → 清单缺 E07 → 取消并仅记 E07 为 content_missing
        summary1 = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary1.dispatched_units == 0
        assert fake_dl.delete_calls == [(expected_hash, False)]
        assert fake_dl.resume_calls == []
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id
                )
            )
        ).scalar_one()
        assert attempt.content_missing == {
            "units": [[1, 7]],
            "sources": [["mteam", "1324477"]],
        }

        # 第二轮：E07 被负面记忆剔除，仅认领 E05 并选择性只保留索引 4（S01E05.mkv）
        summary2 = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary2.dispatched_units == 1
        assert fake_dl.selection_calls == [(expected_hash, [4])]
        assert fake_dl.resume_calls == [expected_hash]
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[5].status == WantedStatus.GRABBED
        assert wanted[7].status == WantedStatus.WANTED


@pytest.mark.parametrize(
    "files",
    [
        [
            ("Whispers.of.Time.S01/Whispers.of.Time.S01E01.mkv", 8_000_000_000),
            ("Whispers.of.Time.S01/unparseable_episode.mkv", 8_000_000_000),
        ],
        [
            ("Whispers.of.Time.S01/Whispers.of.Time.S01E01.mkv", 8_000_000_000),
            ("Whispers.of.Time.S01/Whispers.of.Time.S01E07-E08.mkv", 16_000_000_000),
        ],
    ],
)
async def test_rule_mode_unparseable_or_merged_files_keep_full_download_fallback(
    db, monkeypatch, files
) -> None:
    """验收用例 3：文件清单存在无法解析或合并多集的视频文件 → 维持全量兜底。"""
    torrent_bytes = _make_torrent_bytes()
    expected_hash = compute_info_hash(torrent_bytes).lower()
    fake_site = _FakeSite(torrent_bytes)
    fake_dl = _FakeDownloader(files)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    async with db.session() as session:
        sub_id = await _setup_rule_subscription(session, wanted_episodes={7, 8})
        pack = await _insert_torrent(
            session,
            torrent_id="1324478",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs={
                "media_type": "tv",
                "year": 2026,
                "seasons": [1],
                "resolution": "2160p",
                "media_source": "WEB-DL",
            },
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )

        summary = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary.dispatched_units == 2
        assert fake_dl.delete_calls == []
        assert fake_dl.selection_calls == []
        assert fake_dl.resume_calls == [expected_hash]
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[7].status == WantedStatus.GRABBED
        assert wanted[8].status == WantedStatus.GRABBED
