# ruff: noqa: F811
"""Issue #1432 回归测试：带时效签名的种子下载链接刷新、4xx 重试、已入库僵尸意图取消与错误分类。"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlmodel import select
from tests.api.test_smart_submit_real_path import FakeQbit, _torrent
from tests.api.test_smart_subscription import smart_sub
from tests.api.test_subscription_pipeline import _insert_torrent, _wanted_map, db  # noqa: F401

from movieclaw_api.core.config import get_settings
from movieclaw_api.schemas.search import TorrentHit
from movieclaw_api.services.subscription.matching import evaluate_and_dispatch
from movieclaw_api.services.subscription.smart_scheduler import recover_submissions
from movieclaw_api.services.subscription.smart_submission import SMART_LINK_FAILURE_MAX_ATTEMPTS
from movieclaw_api.services.subscription.wanted_search import _persist_hits
from movieclaw_api.services.torrent_submit import TorrentFetchClientError, submit_torrent
from movieclaw_db.crypto import init_secret_box, reset_secret_box
from movieclaw_db.models import (
    ActivityType,
    ClientType,
    DownloadAttemptStatus,
    SiteTorrent,
    SubscriptionActivity,
    SubscriptionDownloadAttempt,
    TorrentSource,
    WantedStatus,
    utcnow,
)
from movieclaw_db.models.site_credential import ConfigStatus
from movieclaw_db.repositories import TorrentObservation, TorrentRepository
from movieclaw_db.repositories.downloader_repo import DownloaderRepository
from movieclaw_downloader.torrent import compute_info_hash
from movieclaw_tracker.frameworks.nexusphp import NexusPHPSite
from movieclaw_tracker.http import HttpClient
from movieclaw_tracker.models import SearchResult, TorrentDetail, TorrentListItem
from movieclaw_tracker.registry import get_site_config, load_all_sites


def _http_status_error(status: int, url: str) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", url)
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(
        f"Client error '{status}' for url '{url}'", request=request, response=response
    )


def _single_ep_torrent(name: str, episode_file: str) -> bytes:
    return _torrent(name, [episode_file])


def _setup_downloader_env(monkeypatch, tmp_path):
    FakeQbit.tasks, FakeQbit.files, FakeQbit.deleted = {}, {}, []
    monkeypatch.setattr("movieclaw_api.services.torrent_submit.create_downloader", FakeQbit)
    monkeypatch.setattr(
        "movieclaw_api.services.subscription.smart_submission.create_downloader",
        FakeQbit,
        raising=False,
    )
    monkeypatch.setattr("movieclaw_downloader.factory.create_downloader", FakeQbit)
    monkeypatch.setenv("SUBSCRIPTION_DISPATCH_DRY_RUN", "false")
    get_settings.cache_clear()
    reset_secret_box()
    init_secret_box(None, tmp_path / "refresh.secret")


async def _create_active_qbit(session):
    row = await DownloaderRepository(session).create(
        name="qBittorrent",
        client_type=ClientType.QBITTORRENT,
        url="http://qbit.invalid",
        username="admin",
        password="x",
        save_path="/downloads",
    )
    row.status = ConfigStatus.ACTIVE
    await session.commit()
    return row


async def _insert_ep_torrent(
    session,
    torrent_id: str,
    title: str,
    *,
    site_id: str = "hdsky",
    download_url: str,
    detail_url: str | None = None,
    episode: int = 1,
) -> SiteTorrent:
    row = await _insert_torrent(
        session,
        torrent_id,
        title,
        {
            "media_type": "tv",
            "year": 2024,
            "seasons": [1],
            "episodes": [episode],
            "resolution": "1080p",
            "media_source": "WEB-DL",
            "release_group": "A",
        },
        site_id=site_id,
    )
    row.download_url = download_url
    row.detail_url = detail_url
    await session.commit()
    return row


# ---------------------------------------------------------------------------
# 1. TorrentRepository & wanted_search: download_url 可刷新且不污染重评队列
# ---------------------------------------------------------------------------


async def test_torrent_repo_refreshes_download_url_without_rematch_flood(db):
    """每次观测到新的非空 download_url 必须覆盖旧值；非空→非空轮换不触发 rematch 入队。"""
    old_url = "https://hdsky.me/download.php?id=648638&t=1798164977&sign=old"
    new_url = "https://hdsky.me/download.php?id=648638&t=1798169999&sign=new"

    async with db.session() as session:
        repo = TorrentRepository(session)
        await repo.upsert(
            TorrentObservation(
                site_id="hdsky",
                torrent_id="648638",
                source=TorrentSource.LIST,
                title="Test Show S01E01 2160p WEB-DL",
                download_url=old_url,
            )
        )
        row = await repo.get("hdsky", "648638")
        assert row is not None and row.download_url == old_url
        initial_rev = row.rematch_revision

        # 新签名必须覆盖旧值，但不能因为签名轮换把全站种子塞进被动重评队列
        await repo.bulk_upsert(
            [
                TorrentObservation(
                    site_id="hdsky",
                    torrent_id="648638",
                    source=TorrentSource.SEARCH,
                    title="Test Show S01E01 2160p WEB-DL",
                    download_url=new_url,
                )
            ]
        )
        row = await repo.get("hdsky", "648638")
        assert row is not None
        assert row.download_url == new_url
        assert row.rematch_revision == initial_rev

        # 空值观测必须保留已有 download_url
        await repo.upsert(
            TorrentObservation(
                site_id="hdsky",
                torrent_id="648638",
                source=TorrentSource.LIST,
                title="Test Show S01E01 2160p WEB-DL",
                download_url=None,
            )
        )
        row = await repo.get("hdsky", "648638")
        assert row is not None and row.download_url == new_url


async def test_wanted_search_persist_hits_reads_back_refreshed_download_url(db):
    """wanted_search._persist_hits 在 bulk_upsert 后回读到的行必须带新链接而非过期缓存。"""
    old_url = "https://hdsky.me/download.php?id=648638&t=1000&sign=stale"
    fresh_url = "https://hdsky.me/download.php?id=648638&t=9999&sign=fresh"

    async with db.session() as session:
        await TorrentRepository(session).upsert(
            TorrentObservation(
                site_id="hdsky",
                torrent_id="648638",
                source=TorrentSource.LIST,
                title="Test Show S01E01 2160p WEB-DL",
                download_url=old_url,
            )
        )
        rows = await _persist_hits(
            session,
            [
                TorrentHit(
                    site_id="hdsky",
                    site_name="HDSky",
                    torrent_id="648638",
                    title="Test Show S01E01 2160p WEB-DL",
                    download_url=fresh_url,
                )
            ],
        )
        assert len(rows) == 1
        assert rows[0].download_url == fresh_url


# ---------------------------------------------------------------------------
# 2. NexusPHPSite.get_torrent_detail: 优先 passkey 链接 + 兼容裸 ID
# ---------------------------------------------------------------------------


async def test_nexusphp_detail_prefers_passkey_link_and_accepts_bare_id():
    """HDSky 详情页同时出现临时 t/sign 与长期 passkey 链接时优先取同种子 passkey 链接。"""
    load_all_sites()
    cfg = get_site_config("hdsky")
    assert cfg is not None

    detail_html = """
    <html><body>
      <h1 id="top">The Demon Hunter S01E109 2023 2160p WEB-DL</h1>
      <form action="download.php?id=999999&passkey=other&sign=other"></form>
      <form action="download.php?id=648638&t=1798164977&sign=temp"></form>
      <a href="download.php?id=648638&passkey=longlived123&sign=perm456">下载种子</a>
    </body></html>
    """
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, text=detail_html, request=request)

    client = HttpClient(transport=httpx.MockTransport(handler))
    try:
        site = NexusPHPSite(
            site_id="hdsky",
            base_url=cfg.base_url,
            client=client,
            auth_manager=SimpleNamespace(),  # type: ignore[arg-type]
            selectors=cfg.selectors,
            category_map=cfg.category_map,
        )
        detail = await site.get_torrent_detail("648638")
    finally:
        await client.close()

    assert seen_urls == ["https://hdsky.me/details.php?id=648638"]
    assert detail.torrent_id == "648638"
    assert (
        detail.download_url
        == "https://hdsky.me/download.php?id=648638&passkey=longlived123&sign=perm456"
    )


# ---------------------------------------------------------------------------
# 3. 端到端：过期 t/sign 链接 404 → 详情页/搜索刷新 → 200 → 投递成功
# ---------------------------------------------------------------------------


async def test_e2e_expired_url_404_refreshes_from_detail_and_dispatches(db, monkeypatch, tmp_path):
    """复现 #1432 案例一：伪造过期 t/sign 链接 404 → 刷新详情页 passkey 链接 → 200 → 投递成功。"""
    _setup_downloader_env(monkeypatch, tmp_path)
    expired_url = "https://hdsky.me/download.php?id=648638&t=1798164977&sign=expired"
    passkey_url = "https://hdsky.me/download.php?id=648638&passkey=secretkey&sign=goodsign"
    detail_url = "https://hdsky.me/details.php?id=648638"
    blob = _single_ep_torrent("Test Show S01E01", "Test.Show.S01E01.mkv")
    info_hash = compute_info_hash(blob)
    FakeQbit.files[info_hash] = ["Test Show S01E01/Test.Show.S01E01.mkv"]

    download_calls: list[str] = []
    detail_calls: list[str] = []

    async def download_torrent(url: str) -> bytes:
        download_calls.append(url)
        if url == expired_url:
            raise _http_status_error(404, url)
        if url == passkey_url:
            return blob
        raise AssertionError(f"unexpected url: {url}")

    async def get_torrent_detail(target: str) -> TorrentDetail:
        detail_calls.append(target)
        return TorrentDetail(
            torrent_id="648638",
            title="Test Show S01E01 1080p WEB-DL-A",
            download_url=passkey_url,
        )

    site_stub = SimpleNamespace(
        download_torrent=download_torrent, get_torrent_detail=get_torrent_detail
    )

    async def _get_site(_site_id: str):
        return site_stub

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access",
        lambda: SimpleNamespace(get=_get_site),
    )

    try:
        async with db.session() as session:
            await _create_active_qbit(session)
            sub = await smart_sub(session, wait_seconds=0)
            torrent = await _insert_ep_torrent(
                session,
                "648638",
                "Test Show S01E01 1080p WEB-DL-A",
                download_url=expired_url,
                detail_url=detail_url,
                episode=1,
            )
            await evaluate_and_dispatch(session, [torrent], source="主动搜索")

            intent = (await session.execute(select(SubscriptionDownloadAttempt))).scalar_one()
            assert intent.status == DownloadAttemptStatus.ACTIVE
            assert intent.info_hash == info_hash
            rows = await _wanted_map(session, sub.id)
            assert rows[(1, 1)].status == WantedStatus.GRABBED
            assert info_hash in FakeQbit.tasks

            # 验证先命中旧链接 404，再从详情页拿到 passkey 链接 200 并回写快照
            assert download_calls == [expired_url, passkey_url]
            assert detail_calls == [detail_url]
            refreshed_row = await TorrentRepository(session).get("hdsky", "648638")
            assert refreshed_row is not None and refreshed_row.download_url == passkey_url
    finally:
        reset_secret_box()


async def test_e2e_expired_url_404_falls_back_to_site_search_when_detail_unavailable(
    db, monkeypatch, tmp_path
):
    """详情页不支持或未拿到新链接时，自动通过站点重搜取回同 ID 新链接并成功投递。"""
    _setup_downloader_env(monkeypatch, tmp_path)
    expired_url = "https://hdsky.me/download.php?id=648415&t=1000&sign=expired"
    search_url = "https://hdsky.me/download.php?id=648415&t=2000&sign=fresh"
    blob = _single_ep_torrent("Snow Sword S01E05", "Snow.Sword.S01E05.mkv")
    info_hash = compute_info_hash(blob)
    FakeQbit.files[info_hash] = ["Snow Sword S01E05/Snow.Sword.S01E05.mkv"]

    download_calls: list[str] = []
    search_keywords: list[str] = []

    async def download_torrent(url: str) -> bytes:
        download_calls.append(url)
        if url == expired_url:
            raise _http_status_error(404, url)
        if url == search_url:
            return blob
        raise AssertionError(f"unexpected url: {url}")

    async def get_torrent_detail(_target: str):
        raise NotImplementedError("detail unsupported")

    async def search(query):
        search_keywords.append(query.keyword)
        return SearchResult(
            items=[
                TorrentListItem(
                    torrent_id="648415",
                    title="Snow Sword S01E05 1080p WEB-DL",
                    download_url=search_url,
                )
            ],
            page=1,
            total_pages=1,
        )

    site_stub = SimpleNamespace(
        download_torrent=download_torrent,
        get_torrent_detail=get_torrent_detail,
        search=search,
    )

    async def _get_site(_site_id: str):
        return site_stub

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access",
        lambda: SimpleNamespace(get=_get_site),
    )

    try:
        async with db.session() as session:
            await _create_active_qbit(session)
            await _insert_ep_torrent(
                session,
                "648415",
                "Snow Sword S01E05 1080p WEB-DL",
                download_url=expired_url,
            )
            result, _dl = await submit_torrent(
                session,
                site_id="hdsky",
                download_url=expired_url,
                torrent_id="648415",
                torrent_title="Snow Sword S01E05 1080p WEB-DL",
                tags=["movieclaw-sub"],
            )
            assert result.info_hash == info_hash
            assert download_calls == [expired_url, search_url]
            assert search_keywords == ["Snow Sword S01E05 1080p WEB-DL"]
            row = await TorrentRepository(session).get("hdsky", "648415")
            assert row is not None and row.download_url == search_url
    finally:
        reset_secret_box()


async def test_e2e_recover_submissions_syncs_refreshed_snapshot_url(db, monkeypatch, tmp_path):
    """已卡在 submitting 的旧意图在恢复前会同步 SiteTorrent 的新链接，避免继续重放过期 URL。"""
    _setup_downloader_env(monkeypatch, tmp_path)
    expired_url = "https://hdsky.me/download.php?id=648638&t=1000&sign=expired"
    fresh_url = "https://hdsky.me/download.php?id=648638&passkey=newkey&sign=newsign"
    blob = _single_ep_torrent("Test Show S01E01", "Test.Show.S01E01.mkv")
    info_hash = compute_info_hash(blob)
    FakeQbit.files[info_hash] = ["Test Show S01E01/Test.Show.S01E01.mkv"]

    download_calls: list[str] = []
    fail_first = {"flag": True}

    async def download_torrent(url: str) -> bytes:
        download_calls.append(url)
        if fail_first["flag"]:
            raise httpx.ReadTimeout("temporary site timeout")
        if url == fresh_url:
            return blob
        raise _http_status_error(404, url)

    site_stub = SimpleNamespace(download_torrent=download_torrent)

    async def _get_site(_site_id: str):
        return site_stub

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access",
        lambda: SimpleNamespace(get=_get_site),
    )

    try:
        async with db.session() as session:
            await _create_active_qbit(session)
            await smart_sub(session, wait_seconds=0)
            torrent = await _insert_ep_torrent(
                session,
                "648638",
                "Test Show S01E01 1080p WEB-DL-A",
                download_url=expired_url,
                episode=1,
            )
            start = utcnow()
            await evaluate_and_dispatch(session, [torrent], source="主动搜索")
            intent = (await session.execute(select(SubscriptionDownloadAttempt))).scalar_one()
            assert intent.status == DownloadAttemptStatus.SUBMITTING
            assert intent.submission["candidate"]["download_url"] == expired_url

            # 期间站点同步刷新了 SiteTorrent.download_url
            await TorrentRepository(session).upsert(
                TorrentObservation(
                    site_id="hdsky",
                    torrent_id="648638",
                    source=TorrentSource.LIST,
                    title="Test Show S01E01 1080p WEB-DL-A",
                    download_url=fresh_url,
                )
            )
            fail_first["flag"] = False
            await recover_submissions(session, now=start + timedelta(minutes=2))

            await session.refresh(intent)
            assert intent.status == DownloadAttemptStatus.ACTIVE
            assert intent.info_hash == info_hash
            # 恢复直接拿到刷新后的链接，没有再请求过期的 expired_url
            assert download_calls == [expired_url, fresh_url]
    finally:
        reset_secret_box()


# ---------------------------------------------------------------------------
# 4. 已入库僵尸意图恢复 → 取消（复现 #1432 案例三 #808）
# ---------------------------------------------------------------------------


async def test_e2e_recover_cancels_zombie_intent_when_targets_already_imported(
    db, monkeypatch, tmp_path
):
    """目标追踪项已入库时，即使意图处于退避中且重试过数百次，恢复前必须直接取消意图。"""
    _setup_downloader_env(monkeypatch, tmp_path)
    site_called = False

    async def _get_site(_site_id: str):
        nonlocal site_called
        site_called = True
        raise AssertionError("已入库意图不应再访问站点")

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access",
        lambda: SimpleNamespace(get=_get_site),
    )

    try:
        async with db.session() as session:
            await _create_active_qbit(session)
            sub = await smart_sub(session, wait_seconds=0)
            rows = await _wanted_map(session, sub.id)
            ep1 = rows[(1, 1)]
            ep1.status = WantedStatus.IMPORTED
            ep1.selection_state = {"reason": "reconciling"}
            now = utcnow()
            intent = SubscriptionDownloadAttempt(
                subscription_id=sub.id,
                info_hash="pending:zombie-808",
                site_id="hdsky",
                torrent_id="643014",
                torrent_title="Zombie Show S01E01 1080p WEB-DL",
                status=DownloadAttemptStatus.SUBMITTING,
                purpose="download",
                units=[[1, 1]],
                last_progress_at=now - timedelta(days=28),
                updated_at=now - timedelta(minutes=5),
                submission={
                    "candidate": {
                        "site_id": "hdsky",
                        "torrent_id": "643014",
                        "title": "Zombie Show S01E01 1080p WEB-DL",
                        "subtitle": "",
                        "attrs": {},
                        "download_url": "https://hdsky.me/download.php?id=643014&t=1&sign=dead",
                    },
                    "wanted_ids": [ep1.id],
                    "upgrade_ids": [],
                    "stage": "claimed",
                    "recover_failures": 268,
                    "retry_at": (now + timedelta(minutes=55)).isoformat(),
                },
            )
            session.add(intent)
            await session.commit()

            await recover_submissions(session, now=now)

            await session.refresh(intent)
            await session.refresh(ep1)
            assert intent.status == DownloadAttemptStatus.CANCELLED
            assert intent.submission["stage"] == "cancelled"
            assert intent.cleanup_note
            assert ep1.status == WantedStatus.IMPORTED
            assert site_called is False
            assert not FakeQbit.tasks
    finally:
        reset_secret_box()


# ---------------------------------------------------------------------------
# 5. 区分链接失效（有限重试→终态释放）与瞬态网络/下载器故障（保留指数退避）
# ---------------------------------------------------------------------------


async def test_e2e_permanent_404_terminates_after_finite_retries_and_allows_fallback_candidate(
    db, monkeypatch, tmp_path
):
    """刷新后仍持续 404 的候选在有限重试后进入终态并释放重找，下一轮自动切到其他健康候选。"""
    _setup_downloader_env(monkeypatch, tmp_path)
    dead_url = "https://hdsky.me/download.php?id=648638&t=1000&sign=deadsecret"
    live_url = "https://chdbits.invalid/download.php?id=777&passkey=live"
    live_blob = _single_ep_torrent("Test Show S01E01 Live", "Test.Show.S01E01.mkv")
    live_hash = compute_info_hash(live_blob)
    FakeQbit.files[live_hash] = ["Test Show S01E01 Live/Test.Show.S01E01.mkv"]

    async def _dead_download(url: str) -> bytes:
        raise _http_status_error(404, url)

    async def _dead_detail(target: str):
        raise _http_status_error(404, f"https://hdsky.me/details.php?id={target}")

    async def _empty_search(_query):
        return SearchResult(items=[], page=1, total_pages=1)

    async def _live_download(url: str) -> bytes:
        assert url == live_url
        return live_blob

    sites = {
        "hdsky": SimpleNamespace(
            download_torrent=_dead_download,
            get_torrent_detail=_dead_detail,
            search=_empty_search,
        ),
        "chdbits": SimpleNamespace(download_torrent=_live_download),
    }

    async def _get_site(site_id: str):
        return sites[site_id]

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access",
        lambda: SimpleNamespace(get=_get_site),
    )

    try:
        async with db.session() as session:
            await _create_active_qbit(session)
            sub = await smart_sub(session, wait_seconds=0)
            dead_row = await _insert_ep_torrent(
                session,
                "648638",
                "Test Show S01E01 1080p WEB-DL-A",
                site_id="hdsky",
                download_url=dead_url,
                episode=1,
            )
            live_row = await _insert_ep_torrent(
                session,
                "777",
                "Test Show S01E01 1080p WEB-DL-B",
                site_id="chdbits",
                download_url=live_url,
                episode=1,
            )
            t0 = utcnow()
            # 第 1 次尝试：dead_row 胜出但取种 404
            await evaluate_and_dispatch(session, [dead_row], source="主动搜索")
            intent = (await session.execute(select(SubscriptionDownloadAttempt))).scalar_one()
            assert intent.status == DownloadAttemptStatus.SUBMITTING
            assert intent.submission["link_failures"] == 1
            assert intent.submission["last_error_kind"] == "link_invalid"
            # 敏感签名不得明文写入 cleanup_note
            assert "deadsecret" not in (intent.cleanup_note or "")

            # 继续恢复直至达到有限重试上限
            cursor = t0
            for expected_attempt in range(2, SMART_LINK_FAILURE_MAX_ATTEMPTS + 1):
                cursor += timedelta(hours=2)
                await recover_submissions(session, now=cursor)
                await session.refresh(intent)
                if expected_attempt < SMART_LINK_FAILURE_MAX_ATTEMPTS:
                    assert intent.status == DownloadAttemptStatus.SUBMITTING
                    assert intent.submission["link_failures"] == expected_attempt
                else:
                    assert intent.status == DownloadAttemptStatus.FAILED
                    assert intent.submission["stage"] == "rejected"
                    assert intent.submission["link_failures"] == SMART_LINK_FAILURE_MAX_ATTEMPTS

            # 释放回 wanted 且记录了失败活动与可读原因
            rows = await _wanted_map(session, sub.id)
            assert rows[(1, 1)].status == WantedStatus.WANTED
            assert rows[(1, 1)].selection_state["reason"] == "candidate_rejected"
            failed_activity = (
                await session.execute(
                    select(SubscriptionActivity).where(
                        SubscriptionActivity.type == ActivityType.DISPATCH_FAILED
                    )
                )
            ).scalar_one()
            assert failed_activity.payload["error_kind"] == "link_invalid"
            assert failed_activity.payload["status_code"] == 404

            # 下一轮选种排除失效源，自动投递健康候选
            await evaluate_and_dispatch(session, [dead_row, live_row], source="重找")
            attempts = (
                (await session.execute(select(SubscriptionDownloadAttempt))).scalars().all()
            )
            assert len(attempts) == 2
            active = [a for a in attempts if a.status == DownloadAttemptStatus.ACTIVE]
            assert len(active) == 1 and active[0].site_id == "chdbits"
            assert live_hash in FakeQbit.tasks
    finally:
        reset_secret_box()


async def test_e2e_transient_errors_keep_backoff_and_recover_without_rejecting(
    db, monkeypatch, tmp_path
):
    """瞬态故障（如 429 限流 / 超时 / 刷新时网络超时）不计入链接失效上限，恢复后正常投递。"""
    _setup_downloader_env(monkeypatch, tmp_path)
    url = "https://hdsky.me/download.php?id=648700&t=1000&sign=ok"
    blob = _single_ep_torrent("Test Show S01E01 Transient", "Test.Show.S01E01.mkv")
    info_hash = compute_info_hash(blob)
    FakeQbit.files[info_hash] = ["Test Show S01E01 Transient/Test.Show.S01E01.mkv"]

    mode = {"state": "rate_limited"}

    async def _download(req_url: str) -> bytes:
        if mode["state"] == "rate_limited":
            raise _http_status_error(429, req_url)
        if mode["state"] == "expired_with_detail_timeout":
            raise _http_status_error(404, req_url)
        return blob

    async def _detail(_target: str):
        raise httpx.ReadTimeout("detail page timed out")

    site_stub = SimpleNamespace(download_torrent=_download, get_torrent_detail=_detail)

    async def _get_site(_site_id: str):
        return site_stub

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access",
        lambda: SimpleNamespace(get=_get_site),
    )

    try:
        async with db.session() as session:
            await _create_active_qbit(session)
            await smart_sub(session, wait_seconds=0)
            row = await _insert_ep_torrent(
                session,
                "648700",
                "Test Show S01E01 1080p WEB-DL-A",
                download_url=url,
                episode=1,
            )
            t0 = utcnow()
            await evaluate_and_dispatch(session, [row], source="主动搜索")
            intent = (await session.execute(select(SubscriptionDownloadAttempt))).scalar_one()
            assert intent.status == DownloadAttemptStatus.SUBMITTING
            assert intent.submission["last_error_kind"] == "transient"
            assert "link_failures" not in intent.submission

            # 连续多次 429 与详情页超时（超过 link_failures 上限）都不得提前终结意图
            cursor = t0
            for step in range(SMART_LINK_FAILURE_MAX_ATTEMPTS + 1):
                if step == SMART_LINK_FAILURE_MAX_ATTEMPTS:
                    mode["state"] = "expired_with_detail_timeout"
                cursor += timedelta(hours=2)
                await recover_submissions(session, now=cursor)
                await session.refresh(intent)
                assert intent.status == DownloadAttemptStatus.SUBMITTING
                assert intent.submission["last_error_kind"] == "transient"
                assert "link_failures" not in intent.submission

            # 站点恢复后正常投递成功
            mode["state"] = "ok"
            cursor += timedelta(hours=2)
            await recover_submissions(session, now=cursor)
            await session.refresh(intent)
            assert intent.status == DownloadAttemptStatus.ACTIVE
            assert intent.info_hash == info_hash
            assert info_hash in FakeQbit.tasks
    finally:
        reset_secret_box()


async def test_submit_torrent_raises_client_error_subclass_on_persistent_404(
    db, monkeypatch, tmp_path
):
    """持续 404 时 submit_torrent 抛出 TorrentFetchClientError（UpstreamServiceException 子类）。"""
    _setup_downloader_env(monkeypatch, tmp_path)
    bad_url = "https://hdsky.me/download.php?id=404000&t=1&sign=secret_sig"

    async def _download(url: str) -> bytes:
        raise _http_status_error(404, url)

    async def _get_site(_site_id: str):
        return SimpleNamespace(download_torrent=_download)

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access",
        lambda: SimpleNamespace(get=_get_site),
    )

    try:
        async with db.session() as session:
            await _create_active_qbit(session)
            with pytest.raises(TorrentFetchClientError) as exc_info:
                await submit_torrent(
                    session,
                    site_id="hdsky",
                    download_url=bad_url,
                    torrent_id="404000",
                    tags=["movieclaw-manual"],
                )
            assert exc_info.value.status_code == 502
            assert exc_info.value.upstream_status_code == 404
            assert "secret_sig" not in str(exc_info.value)
    finally:
        reset_secret_box()


async def test_e2e_recover_does_not_cancel_upgrade_intent_with_imported_target(
    db, monkeypatch, tmp_path
):
    """洗版意图的目标工单天然处于 imported 状态，恢复前不得误判为已入库僵尸意图而取消。"""
    _setup_downloader_env(monkeypatch, tmp_path)
    expired_url = "https://hdsky.me/download.php?id=648888&t=1000&sign=old"
    passkey_url = "https://hdsky.me/download.php?id=648888&passkey=live&sign=ok"
    blob = _single_ep_torrent("Test Show S01E01 2160p", "Test.Show.S01E01.2160p.mkv")
    info_hash = compute_info_hash(blob)
    FakeQbit.files[info_hash] = ["Test Show S01E01 2160p/Test.Show.S01E01.2160p.mkv"]

    async def _download(url: str) -> bytes:
        if url == expired_url:
            raise _http_status_error(404, url)
        return blob

    async def _detail(_target: str) -> TorrentDetail:
        return TorrentDetail(
            torrent_id="648888",
            title="Test Show S01E01 2160p WEB-DL",
            download_url=passkey_url,
        )

    site_stub = SimpleNamespace(download_torrent=_download, get_torrent_detail=_detail)

    async def _get_site(_site_id: str):
        return site_stub

    monkeypatch.setattr(
        "movieclaw_api.services.torrent_submit.get_site_access",
        lambda: SimpleNamespace(get=_get_site),
    )

    try:
        async with db.session() as session:
            await _create_active_qbit(session)
            sub = await smart_sub(session, wait_seconds=0)
            rows = await _wanted_map(session, sub.id)
            ep1 = rows[(1, 1)]
            ep1.status = WantedStatus.IMPORTED
            now = utcnow()
            intent = SubscriptionDownloadAttempt(
                subscription_id=sub.id,
                info_hash="pending:upgrade-1",
                site_id="hdsky",
                torrent_id="648888",
                torrent_title="Test Show S01E01 2160p WEB-DL",
                status=DownloadAttemptStatus.SUBMITTING,
                purpose="upgrade",
                units=[[1, 1]],
                last_progress_at=now - timedelta(minutes=5),
                updated_at=now - timedelta(minutes=5),
                submission={
                    "candidate": {
                        "site_id": "hdsky",
                        "torrent_id": "648888",
                        "title": "Test Show S01E01 2160p WEB-DL",
                        "subtitle": "",
                        "attrs": {"resolution": "2160p", "media_source": "WEB-DL"},
                        "download_url": expired_url,
                    },
                    "wanted_ids": [],
                    "upgrade_ids": [ep1.id],
                    "stage": "claimed",
                },
            )
            session.add(intent)
            await session.commit()

            await recover_submissions(session, now=now)

            await session.refresh(intent)
            assert intent.status == DownloadAttemptStatus.ACTIVE
            assert intent.info_hash == info_hash
            assert info_hash in FakeQbit.tasks
    finally:
        reset_secret_box()
