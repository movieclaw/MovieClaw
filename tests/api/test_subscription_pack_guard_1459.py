"""issue #1459 端到端回归测试：规则模式整季包发布时间粒度与文件清单缺集拦截。

构造完整用户场景（真实 SQLite 迁移库 + 规则模式订阅 + evaluate_and_dispatch /
grab_manual / 换源 + 真实 submit_torrent 编排 + 合法 bencode .torrent + 模拟下载器）：
1. 规则模式下，S01 整季包早于当日预测窗口下界（window_start）→ 不被认领；
   早于中位数但在窗口内、播出次日发布、以及带预测的完整整季包 → 正常投递；
   同日明确集号单集仍可正常投递；
2. 规则模式下，文件清单全部视频可解析且所需单元全部缺失 → 删除刚建暂停任务
   （delete_files=False）、不恢复下载、工单退回 wanted、记 content_missing
   负面记忆，后续轮次不再重复选中；删除失败时活动明确提示未删除；
3. 部分缺集（缺 E05/E07，包内 E01-E05）→ 自动与手动选种均直接只下 E05；
   手动选种全部缺集时给出「种子文件里没有 ...」准确报错，不误报 alreadySubmitted；
4. 缺口与洗版混合（部分命中 / 全部缺失）及纯洗版订阅 → 不陷入添加删除死循环；
5. 带 episode_caps 的规则订阅遇到非确认缺集 → 不误写永久 content_missing；
6. 换源路径遇到清单确认缺集 → 写入负面记忆，后续不再重复尝试；
7. 文件清单存在无法解析或合并多集视频 → 维持全量兜底。
"""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest
import pytest_asyncio
from sqlmodel import select

import movieclaw_api.services.torrent_submit as torrent_submit_service
from movieclaw_api.core.config import get_settings
from movieclaw_api.exceptions import BadRequestException
from movieclaw_api.services.media_library import MediaLibraryService
from movieclaw_api.services.rule_sets import RuleSetService
from movieclaw_api.services.subscription import SubscriptionService
from movieclaw_api.services.subscription.episode_cap import EpisodeCap
from movieclaw_api.services.subscription.manual_grab import grab_manual
from movieclaw_api.services.subscription.matching import evaluate_and_dispatch
from movieclaw_api.services.subscription.replacement import _try_candidates
from movieclaw_db.engine import dispose_db, get_database, init_db
from movieclaw_db.models import (
    ActivityType,
    DownloadAttemptStatus,
    DownloaderClient,
    SiteTorrent,
    Subscription,
    SubscriptionActivity,
    SubscriptionDownloadAttempt,
    TorrentSource,
    WantedItem,
    WantedStatus,
)
from movieclaw_db.models.site_credential import ConfigStatus
from movieclaw_downloader.models import SubmitResult, TorrentFile, TorrentStatus
from movieclaw_downloader.torrent import compute_info_hash
from movieclaw_matcher import QualitySnapshot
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
    def __init__(
        self,
        files: list[tuple[str, int]],
        *,
        fail_delete: bool = False,
    ) -> None:
        self._files = files
        self.fail_delete = fail_delete
        self.submit_calls: list = []
        self.selection_calls: list[tuple[str, list[int]]] = []
        self.resume_calls: list[str] = []
        self.delete_calls: list[tuple[str, bool]] = []
        self._tags_by_hash: dict[str, list[str]] = {}

    async def submit(self, request) -> SubmitResult:
        self.submit_calls.append(request)
        info_hash = compute_info_hash(request.torrent_bytes).lower()
        self._tags_by_hash[info_hash] = list(request.tags or [])
        return SubmitResult(info_hash=info_hash, name="Whispers.of.Time.S01", already_exists=False)

    async def get_torrent(self, info_hash: str, *, include_files: bool = True) -> TorrentStatus:
        return TorrentStatus(
            info_hash=info_hash,
            name="Whispers.of.Time.S01",
            state="paused",
            progress=0.0,
            completed=False,
            save_path="/downloads",
            tags=self._tags_by_hash.get(info_hash.lower(), []),
            files=[TorrentFile(path=path, size_bytes=size) for path, size in self._files],
        )

    async def set_file_selection(self, info_hash: str, selected_indices: list[int]) -> None:
        self.selection_calls.append((info_hash, selected_indices))

    async def resume(self, info_hash: str) -> None:
        self.resume_calls.append(info_hash)

    async def delete_torrent(self, info_hash: str, *, delete_files: bool = False) -> None:
        if self.fail_delete:
            raise RuntimeError("qBittorrent 拒绝删除任务")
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
    forecast_map: dict[int, dict] | None = None,
    rule_spec: dict | None = None,
    upgrade_episodes: set[int] | None = None,
    episode_caps: dict | None = None,
) -> int:
    rule_set = await RuleSetService(session).create("兜底", rule_spec or {})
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
        episode_caps=episode_caps,
    )
    assert sub.id is not None
    low_snapshot = QualitySnapshot(
        resolution="1080p",
        media_source="WEB-DL",
        resolution_verified=True,
        source_evidence="consistent_declaration",
    ).model_dump(mode="json")
    rows = (
        await session.execute(select(WantedItem).where(WantedItem.subscription_id == sub.id))
    ).scalars().all()
    for row in rows:
        if row.episode_number not in wanted_episodes:
            row.status = WantedStatus.IMPORTED
            if upgrade_episodes and row.episode_number in upgrade_episodes:
                row.quality = low_snapshot
        if forecast_map and row.episode_number in forecast_map:
            row.release_forecast = forecast_map[row.episode_number]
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
_PACK_FILES_E01_E08 = [
    (f"Whispers.of.Time.S01/Whispers.of.Time.S01E{ep:02d}.2160p.WEB-DL.mkv", 8_500_000_000)
    for ep in range(1, 9)
]
_S01_PACK_ATTRS = {
    "media_type": "tv",
    "year": 2026,
    "seasons": [1],
    "resolution": "2160p",
    "media_source": "WEB-DL",
}
_FORECAST_DEC30 = {
    "version": 1,
    "target_air_date": "2026-12-30",
    "window_start": "2026-12-30T08:57:00+00:00",
    "predicted_at": "2026-12-30T09:57:00+00:00",
}


async def test_rule_mode_pack_before_window_skips_while_in_window_and_single_dispatch(
    db, monkeypatch
) -> None:
    """验收用例 1 + P1-2：
    - 早于当日预测窗口下界（07:26 < 08:57 UTC）的整季包不认领 E07/E08；
    - 同日明确集号单集 S01E07 仍可正常投递；
    - 早于中位数 7 分钟但在窗口内（09:50 >= 08:57 UTC）的完整整季包正常投递 E08（选择性只下 E08）。
    """
    torrent_bytes = _make_torrent_bytes()
    expected_hash = compute_info_hash(torrent_bytes).lower()
    fake_site = _FakeSite(torrent_bytes)
    fake_dl = _FakeDownloader(_PACK_FILES_E01_E08)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    async with db.session() as session:
        sub_id = await _setup_rule_subscription(
            session,
            wanted_episodes={7, 8},
            forecast_map={7: _FORECAST_DEC30, 8: _FORECAST_DEC30},
        )
        # 1. 07:26 UTC（早于 window_start 08:57 UTC）发布的半季包：不认领
        early_pack = await _insert_torrent(
            session,
            torrent_id="1324477",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 7, 26, 33),
        )
        summary = await evaluate_and_dispatch(session, [early_pack], source="被动匹配")
        assert summary.dispatched_units == 0
        assert fake_dl.submit_calls == []
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[7].status == WantedStatus.WANTED
        assert wanted[8].status == WantedStatus.WANTED

        # 2. 同日 07:26 UTC 发布的明确集号单集 S01E07：正常直投
        single_e07 = await _insert_torrent(
            session,
            torrent_id="1324499",
            title="Whispers of Time S01E07 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs={**_S01_PACK_ATTRS, "episodes": [7]},
            publish_time=datetime(2026, 12, 30, 7, 26, 33),
        )
        summary2 = await evaluate_and_dispatch(session, [single_e07], source="被动匹配")
        assert summary2.dispatched_units == 1
        assert fake_dl.submit_calls[0].paused is False
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[7].status == WantedStatus.GRABBED
        assert wanted[8].status == WantedStatus.WANTED

        # 3. 09:50 UTC（早于中位数 09:57 UTC 7 分钟，但在 window_start 08:57 UTC 之后）
        #    发布的完整 E01-E08 整季包：正常覆盖并选择性只下 E08（索引 7）
        in_window_pack = await _insert_torrent(
            session,
            torrent_id="1324505",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-COMPLETE",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 9, 50, 0),
        )
        summary3 = await evaluate_and_dispatch(session, [in_window_pack], source="被动匹配")
        assert summary3.dispatched_units == 1
        assert fake_dl.selection_calls == [(expected_hash, [7])]
        assert fake_dl.resume_calls == [expected_hash]
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[8].status == WantedStatus.GRABBED


async def test_rule_mode_pack_next_day_after_air_date_is_not_blocked_by_forecast(
    db, monkeypatch
) -> None:
    """P1-2 场景 B：播出日为 12-29，预测落在次日 02:00 UTC（窗口 01:00 UTC），
    完整包在播出次日 00:30 UTC 发布 → 非播出当天，正常投递且只下 E05。"""
    torrent_bytes = _make_torrent_bytes()
    expected_hash = compute_info_hash(torrent_bytes).lower()
    fake_site = _FakeSite(torrent_bytes)
    fake_dl = _FakeDownloader(_PACK_FILES_E01_E08)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    async with db.session() as session:
        sub_id = await _setup_rule_subscription(
            session,
            wanted_episodes={5},
            forecast_map={
                5: {
                    "version": 1,
                    "target_air_date": "2026-12-29",
                    "window_start": "2026-12-30T01:00:00+00:00",
                    "predicted_at": "2026-12-30T02:00:00+00:00",
                }
            },
        )
        next_day_pack = await _insert_torrent(
            session,
            torrent_id="1324510",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 0, 30, 0),
        )
        summary = await evaluate_and_dispatch(session, [next_day_pack], source="被动匹配")
        assert summary.dispatched_units == 1
        assert fake_dl.selection_calls == [(expected_hash, [4])]
        assert fake_dl.resume_calls == [expected_hash]
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[5].status == WantedStatus.GRABBED


async def test_rule_mode_confirmed_missing_files_removes_paused_task_and_records_negative_memory(
    db, monkeypatch
) -> None:
    """验收用例 2：规则模式下，文件清单全部视频可解析且所需集全部缺失 →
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
        sub_id = await _setup_rule_subscription(session, wanted_episodes={7, 8})
        pack = await _insert_torrent(
            session,
            torrent_id="1324477",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs=_S01_PACK_ATTRS,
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
        assert activities[0].payload["task_removed"] is True

        # 第二轮再评估同一颗种子：负面记忆生效，选种阶段直接跳过
        summary2 = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary2.dispatched_units == 0
        assert len(fake_dl.submit_calls) == 1
        assert len(fake_site.download_calls) == 1


async def test_rule_mode_partial_missing_selects_present_episode_immediately(
    db, monkeypatch
) -> None:
    """P1-1 自动路径：缺 E05 与 E07、包内只有 E01-E05 → 首轮不整包拒绝，
    直接选择性只下 S01E05.mkv（跳过 E01-E04），无需等待冷却重试。"""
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
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )

        summary = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary.dispatched_units == 2
        assert fake_dl.delete_calls == []
        assert fake_dl.selection_calls == [(expected_hash, [4])]
        assert fake_dl.resume_calls == [expected_hash]
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[5].status == WantedStatus.GRABBED


async def test_manual_grab_partial_missing_succeeds_and_all_missing_raises_accurate_error(
    db, monkeypatch
) -> None:
    """P1-1 手动选种：
    1. 缺 E05/E07、包内 E01-E05 → 首次点击即成功，选择性只下 E05（即使工单带预测）；
    2. 缺 E07/E08、包内 E01-E05 → 移除暂停任务，抛出准确 BadRequestException（缺集提示），
       不再误报「刚被自动管线抢先投递」。
    """
    torrent_bytes = _make_torrent_bytes()
    expected_hash = compute_info_hash(torrent_bytes).lower()
    fake_site = _FakeSite(torrent_bytes)
    fake_dl = _FakeDownloader(_PACK_FILES_E01_E05)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    # 场景 1：部分缺集（缺 E05、E07，包内 E01-E05）→ 手动选种直接只下 E05
    async with db.session() as session:
        sub_id = await _setup_rule_subscription(
            session,
            wanted_episodes={5, 7},
            forecast_map={7: _FORECAST_DEC30},
        )
        covered = await grab_manual(
            session,
            sub_id,
            site_id="mteam",
            torrent_id="1324477",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs=_S01_PACK_ATTRS,
            download_url="https://example.org/download.php?id=1324477",
            publish_time=datetime(2026, 12, 30, 7, 26, 33),
        )
        assert {(w.season_number, w.episode_number) for w in covered} == {(1, 5), (1, 7)}
        assert fake_dl.delete_calls == []
        assert fake_dl.selection_calls == [(expected_hash, [4])]
        assert fake_dl.resume_calls == [expected_hash]

    # 场景 2：全部缺集（缺 E07、E08，包内 E01-E05）→ 移除暂停任务并报准确缺集提示
    fake_dl2 = _FakeDownloader(_PACK_FILES_E01_E05)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl2)
    async with db.session() as session:
        for attempt in (await session.execute(select(SubscriptionDownloadAttempt))).scalars().all():
            await session.delete(attempt)
        rows = (await session.execute(select(WantedItem))).scalars().all()
        for row in rows:
            row.status = (
                WantedStatus.WANTED if row.episode_number in {7, 8} else WantedStatus.IMPORTED
            )
            row.info_hash = None
            row.grabbed_at = None
            session.add(row)
        sub = (await session.execute(select(Subscription))).scalar_one()
        assert sub.id is not None
        await session.commit()

        with pytest.raises(BadRequestException) as exc:
            await grab_manual(
                session,
                sub.id,
                site_id="mteam",
                torrent_id="1324477",
                title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
                attrs=_S01_PACK_ATTRS,
                download_url="https://example.org/download.php?id=1324477",
                publish_time=datetime(2026, 12, 30, 12, 0, 0),
            )
        assert exc.value.message_key == "subscription.smart.missingEpisodes"
        assert "S01E07" in exc.value.message and "S01E08" in exc.value.message
        assert fake_dl2.delete_calls == [(expected_hash, False)]
        assert fake_dl2.resume_calls == []


async def test_rule_mode_mixed_gap_and_upgrade_avoids_delete_loop(db, monkeypatch) -> None:
    """P1-3：缺口与洗版混合（场景 A 部分命中、场景 B 全部缺失）及纯洗版订阅，
    均不陷入每轮添加再删除的死循环。"""
    torrent_bytes = _make_torrent_bytes()
    expected_hash = compute_info_hash(torrent_bytes).lower()
    fake_site = _FakeSite(torrent_bytes)
    upgrade_rule = {
        "upgrade_source": "web-dl",
        "cutoff_resolution": "2160p",
    }

    # 场景 A：缺 E05，E03 可洗版，包内有 E04、E05 → 首轮直接选择 E05 下载
    fake_dl_a = _FakeDownloader(
        [
            ("Whispers.of.Time.S01/Whispers.of.Time.S01E04.2160p.WEB-DL.mkv", 8_500_000_000),
            ("Whispers.of.Time.S01/Whispers.of.Time.S01E05.2160p.WEB-DL.mkv", 8_500_000_000),
        ]
    )
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl_a)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    async with db.session() as session:
        sub_id = await _setup_rule_subscription(
            session,
            wanted_episodes={5},
            upgrade_episodes={3},
            rule_spec=upgrade_rule,
        )
        pack = await _insert_torrent(
            session,
            torrent_id="1324600",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )
        summary_a = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary_a.dispatched_units >= 1
        assert fake_dl_a.delete_calls == []
        assert fake_dl_a.selection_calls == [(expected_hash, [1])]
        assert fake_dl_a.resume_calls == [expected_hash]
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[5].status == WantedStatus.GRABBED

    # 场景 B：缺 E05、E03 可洗版，包内只有 E01、E02（均不含）→ 首轮拒收并记忆 E03/E05，
    # 次轮不再重复添加删除；再验证纯洗版订阅（仅 E03 可洗版、无缺口）同样读到负面记忆
    fake_dl_b = _FakeDownloader(_PACK_FILES_E01_E05[:2])
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl_b)
    async with db.session() as session:
        rows = (await session.execute(select(WantedItem))).scalars().all()
        for row in rows:
            if row.episode_number == 5:
                row.status = WantedStatus.WANTED
                row.info_hash = None
                row.grabbed_at = None
            elif row.episode_number == 3:
                row.status = WantedStatus.IMPORTED
            else:
                row.status = WantedStatus.IMPORTED
                row.quality = None
            session.add(row)
        # 清理场景 A 的 attempt
        for a in (await session.execute(select(SubscriptionDownloadAttempt))).scalars().all():
            await session.delete(a)
        await session.commit()

        pack_b = await _insert_torrent(
            session,
            torrent_id="1324601",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-MISS",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )
        # 仅留 E03 可洗版、其他已入库集不在 upgrade_blocked 干扰
        for row in (await session.execute(select(WantedItem))).scalars().all():
            if row.episode_number not in {3, 5}:
                row.in_scope = False
                session.add(row)
        await session.commit()

        s1 = await evaluate_and_dispatch(session, [pack_b], source="被动匹配")
        assert s1.dispatched_units == 0
        assert len(fake_dl_b.submit_calls) == 1
        assert fake_dl_b.delete_calls == [(expected_hash, False)]

        # 第二轮：E05 与 E03 均被 content_missing 过滤，不再投递也不再增删任务
        s2 = await evaluate_and_dispatch(session, [pack_b], source="被动匹配")
        assert s2.dispatched_units == 0
        assert len(fake_dl_b.submit_calls) == 1

        # 变为纯洗版订阅（E05 已入库、仅 E03 可洗版）：同样加载 content_missing 并跳过
        for row in (await session.execute(select(WantedItem))).scalars().all():
            if row.episode_number == 5:
                row.status = WantedStatus.IMPORTED
                row.in_scope = False
                session.add(row)
        await session.commit()

        s3 = await evaluate_and_dispatch(session, [pack_b], source="被动匹配")
        assert s3.dispatched_units == 0
        assert len(fake_dl_b.submit_calls) == 1


async def test_rule_mode_delete_paused_task_failure_records_activity_notice(
    db, monkeypatch
) -> None:
    """P2-1：移除暂停任务失败时，仍不恢复下载、工单退回 wanted，并在活动中明确说明任务未删除。"""
    torrent_bytes = _make_torrent_bytes()
    fake_site = _FakeSite(torrent_bytes)
    fake_dl = _FakeDownloader(_PACK_FILES_E01_E05, fail_delete=True)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    async with db.session() as session:
        sub_id = await _setup_rule_subscription(session, wanted_episodes={7, 8})
        pack = await _insert_torrent(
            session,
            torrent_id="1324477",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )

        summary = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary.dispatched_units == 0
        assert fake_dl.resume_calls == []
        wanted = await _wanted_by_ep(session, sub_id)
        assert wanted[7].status == WantedStatus.WANTED
        assert wanted[8].status == WantedStatus.WANTED

        activities = (
            await session.execute(
                select(SubscriptionActivity).where(
                    SubscriptionActivity.subscription_id == sub_id,
                    SubscriptionActivity.type == ActivityType.DISPATCH_FAILED,
                )
            )
        ).scalars().all()
        assert len(activities) == 1
        assert activities[0].payload["task_removed"] is False
        assert "保留未删除" in activities[0].message


async def test_rule_mode_episode_caps_unclear_files_do_not_record_content_missing(
    db, monkeypatch
) -> None:
    """P2-3：带 episode_caps 的规则订阅走严格选择，遇到无法解析的视频文件时
    不写入永久 content_missing 负面记忆。"""
    torrent_bytes = _make_torrent_bytes()
    fake_site = _FakeSite(torrent_bytes)
    fake_dl = _FakeDownloader(
        [
            ("Whispers.of.Time.S01/Whispers.of.Time.S01E01.mkv", 8_000_000_000),
            ("Whispers.of.Time.S01/unparseable_episode.mkv", 8_000_000_000),
        ]
    )
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    async with db.session() as session:
        sub_id = await _setup_rule_subscription(
            session,
            wanted_episodes={7},
            episode_caps={1: EpisodeCap(1, 7)},
        )
        pack = await _insert_torrent(
            session,
            torrent_id="1324700",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )
        summary = await evaluate_and_dispatch(session, [pack], source="被动匹配")
        assert summary.dispatched_units == 0
        assert fake_dl.resume_calls == []
        attempts = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id
                )
            )
        ).scalars().all()
        assert attempts == []


async def test_replacement_confirmed_missing_records_negative_memory(db, monkeypatch) -> None:
    """P2-2：换源路径遇到清单确认缺集的候选包时，写入负面记忆，下次换源不再重复尝试。"""
    torrent_bytes = _make_torrent_bytes(b"Replacement.Pack.S01")
    expected_hash = compute_info_hash(torrent_bytes).lower()
    fake_site = _FakeSite(torrent_bytes)
    fake_dl = _FakeDownloader(_PACK_FILES_E01_E05)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl)
    monkeypatch.setattr(
        torrent_submit_service, "get_site_access", lambda: _FakeSiteAccess(fake_site)
    )

    async with db.session() as session:
        sub_id = await _setup_rule_subscription(session, wanted_episodes={7})
        dl = (await session.execute(select(DownloaderClient))).scalar_one()

        old_hash = "9" * 40
        e07 = (await _wanted_by_ep(session, sub_id))[7]
        e07.status = WantedStatus.GRABBED
        e07.info_hash = old_hash
        session.add(e07)
        old_attempt = SubscriptionDownloadAttempt(
            subscription_id=sub_id,
            downloader_id=dl.id,
            info_hash=old_hash,
            site_id="chdbits",
            torrent_id="10001",
            torrent_title="Stalled S01E07",
            units=[[1, 7]],
            quality={"resolution": "1080p", "media_source": "WEB-DL"},
            status=DownloadAttemptStatus.REPLACEMENT_PENDING,
            last_progress_at=datetime(2026, 12, 30, 10, 0, 0),
        )
        session.add(old_attempt)
        await session.commit()
        await session.refresh(old_attempt)

        bad_pack = await _insert_torrent(
            session,
            torrent_id="1324800",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-UBWEB",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )

        # 第一轮换源：尝试 bad_pack，清单确认缺 E07 → 删暂停任务、记 FAILED + content_missing
        ok1 = await _try_candidates(session, old_attempt, [bad_pack], source="换源")
        assert ok1 is False
        assert fake_dl.delete_calls == [(expected_hash, False)]
        assert fake_dl.resume_calls == []
        recorded = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id,
                    SubscriptionDownloadAttempt.info_hash == expected_hash,
                )
            )
        ).scalar_one()
        assert recorded.status == DownloadAttemptStatus.FAILED
        assert recorded.content_missing == {
            "units": [[1, 7]],
            "sources": [["mteam", "1324800"]],
        }

        # 第二轮换源：同一候选已被排除，不再重复下载或提交
        ok2 = await _try_candidates(session, old_attempt, [bad_pack], source="换源")
        assert ok2 is False
        assert len(fake_dl.submit_calls) == 1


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
            attrs=_S01_PACK_ATTRS,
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


@pytest.mark.parametrize(
    "template",
    [
        "Whispers.of.Time.S01/Whispers.of.Time.S01E{ep:02d}.1920x1080.WEB-DL.mkv",
        "Whispers.of.Time.S01/Whispers.of.Time.S01E{ep:02d}.3840x2160.WEB-DL.mkv",
        "Whispers.of.Time.S01/Whispers.of.Time.S01E{ep:02d}-2026.WEB-DL.mkv",
    ],
)
async def test_rule_mode_resolution_and_year_filenames_keep_selective_and_missing_guard(
    db, monkeypatch, template
) -> None:
    """二次复审 P1 回归：文件名带 1920x1080 / 3840x2160 / -2026 年份时：
    1. 完整包 E01-E08 缺 E07/E08 → 仅选择性下载 E07、E08，不退回整包；
    2. 半季包 E01-E05 缺 E05/E07 → 仅选择性下载 E05，不退回整包；
    3. 半季包 E01-E05 缺 E07/E08 → 正确判定全部缺集并移除暂停任务、记负面记忆。
    """
    full_files = [(template.format(ep=ep), 8_500_000_000) for ep in range(1, 9)]
    half_files = full_files[:5]

    # 1. 完整包 E01-E08，缺 E07、E08 → 只下索引 [6, 7]
    torrent_full = _make_torrent_bytes(b"Whispers.Full.Res")
    hash_full = compute_info_hash(torrent_full).lower()
    fake_dl_full = _FakeDownloader(full_files)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl_full)
    monkeypatch.setattr(
        torrent_submit_service,
        "get_site_access",
        lambda: _FakeSiteAccess(_FakeSite(torrent_full)),
    )

    async with db.session() as session:
        sub_id = await _setup_rule_subscription(session, wanted_episodes={7, 8})
        pack_full = await _insert_torrent(
            session,
            torrent_id="1324901",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-FULL",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )
        summary_full = await evaluate_and_dispatch(session, [pack_full], source="被动匹配")
        assert summary_full.dispatched_units == 2
        assert fake_dl_full.delete_calls == []
        assert fake_dl_full.selection_calls == [(hash_full, [6, 7])]
        assert fake_dl_full.resume_calls == [hash_full]

    # 2. 半季包 E01-E05，缺 E05、E07 → 部分命中，只下索引 [4]（E05）
    torrent_partial = _make_torrent_bytes(b"Whispers.Half.Partial")
    hash_partial = compute_info_hash(torrent_partial).lower()
    fake_dl_partial = _FakeDownloader(half_files)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl_partial)
    monkeypatch.setattr(
        torrent_submit_service,
        "get_site_access",
        lambda: _FakeSiteAccess(_FakeSite(torrent_partial)),
    )
    async with db.session() as session:
        rows = (
            await session.execute(select(WantedItem).where(WantedItem.subscription_id == sub_id))
        ).scalars().all()
        for row in rows:
            row.status = (
                WantedStatus.WANTED if row.episode_number in {5, 7} else WantedStatus.IMPORTED
            )
            row.info_hash = None
            row.grabbed_at = None
            session.add(row)
        await session.commit()

        pack_partial = await _insert_torrent(
            session,
            torrent_id="1324902",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-HALF1",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )
        summary_partial = await evaluate_and_dispatch(session, [pack_partial], source="被动匹配")
        assert summary_partial.dispatched_units == 2
        assert fake_dl_partial.delete_calls == []
        assert fake_dl_partial.selection_calls == [(hash_partial, [4])]
        assert fake_dl_partial.resume_calls == [hash_partial]

    # 3. 半季包 E01-E05，缺 E07、E08 → 全部缺失，移除暂停任务并记负面记忆
    torrent_miss = _make_torrent_bytes(b"Whispers.Half.Miss")
    hash_miss = compute_info_hash(torrent_miss).lower()
    fake_dl_miss = _FakeDownloader(half_files)
    monkeypatch.setattr(torrent_submit_service, "create_downloader", lambda cfg: fake_dl_miss)
    monkeypatch.setattr(
        torrent_submit_service,
        "get_site_access",
        lambda: _FakeSiteAccess(_FakeSite(torrent_miss)),
    )
    async with db.session() as session:
        rows = (
            await session.execute(select(WantedItem).where(WantedItem.subscription_id == sub_id))
        ).scalars().all()
        for row in rows:
            row.status = (
                WantedStatus.WANTED if row.episode_number in {7, 8} else WantedStatus.IMPORTED
            )
            row.info_hash = None
            row.grabbed_at = None
            session.add(row)
        await session.commit()

        pack_miss = await _insert_torrent(
            session,
            torrent_id="1324903",
            title="Whispers of Time S01 2026 2160p WEB-DL H.265 AAC 2.0-HALF2",
            attrs=_S01_PACK_ATTRS,
            publish_time=datetime(2026, 12, 30, 12, 0, 0),
        )
        summary_miss = await evaluate_and_dispatch(session, [pack_miss], source="被动匹配")
        assert summary_miss.dispatched_units == 0
        assert fake_dl_miss.delete_calls == [(hash_miss, False)]
        assert fake_dl_miss.resume_calls == []
        attempt = (
            await session.execute(
                select(SubscriptionDownloadAttempt).where(
                    SubscriptionDownloadAttempt.subscription_id == sub_id,
                    SubscriptionDownloadAttempt.info_hash == hash_miss,
                )
            )
        ).scalar_one()
        assert attempt.content_missing == {
            "units": [[1, 7], [1, 8]],
            "sources": [["mteam", "1324903"]],
        }
