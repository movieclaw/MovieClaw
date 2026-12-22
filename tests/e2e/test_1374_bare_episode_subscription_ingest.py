"""#1374 端到端验证：订阅投递裸连续集号单文件（E41/E42）→ 自动入库 S02E01/S02E02，
以及显式 SxxEyy 与投递目标冲突时的拒绝与清单忽略/恢复。

生成真实 MP4，使用真实 ffprobe、SQLite 迁移库、Job 调度器与 FastAPI HTTP 路由；
下载器状态在边界打桩，不触碰外部站点或真实用户数据。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import select
from tests.api.test_library_ingest import (
    _get_library,
    _make_library,
    _make_rule,
    _wait_job_status,
)
from tests.api.test_library_ingest import db as db

from movieclaw_api.api.routes.import_watch import router
from movieclaw_api.i18n.middleware import LocaleMiddleware
from movieclaw_api.services import acquisition_ingest, jobs
from movieclaw_api.services.library import ingest
from movieclaw_db.engine import get_session
from movieclaw_db.models import (
    DownloadAttemptStatus,
    ImportWatch,
    IngestEntry,
    IngestStatus,
    Job,
    JobStatus,
    LibraryFile,
    MediaItem,
    MediaSeason,
    RuleSet,
    Subscription,
    SubscriptionDownloadAttempt,
    WantedItem,
    WantedStatus,
    utcnow,
)
from movieclaw_downloader import TorrentBrief, TorrentFile, TorrentStatus
from movieclaw_media.models import MediaKind

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
        reason="需要 ffmpeg / ffprobe 生成和探测真实视频",
    ),
]


def _make_mp4(dest: Path) -> bytes:
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=1",
            "-t",
            "1",
            "-c:v",
            "libx264",
            str(dest),
        ],
        check=True,
        timeout=30,
    )
    return dest.read_bytes()


@pytest.mark.asyncio
async def test_subscription_bare_episode_and_conflict_end_to_end(db, tmp_path, monkeypatch):
    root, watch = tmp_path / "tv", tmp_path / "watch"
    watch.mkdir()
    library_id = await _make_library(db, kind=MediaKind.TV, root=root)
    await _make_rule(db, library_id=library_id, source=watch)

    e41_name = "The.Legend.of.LUOXIAOHEI.2011.E41.WEB-DL.4K.H264.AAC.mp4"
    conflict_name = "The.Legend.of.LUOXIAOHEI.2011.S01E42.WEB-DL.4K.H264.AAC.mp4"
    e41_path = watch / e41_name
    conflict_path = watch / conflict_name
    e41_bytes = _make_mp4(e41_path)
    _make_mp4(conflict_path)

    async with db.session() as session:
        item = MediaItem(
            kind="tv",
            tmdb_id=88319,
            title="罗小黑战记",
            original_title="罗小黑战记",
            year=2011,
        )
        session.add(item)
        await session.commit()
        await session.refresh(item)
        for season_number in (0, 1, 2):
            session.add(MediaSeason(media_item_id=item.id, season_number=season_number))
        rule_set = RuleSet(name="默认", spec={})
        session.add(rule_set)
        await session.commit()
        await session.refresh(rule_set)
        sub = Subscription(
            media_item_id=item.id, kind="tv", rule_set_id=rule_set.id, library_id=library_id
        )
        session.add(sub)
        await session.commit()
        await session.refresh(sub)
        wanted_1 = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=2,
            episode_number=1,
            status=WantedStatus.GRABBED,
            info_hash="1374hash41",
        )
        wanted_2 = WantedItem(
            subscription_id=sub.id,
            media_item_id=item.id,
            season_number=2,
            episode_number=2,
            status=WantedStatus.GRABBED,
            info_hash="1374hash42",
        )
        session.add_all(
            [
                wanted_1,
                wanted_2,
                SubscriptionDownloadAttempt(
                    subscription_id=sub.id,
                    info_hash="1374hash41",
                    site_id="mteam",
                    torrent_id="137401",
                    download_name=e41_name,
                    save_path=str(watch),
                    units=[[2, 1]],
                    manual=True,
                    status=DownloadAttemptStatus.COMPLETED,
                    last_progress_at=utcnow(),
                ),
                SubscriptionDownloadAttempt(
                    subscription_id=sub.id,
                    info_hash="1374hash42",
                    site_id="mteam",
                    torrent_id="137402",
                    download_name=conflict_name,
                    save_path=str(watch),
                    units=[[2, 2]],
                    manual=True,
                    status=DownloadAttemptStatus.COMPLETED,
                    last_progress_at=utcnow(),
                ),
            ]
        )
        await session.commit()
        wanted_1_id, wanted_2_id = wanted_1.id, wanted_2.id
        rule = (await session.execute(select(ImportWatch))).scalar_one()

    brief_e41 = TorrentBrief(
        name=e41_name, content_name=e41_name, info_hash="1374hash41", completed=False
    )
    brief_conflict = TorrentBrief(
        name=conflict_name, content_name=conflict_name, info_hash="1374hash42", completed=False
    )
    e41_size = e41_path.stat().st_size
    conflict_size = conflict_path.stat().st_size

    def _status_for(info_hash: str) -> TorrentStatus:
        if info_hash == "1374hash41":
            done = brief_e41.completed
            return TorrentStatus(
                info_hash="1374hash41",
                name=e41_name,
                progress=1.0 if done else 0.5,
                completed=done,
                save_path=str(watch),
                files=[
                    TorrentFile(
                        path=e41_name,
                        size_bytes=e41_size,
                        completed_bytes=e41_size if done else 10,
                    )
                ],
            )
        done = brief_conflict.completed
        return TorrentStatus(
            info_hash="1374hash42",
            name=conflict_name,
            progress=1.0 if done else 0.5,
            completed=done,
            save_path=str(watch),
            files=[
                TorrentFile(
                    path=conflict_name,
                    size_bytes=conflict_size,
                    completed_bytes=conflict_size if done else 10,
                )
            ],
        )

    async def briefs():
        return [brief_e41, brief_conflict]

    async def statuses(matches):
        return [
            (SimpleNamespace(path_mappings=None), _status_for(m.info_hash))
            for m in matches
            if m.info_hash in {"1374hash41", "1374hash42"}
        ]

    async def unexpected_identify(*_args, **_kwargs):
        pytest.fail("应通过订阅 info_hash 认领身份，不走名称识别")

    async def no_assets(*_args, **_kwargs):
        pass

    monkeypatch.setattr(acquisition_ingest, "downloader_briefs", briefs)
    monkeypatch.setattr(acquisition_ingest, "_matched_torrent_statuses", statuses)
    monkeypatch.setattr(ingest, "_identify", unexpected_identify)
    monkeypatch.setattr("movieclaw_api.services.media_scrape.ensure_assets", no_assets)

    library = await _get_library(db, library_id)

    # 未完成阶段：不入队、不落台账
    await ingest._sweep_dir(rule, library)
    async with db.session() as session:
        assert not (await session.execute(select(Job))).scalars().all()
        assert not (await session.execute(select(IngestEntry))).scalars().all()

    # 完成阶段：E41 自动按投递目标入库为 S02E01；S01E42 与投递目标 S02E02 冲突被挂起
    brief_e41.completed = True
    brief_conflict.completed = True
    await ingest._sweep_dir(rule, library)

    async with db.session() as session:
        all_jobs = list(
            (await session.execute(select(Job).where(Job.job_type == "library.ingest"))).scalars()
        )
    by_subject = {job.subject: job for job in all_jobs}
    assert set(by_subject) == {e41_name, conflict_name}

    await jobs.init_job_dispatcher(max_parallel=1)
    try:
        done_e41 = await _wait_job_status(by_subject[e41_name].id, JobStatus.SUCCEEDED, timeout=30)
        blocked_conflict = await _wait_job_status(
            by_subject[conflict_name].id, JobStatus.BLOCKED, timeout=30
        )
    finally:
        await jobs.close_job_dispatcher()

    assert "E41" in (done_e41.result.get("message") or "")
    assert "S02E01" in (done_e41.result.get("message") or "")
    assert blocked_conflict.error["code"] == "INGEST_EPISODE_PARSE_REQUIRED"

    async def session_override():
        async with db.session() as session:
            yield session

    app = FastAPI()
    app.add_middleware(LocaleMiddleware)
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_session] = session_override

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        imported_zh = await client.get(
            f"/api/v1/import-watch/{rule.id}/entries?status=imported",
            headers={"Accept-Language": "zh-Hans"},
        )
        imported_en = await client.get(
            f"/api/v1/import-watch/{rule.id}/entries?status=imported",
            headers={"Accept-Language": "en"},
        )
        pending_zh = await client.get(
            f"/api/v1/import-watch/{rule.id}/entries?status=pending",
            headers={"Accept-Language": "zh-Hans"},
        )
        assert imported_zh.status_code == imported_en.status_code == pending_zh.status_code == 200

        [ok_entry] = imported_zh.json()["data"]["entries"]
        [ok_entry_en] = imported_en.json()["data"]["entries"]
        [conflict_entry] = pending_zh.json()["data"]["entries"]

        assert ok_entry["status"] == IngestStatus.IMPORTED
        assert ok_entry["imported_count"] == 1
        assert "文件名集号 E41，按投递目标入库为 S02E01" in ok_entry["message"]
        assert (
            "had filename episode E41 and was imported as delivery target S02E01"
            in ok_entry_en["message"]
        )

        assert conflict_entry["status"] == IngestStatus.PENDING
        assert conflict_entry["imported_count"] == 0
        assert "S01E42" in conflict_entry["message"] and "S02E02" in conflict_entry["message"]

        # 清单手动忽略与恢复动作不变
        ignored = await client.post(f"/api/v1/import-watch/entries/{conflict_entry['id']}/ignore")
        assert ignored.status_code == 200
        assert ignored.json()["data"]["status"] == IngestStatus.IGNORED
        restored = await client.post(f"/api/v1/import-watch/entries/{conflict_entry['id']}/restore")
        assert restored.status_code == 200
        assert restored.json()["data"]["status"] == IngestStatus.PENDING

    async with db.session() as session:
        [file_row] = (await session.execute(select(LibraryFile))).scalars().all()
        w1 = await session.get(WantedItem, wanted_1_id)
        w2 = await session.get(WantedItem, wanted_2_id)
    assert (file_row.season_number, file_row.episode_number) == (2, 1)
    assert "Season 02" in file_row.file_path
    assert Path(file_row.file_path).read_bytes() == e41_bytes
    assert w1 is not None and w1.status == WantedStatus.IMPORTED
    assert w2 is not None and w2.status == WantedStatus.GRABBED
    assert e41_path.read_bytes() == e41_bytes
