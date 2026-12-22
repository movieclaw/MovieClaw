"""预切片段（docs/design/reels.md §8）。

覆盖开关、刷片只出切好的、预告、取流、统计与删除、队列档位、规格。

接口层沿用 test_reels_api 的夹具（假容器索引、假抓帧）；「切」这一步用 ``clips.install`` 直接放一个
假文件进去。最后两个用例用真 ffmpeg：一个直接切一段、核对输出规格，一个走完整链路——打开开关、
预告请求落空排进档 0、后台真切、再请求拿到小文件。
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from sqlmodel import select
from tests.api.test_reels_api import client, feed, preview, seed  # noqa: F401 —— client 是夹具

from movieclaw_api.core.config import get_settings
from movieclaw_api.services.library import skip_segments
from movieclaw_api.services.reels import clips, segments
from movieclaw_api.services.reels import feed as reels_feed
from movieclaw_api.services.reels.segments import ReelSegment
from movieclaw_db.engine import get_database
from movieclaw_db.models import LibraryFile, PlaybackState
from movieclaw_playback.container_index import read_container_index

FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
#: 夹具把后台工作协程换成空操作，真切的用例要换回来
_REAL_START_WORKER = clips._start_worker
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="需要系统 ffmpeg / ffprobe")


@pytest.fixture
def clip_client(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("MOVIECLAW_REELS_CLIPS_DIR", str(tmp_path / "clips"))
    get_settings.cache_clear()
    monkeypatch.setattr(clips, "_registry", clips._Registry())
    clips._queues.clear()
    # 后台工作协程默认不跑：接口用例只看「排进了哪一档」；真切的用例自己放开
    monkeypatch.setattr(clips, "_start_worker", lambda _queue: None)
    monkeypatch.setattr(clips, "_JOB_POLL_S", 0.05)
    client.headers["Accept-Language"] = "zh-Hans"
    yield client
    # 预切作业在测试里不会自己跑完（工作协程是空操作）：先取消、等它停稳再关应用。
    # 直接关会在它写进度的半途打断，留下 SQLite 写锁，下一个用例起不来
    from movieclaw_api.services import jobs

    async def active() -> list:
        async with get_database().session() as session:
            rows = await jobs.list_jobs(session, active_only=True, job_type=clips.JOB_TYPE)
            for job in rows:
                await jobs.request_cancel(session, job.id, requested_by="test")
            return rows

    wait_for(lambda: not client.portal.call(active))
    clips._queues.clear()


def enable(tc, on: bool = True) -> dict:
    resp = tc.put("/api/v1/playback/policy", json={"reel_clips_enabled": on})
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def prefer_clips(tc, on: bool = True) -> dict:
    """切换当前登录主体自己的「片段预切」偏好开关。"""
    resp = tc.put("/api/v1/ui/preferences", json={"reels": {"use_clips": on}})
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["reels"]


def clip_policy(tc) -> dict:
    resp = tc.get("/api/v1/reels/clips/policy")
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _create_member_and_login(tc, username: str, password: str = "MemberPass123!") -> str:
    """用当前超管会话创建成员并登录，返回成员的会话 Cookie 字符串。"""
    created = tc.post(
        "/api/v1/members",
        json={"username": username, "password": password, "nickname": username},
    )
    assert created.status_code == 200, created.text
    admin_cookies = dict(tc.cookies)
    tc.cookies.clear()
    logged = tc.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert logged.status_code == 200, logged.text
    member_cookies = dict(tc.cookies)
    tc.cookies.clear()
    tc.cookies.update(admin_cookies)
    return member_cookies["movieclaw_session"]


def _use_cookie(tc, cookie: str) -> None:
    tc.cookies.clear()
    tc.cookies.set("movieclaw_session", cookie)


def queue_of(tc) -> clips.ClipQueue:
    async def get() -> clips.ClipQueue:
        return clips.get_queue()

    return tc.portal.call(get)


def settle(tc) -> None:
    """等整库排队这类后台小任务跑完。"""

    async def wait() -> None:
        for _ in range(50):
            if not clips._tasks:
                return
            await asyncio.sleep(0.02)

    tc.portal.call(wait)


def wait_for(check, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"等不到预期状态（最后一次：{value!r}）")


def clip_jobs(tc, **params) -> list[dict]:
    resp = tc.get("/api/v1/jobs", params={"job_type": clips.JOB_TYPE, **params})
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["items"]


def planned(tc) -> clips.ClipQueue:
    """等预切作业被领取、排好队。"""
    return wait_for(lambda: (q := queue_of(tc)).planned and q)


async def _chosen(item_id: int) -> tuple[LibraryFile, str]:
    async with get_database().session() as session:
        files = list(
            (
                await session.execute(
                    select(LibraryFile).where(LibraryFile.media_item_id == item_id)
                )
            ).scalars()
        )
    kind = "episode" if files[0].season_number else "movie"
    return reels_feed.choose_file(files, kind), kind


def make_clip(tc, item_id: int, payload: bytes = b"MP4CLIP!" * 16) -> clips.ClipInfo:
    """假装切好了：算出挑点、放一个假 MP4 进去登记。"""

    async def run() -> clips.ClipInfo:
        file, kind = await _chosen(item_id)
        segment = await segments.get_segment(reels_feed._file_ref(file, kind))
        part = clips.clips_root() / str(file.id) / ".tmp.part"
        part.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(payload)
        return await clips.install(file, segment, part)

    return tc.portal.call(run)


# --- 开关 ------------------------------------------------------------------------


def test_switch_is_off_by_default_and_clip_capable_apps_get_originals(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    policy = clip_client.get("/api/v1/playback/policy").json()["data"]
    assert policy["reel_clips_enabled"] is False
    assert policy["reel_clips_progress"] is None
    data = feed(clip_client, modes="seek,clip")
    assert {i["title"]["media_item_id"] for i in data["items"]} == set(ids["movies"])
    assert all(i["play"]["mode"] == "seek" for i in data["items"])
    assert data["clips"] is None
    # 关着时预告照旧（不排队）
    assert preview(clip_client, ids["movies"][0], modes="seek,clip")["play"]["mode"] == "seek"
    assert queue_of(clip_client).pending == 0


def test_enabling_plans_the_whole_library_and_reports_progress(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=3, episodes=2, extras=False)
    data = enable(clip_client)
    assert data["reel_clips_enabled"] is True
    queue = planned(clip_client)
    assert set(queue.queued) == {*ids["movies"], ids["show"]}
    progress = clip_client.get("/api/v1/playback/policy").json()["data"]["reel_clips_progress"]
    assert progress == {"ready": 0, "total": 4, "state": "running"}
    # 关掉：队列清空
    enable(clip_client, False)
    assert queue_of(clip_client).pending == 0


def test_recently_watched_titles_are_cut_first(clip_client, tmp_path, monkeypatch):
    monkeypatch.setattr(clips, "HOME_RECENT_ADDED", 0)
    ids = seed(clip_client, tmp_path, movies=4, episodes=0, extras=False)
    watched = ids["movies"][2]

    async def watch() -> None:
        async with get_database().session() as session:
            session.add(PlaybackState(member_id=0, media_item_id=watched, position_ms=60_000))
            await session.commit()

    clip_client.portal.call(watch)
    enable(clip_client)
    queue = planned(clip_client)
    assert list(queue.tiers[clips.TIER_HOME]) == [watched]
    assert set(queue.tiers[clips.TIER_LIBRARY]) == set(ids["movies"]) - {watched}


# --- 任务中心作业（断开续跑） -------------------------------------------------------


def _job(tc, **params) -> dict:
    return wait_for(lambda: next(iter(clip_jobs(tc, **params)), None))


def _call(tc, fn):
    async def run():
        return fn()

    return tc.portal.call(run)


def test_enabling_creates_a_job_that_reports_progress_and_finishes(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=3, episodes=0, extras=False)
    enable(clip_client)
    job = _job(clip_client, active_only=True)
    assert job["subject"] == "片段预切" and job["origin"] == "user"
    planned(clip_client)
    wait_for(lambda: _job(clip_client)["progress"]["total"] == 3)
    make_clip(clip_client, ids["movies"][1])
    job = wait_for(lambda: (j := _job(clip_client))["progress"]["current"] == 1 and j)
    assert job["progress"]["message"] == "已切 1 / 3 部"
    assert job["progress"]["details"]["remaining"] == 3
    # 工作协程切完了剩下的：作业收尾，报这一轮新切了几部
    for item in (ids["movies"][0], ids["movies"][2]):
        make_clip(clip_client, item)
    _call(clip_client, lambda: clips.get_queue().clear())
    job = wait_for(lambda: (j := _job(clip_client))["status"] == "succeeded" and j)
    assert job["result"]["message"] == "新切 3 部，共 3 / 3 部有片段"


def test_cancelling_in_the_task_center_stops_this_round_but_keeps_the_switch(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=3, episodes=0, extras=False)
    enable(clip_client)
    queue = planned(clip_client)
    # 工作协程正在切其中一部
    _call(clip_client, lambda: setattr(queue, "current", queue.pop(clips.TIER_OTHER)))
    cutting = queue.current[0]
    rest = [i for i in ids["movies"] if i != cutting]
    job = _job(clip_client, active_only=True)
    assert clip_client.post(f"/api/v1/jobs/{job['id']}/cancel").status_code == 200
    wait_for(lambda: _job(clip_client)["status"] == "cancelled")
    # 排着的清掉；正在切的那部叫停且不放回队列
    assert queue.pending == 1 and not queue.queued
    assert queue.preempt and queue.drop_current
    policy = clip_client.get("/api/v1/playback/policy").json()["data"]
    assert policy["reel_clips_enabled"] is True
    # 开关还开着：眼前要看的照样排档 0；但刷片不会自动再开一轮整库
    prefer_clips(clip_client, True)
    queue.current = None
    _call(clip_client, queue.planned_pools.clear)
    assert preview(clip_client, rest[0], modes="seek,clip") is None
    assert list(queue.tiers[clips.TIER_NOW]) == [rest[0]]
    feed(clip_client, modes="seek,clip")
    settle(clip_client)
    assert clip_jobs(clip_client, active_only=True) == []
    # 任务中心「重新执行」：再排一轮
    assert clip_client.post(f"/api/v1/jobs/{job['id']}/retry").status_code == 200
    wait_for(lambda: set(queue.queued) == set(ids["movies"]))
    assert "film" not in queue.user_cancelled


def test_switching_off_cancels_the_job(clip_client, tmp_path):
    seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    enable(clip_client)
    planned(clip_client)
    enable(clip_client, False)
    job = wait_for(lambda: (j := _job(clip_client))["status"] == "cancelled" and j)
    assert job["cancel_requested_by"].startswith("system:")  # 前端不给「重新执行」
    assert queue_of(clip_client).pending == 0


def test_job_resumes_after_a_restart_and_skips_cut_titles(clip_client, tmp_path, monkeypatch):
    """服务重启 / 应用内更新：作业退回队列，起来后自动续跑，跳过切好的，不耗重试次数。"""
    from movieclaw_api.services import jobs

    ids = seed(clip_client, tmp_path, movies=3, episodes=0, extras=False)
    enable(clip_client)
    planned(clip_client)
    make_clip(clip_client, ids["movies"][0])
    clip_client.portal.call(jobs.close_job_dispatcher)
    job = _job(clip_client)
    assert job["status"] == "queued"
    assert job["progress"]["message"] == "服务正在重启，启动后会自动继续"
    # 进程重启：内存里的队列、登记表都没了
    clips._queues.clear()
    monkeypatch.setattr(clips, "_registry", clips._Registry())
    clip_client.portal.call(jobs.init_job_dispatcher)
    queue = planned(clip_client)
    assert set(queue.queued) == set(ids["movies"][1:])
    job = wait_for(lambda: (j := _job(clip_client))["progress"]["current"] == 1 and j)
    assert job["status"] == "running" and job["attempt"] == 1
    # 收尾时「新切」按整份作业算（重启前切的那部也算）
    for item in ids["movies"][1:]:
        make_clip(clip_client, item)
    _call(clip_client, lambda: clips.get_queue().clear())
    job = wait_for(lambda: (j := _job(clip_client))["status"] == "succeeded" and j)
    assert job["result"]["message"] == "新切 3 部，共 3 / 3 部有片段"


def test_no_new_job_when_nothing_is_left_to_cut(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    for item in ids["movies"]:
        make_clip(clip_client, item)
    enable(clip_client)
    job = wait_for(lambda: (j := _job(clip_client))["status"] == "succeeded" and j)
    assert job["result"]["message"] == "新切 0 部，共 2 / 2 部有片段"
    # 之后刷片核对整库：没有要补的就不留一条空作业
    prefer_clips(clip_client, True)
    _call(clip_client, queue_of(clip_client).planned_pools.clear)
    feed(clip_client, modes="seek,clip")
    settle(clip_client)
    assert len(clip_jobs(clip_client)) == 1


# --- 刷片 ------------------------------------------------------------------------


def test_clip_mode_feed_only_has_cut_titles(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=3, episodes=0, extras=False)
    enable(clip_client)
    prefer_clips(clip_client, True)
    info = make_clip(clip_client, ids["movies"][1])
    data = feed(clip_client, modes="seek,clip")
    assert [i["title"]["media_item_id"] for i in data["items"]] == [ids["movies"][1]]
    assert data["has_more"] is False
    assert data["clips"]["ready"] == 1 and data["clips"]["total"] == 3
    play = data["items"][0]["play"]
    assert play["mode"] == "clip"
    assert play["clip_url"].startswith(
        f"/api/v1/reels/clips/{info.file_id}/{info.start_ms}.mp4?token="
    )
    assert play["clip_size_bytes"] == info.size_bytes
    assert play["prefetch"] == []
    # 「接着看」还要原片地址；segment 仍是原片时间轴
    assert play["stream_url"].startswith(f"/api/v1/playback/files/{info.file_id}/stream?token=")
    assert data["items"][0]["segment"]["start_ms"] == info.start_ms
    # 小文件按 Range 出；系统播放器带不了登录凭据，只凭地址里的签名令牌就能取
    clip_client.cookies.clear()
    resp = clip_client.get(play["clip_url"], headers={"Range": "bytes=0-7"})
    assert resp.status_code == 206
    assert resp.content == b"MP4CLIP!"
    assert resp.headers["content-type"] == "video/mp4"


def test_old_apps_keep_getting_originals_while_clips_are_on(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=3, episodes=0, extras=False)
    enable(clip_client)
    prefer_clips(clip_client, True)
    make_clip(clip_client, ids["movies"][0])
    data = feed(clip_client, modes="seek")
    assert {i["title"]["media_item_id"] for i in data["items"]} == set(ids["movies"])
    assert all(i["play"]["mode"] == "seek" and i["play"]["clip_url"] is None for i in data["items"])
    assert data["clips"] is None


def test_clip_pages_follow_the_draw_order_without_repeats(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=7, episodes=0, extras=False)
    enable(clip_client)
    prefer_clips(clip_client, True)
    cut = ids["movies"][:5]
    for item_id in cut:
        make_clip(clip_client, item_id)
    first = feed(clip_client, modes="seek,clip", limit=2)
    seen = [i["title"]["media_item_id"] for i in first["items"]]
    page, offset = first, first["next_offset"]
    while page["has_more"]:
        page = feed(clip_client, modes="seek,clip", limit=2, seed=first["seed"], offset=offset)
        seen += [i["title"]["media_item_id"] for i in page["items"]]
        offset = page["next_offset"]
    assert sorted(seen) == sorted(cut)
    # 同一个种子的 seek 顺序里，切好的这几部按同样的先后出现
    order = [
        i["title"]["media_item_id"]
        for i in feed(clip_client, modes="seek", limit=20, seed=first["seed"])["items"]
    ]
    assert seen == [i for i in order if i in cut]


def test_nothing_cut_yet_gives_an_empty_page_with_progress(clip_client, tmp_path):
    seed(clip_client, tmp_path, movies=2, episodes=1, extras=False)
    enable(clip_client)
    prefer_clips(clip_client, True)
    data = feed(clip_client, modes="seek,clip")
    assert data["items"] == []
    assert data["has_more"] is False
    assert data["clips"] == {"ready": 0, "total": 3, "state": "running"}


def test_replaced_source_file_is_not_served_and_gets_recut(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    enable(clip_client)
    prefer_clips(clip_client, True)
    planned(clip_client)
    info = make_clip(clip_client, ids["movies"][0])

    async def replace_file() -> None:
        async with get_database().session() as session:
            file = await session.get(LibraryFile, info.file_id)
            file.size_bytes = (file.size_bytes or 0) + 1  # 洗版换了文件
            await session.commit()

    clip_client.portal.call(replace_file)
    data = feed(clip_client, modes="seek,clip")
    assert data["items"] == []
    assert queue_of(clip_client).queued.get(ids["movies"][0]) == clips.TIER_HOME


# --- 预告 ------------------------------------------------------------------------


def test_preview_serves_the_clip_or_queues_it_first(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    enable(clip_client)
    prefer_clips(clip_client, True)
    planned(clip_client)
    ready, missing = ids["movies"]
    info = make_clip(clip_client, ready)
    # 切好的：放小文件；预告不开字幕；续播回忆不再做，source=resume 也放精彩片段
    item = preview(clip_client, ready, modes="seek,clip", source="resume")
    assert item["play"]["mode"] == "clip"
    assert item["play"]["clip_url"].startswith(f"/api/v1/reels/clips/{info.file_id}/")
    assert item["play"]["subtitle"] is None
    assert item["segment"]["method"] == "bitrate"
    # 没切好的：null（App 保持剧照），排进档 0 的最前面
    assert preview(clip_client, missing, modes="seek,clip") is None
    queue = queue_of(clip_client)
    assert queue.tiers[clips.TIER_NOW][0] == missing
    # 老 App 照旧放原片
    assert preview(clip_client, missing, modes="seek")["play"]["mode"] == "seek"


def test_clip_route_checks_the_token_and_the_clip(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    enable(clip_client)
    prefer_clips(clip_client, True)
    info = make_clip(clip_client, ids["movies"][0])
    url = feed(clip_client, modes="seek,clip")["items"][0]["play"]["clip_url"]
    token = url.split("token=")[1]
    assert clip_client.get(f"{info.url_path}?token=bogus").status_code == 404
    wrong_start = f"/api/v1/reels/clips/{info.file_id}/1.mp4?token={token}"
    assert clip_client.get(wrong_start).status_code == 404
    # 令牌按文件签发：拿这个文件的令牌取别的文件不行
    other = f"/api/v1/reels/clips/{info.file_id + 1}/{info.start_ms}.mp4?token={token}"
    assert clip_client.get(other).status_code == 404


def test_stats_disable_keeps_files_and_delete_clears_them(clip_client, tmp_path):
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    enable(clip_client)
    info = make_clip(clip_client, ids["movies"][0], payload=b"x" * 1000)
    stats = clip_client.get("/api/v1/reels/clips/stats").json()["data"]
    assert stats == {"count": 1, "bytes": 1000}
    enable(clip_client, False)
    assert info.path.is_file()  # 关掉不删，设置页另问
    make_clip(clip_client, ids["movies"][1], payload=b"y" * 10)
    # 重新打开：留着的立即可用；全切好了就是完成，不因整库排队还在跑报「还在切」
    assert enable(clip_client)["reel_clips_progress"] == {"ready": 2, "total": 2, "state": "done"}
    resp = clip_client.delete("/api/v1/reels/clips")
    assert resp.json()["data"] == {"count": 2, "bytes": 1010}
    assert not info.path.exists()
    assert clip_client.get("/api/v1/reels/clips/stats").json()["data"] == {"count": 0, "bytes": 0}


def test_registry_is_rebuilt_from_disk_after_a_restart(clip_client, tmp_path, monkeypatch):
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    enable(clip_client)
    info = make_clip(clip_client, ids["movies"][0])
    monkeypatch.setattr(clips, "_registry", clips._Registry())  # 进程重启
    assert clips.ready_item_ids() == {ids["movies"][0]}
    assert clips.clip_for_file(info.file_id, info.start_ms) == info
    # 存储页清空了缓存目录：登记表跟着认，刷片不再出它
    info.path.unlink()
    assert clips.ready_item_ids() == set()


# --- 队列与规格（纯逻辑） -----------------------------------------------------------


def test_now_tier_is_last_in_first_out_capped_and_preempts_lower_tiers():
    queue = clips.ClipQueue()
    for item in (1, 2, 3):
        queue.put(item, clips.TIER_LIBRARY)
    queue.put(2, clips.TIER_HOME)  # 升档
    assert list(queue.tiers[clips.TIER_HOME]) == [2]
    queue.put(2, clips.TIER_LIBRARY)  # 不降档
    assert queue.queued[2] == clips.TIER_HOME
    queue.current = (9, clips.TIER_LIBRARY)
    for item in (10, 11, 12, 13):
        queue.put(item, clips.TIER_NOW)
    assert list(queue.tiers[clips.TIER_NOW]) == [13, 12, 11]
    assert list(queue.tiers[clips.TIER_HOME]) == [10, 2]  # 挤出去的排到档 1 最前
    assert queue.preempt is True
    queue.put(11, clips.TIER_NOW)  # 又停到这张卡上：提到最前
    assert list(queue.tiers[clips.TIER_NOW]) == [11, 13, 12]
    assert queue.pop(clips.TIER_NOW) == (11, clips.TIER_NOW)
    queue.tiers[clips.TIER_NOW].clear()
    for item in (13, 12):
        del queue.queued[item]
    assert queue.pop(clips.TIER_NOW) is None  # 有人在看时只切档 0
    assert queue.pop(clips.TIER_OTHER) == (10, clips.TIER_HOME)
    queue.requeue_front(10, clips.TIER_HOME)
    assert queue.tiers[clips.TIER_HOME][0] == 10


def test_playback_load_decides_how_far_down_the_queue_to_go():
    assert clips.allowed_tier(skip_segments.TRANSCODING) == -1
    assert clips.allowed_tier(skip_segments.PLAYING) == clips.TIER_NOW
    assert clips.allowed_tier(skip_segments.IDLE) == clips.TIER_OTHER


@pytest.mark.parametrize(
    ("source", "expected"),
    [(60, 30), (59.94, 29.97), (50, 25), (30, None), (29.97, None), (24, None), (None, None)],
)
def test_high_frame_rates_are_halved(source, expected):
    assert clips.output_fps(source) == expected


def test_command_follows_the_spec(tmp_path):
    cmd = clips.build_command(
        input_args=["-ss", "12.000", "-i", "/media/a.mkv"],
        duration_s=45,
        chain=["bwdif", "null", clips.scale_filter(), "format=yuv420p"],
        fps=30.0,
        source_fps=60.0,
        audio_map="0:a:1?",
        dest=tmp_path / "out.mp4",
    )
    joined = " ".join(cmd)
    assert "-ss 12.000 -i /media/a.mkv -t 45.000" in joined
    assert "bwdif,scale='min(1920,iw)':-2:flags=lanczos,format=yuv420p,fps=30" in joined
    assert "-c:v libx264 -preset faster -crf 23 -maxrate 5000k -bufsize 10000k" in joined
    assert "-g 60 -keyint_min 60" in joined
    assert "-map 0:a:1? " in joined and "-c:a aac -b:a 128k -ac 2 -ar 48000" in joined
    # 响度统一到 -23 LUFS，首尾淡入淡出（结尾 0.5 秒）
    assert "-af loudnorm=I=-23:TP=-2:LRA=9,afade=t=in:d=0.15,afade=t=out:st=44.500:d=0.5" in joined
    assert "-movflags +faststart" in joined and cmd[-1].endswith("out.mp4")
    silent = clips.build_command(
        input_args=["-i", "x"],
        duration_s=30,
        chain=["null"],
        fps=None,
        source_fps=24.0,
        audio_map=None,
        dest=tmp_path / "o.mp4",
    )
    assert "-c:a" not in silent and "-g 48" in " ".join(silent)


# --- 真 ffmpeg ---------------------------------------------------------------------


def _make_source(path: Path, *, size: str = "2560x1440", rate: int = 50, seconds: int = 90) -> None:
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-ac", "6", "-t", str(seconds),
            "-c:v", "libx264", "-preset", "ultrafast", "-g", str(rate * 2),
            "-c:a", "aac", str(path),
        ],
        check=True,
    )  # fmt: skip


def _probe(path: Path) -> dict:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
    )
    return json.loads(out)


@needs_ffmpeg
@pytest.mark.parametrize("hdr", [None, "HDR10"])
async def test_real_clip_matches_the_spec(tmp_path, monkeypatch, hdr):
    """真切一段：2560x1440 50 帧 5.1 声道 → 1920x1080 25 帧 H.264 + 立体声 AAC，索引在文件头。
    标了 HDR 的走映射链（没有 tonemapx 的 ffmpeg 退回不映射），一样产出。"""
    monkeypatch.setenv("MOVIECLAW_REELS_CLIPS_DIR", str(tmp_path / "clips"))
    get_settings.cache_clear()
    monkeypatch.setattr(clips, "_registry", clips._Registry())
    source = tmp_path / "source.mkv"
    _make_source(source)
    file = LibraryFile(
        id=7,
        media_item_id=70,
        library_id=1,
        file_path=str(source),
        size_bytes=source.stat().st_size,
        file_mtime_ns=source.stat().st_mtime_ns,
        container="mkv",
        frame_rate=50.0,
        hdr=hdr,
        audio_streams=[{"codec": "aac", "language": "eng", "default": True}],
    )
    segment = ReelSegment(7, 20_000, 50_000, "bitrate", 1.0, (), None)
    monkeypatch.setattr(clips, "video_color_for", lambda *_a, **_k: clips.VideoColor(hdr=hdr))
    info = await clips.generate(file, segment)
    assert info.path.is_file()
    probe = _probe(info.path)
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    audio = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    assert (video["codec_name"], video["width"], video["height"]) == ("h264", 1920, 1080)
    assert video["profile"] == "High" and video["pix_fmt"] == "yuv420p"
    assert video["r_frame_rate"] == "25/1"
    assert (audio["codec_name"], audio["channels"], audio["sample_rate"]) == ("aac", 2, "48000")
    # 响度统一：整段积分响度落在 -23 LUFS 附近（源是正弦波测试音）
    loud = subprocess.run(
        ["ffmpeg", "-nostdin", "-i", str(info.path), "-af", "ebur128", "-f", "null", "-"],
        capture_output=True,
        text=True,
    ).stderr
    integrated = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", loud)[-1])
    assert -24.2 <= integrated <= -21.8, integrated  # 第二遍补偿后落在目标 ±1 LU 内
    assert abs(float(probe["format"]["duration"]) - 30.0) < 0.5
    data = info.path.read_bytes()
    assert data.index(b"moov") < data.index(b"mdat")  # faststart
    # 记录落盘、登记表认它；同一文件换了起点再切，旧的删掉
    assert clips.ready_clip(file, segment) == info
    moved = ReelSegment(7, 30_000, 40_000, "bitrate", 1.0, (), None)
    again = await clips.generate(file, moved)
    assert not info.path.exists() and again.path.is_file()
    assert sorted(p.name for p in again.path.parent.iterdir()) == [
        f"30000-v{clips.CLIP_VERSION}.mp4",
        f"30000-v{clips.CLIP_VERSION}.mp4.json",
    ]


@needs_ffmpeg
def test_end_to_end_preview_queues_cuts_then_serves_the_clip(clip_client, tmp_path, monkeypatch):
    """完整链路：开开关 → 预告落空、排进档 0 → 后台真读索引、挑点、切 →
    再要就是小文件，按 Range 取得到。"""
    ids = seed(clip_client, tmp_path, movies=1, episodes=0, extras=False)
    item_id = ids["movies"][0]

    async def real_source() -> None:
        async with get_database().session() as session:
            query = select(LibraryFile).where(LibraryFile.media_item_id == item_id)
            file = (await session.execute(query)).scalar_one()
            source = Path(file.file_path)
            _make_source(source, size="1280x720", rate=25, seconds=120)
            file.size_bytes = source.stat().st_size
            file.file_mtime_ns = source.stat().st_mtime_ns
            file.duration_seconds = 120
            file.frame_rate = 25.0
            file.subtitle_streams = []
            file.audio_streams = [{"codec": "aac", "language": "eng", "default": True}]
            await session.commit()

    clip_client.portal.call(real_source)
    monkeypatch.setattr(segments, "read_container_index", read_container_index)
    monkeypatch.setattr(clips, "_start_worker", _REAL_START_WORKER)
    enable(clip_client)
    prefer_clips(clip_client, True)
    assert preview(clip_client, item_id, modes="seek,clip") is None
    deadline = time.monotonic() + 120
    item = None
    while time.monotonic() < deadline:
        item = preview(clip_client, item_id, modes="seek,clip")
        if item is not None:
            break
        time.sleep(0.5)
    assert item is not None, "后台没切出来"
    assert item["play"]["mode"] == "clip"
    seconds = (item["segment"]["end_ms"] - item["segment"]["start_ms"]) / 1000
    assert 30 <= seconds <= 60
    resp = clip_client.get(item["play"]["clip_url"], headers={"Range": "bytes=0-1023"})
    assert resp.status_code == 206 and len(resp.content) == 1024
    # 刷片也有它了
    data = feed(clip_client, modes="seek,clip")
    assert [i["title"]["media_item_id"] for i in data["items"]] == [item_id]
    assert data["clips"]["ready"] == 1


# --- 「开启片段预切」建议（docs/design/tips.md 服务端代记的事件）-------------------


@pytest.fixture
def tip_client(clip_client, monkeypatch):
    from movieclaw_api import events
    from movieclaw_api.services.reels import clip_tip

    clip_tip.reset_state()
    pushed: list[int] = []

    async def published(event, build):  # type: ignore[no-untyped-def]
        if event.name == "system.tip.suggested" and build().tip == "reel-clips":
            pushed.append(1)

    monkeypatch.setattr(events, "publish_now", published)
    clip_client.pushed = pushed
    yield clip_client
    clip_tip.reset_state()


def settle_tip(tc) -> None:
    from movieclaw_api.services.push import dispatcher

    async def wait() -> None:
        for _ in range(100):
            if not dispatcher._tasks:
                return
            await asyncio.sleep(0.02)

    tc.portal.call(wait)


def tip_state(tc) -> tuple[dict, dict]:
    data = tc.get("/api/v1/tips/state").json()["data"]
    events = {e["event_id"]: e for e in data["events"]}
    records = {t["tip_id"]: t for t in data["tips"]}
    return events.get("reels.played-without-clips", {}), records.get("playback.reel-clips", {})


def test_reels_without_clips_suggest_the_switch_once(tip_client, tmp_path):
    from movieclaw_api.services.reels import clip_tip

    ids = seed(tip_client, tmp_path, movies=2, episodes=0, extras=False)
    assert tip_state(tip_client) == ({}, {})
    feed(tip_client)  # 手机刷片放了原片
    settle_tip(tip_client)
    event, _ = tip_state(tip_client)
    assert event["count"] == 1
    assert tip_client.pushed == [1]

    # 同一进程里之后的刷片、预告不再写库
    feed(tip_client)
    preview(tip_client, ids["movies"][0])
    settle_tip(tip_client)
    assert tip_state(tip_client)[0]["count"] == 1

    # 重启后再记一次，但只推第一次
    clip_tip.reset_state()
    preview(tip_client, ids["movies"][0])  # 电视大图预告
    settle_tip(tip_client)
    assert tip_state(tip_client)[0]["count"] == 2
    assert tip_client.pushed == [1]


def test_enabling_the_switch_retires_the_suggestion(tip_client, tmp_path):
    from movieclaw_api.services.reels import clip_tip

    ids = seed(tip_client, tmp_path, movies=1, episodes=0, extras=False)
    preview(tip_client, ids["movies"][0])
    settle_tip(tip_client)
    enable(tip_client)
    settle(tip_client)
    _, record = tip_state(tip_client)
    assert record["invalidated_reason"] == "action_performed"

    # 关掉之后再有人放原片：已作废，不再记、不再推
    enable(tip_client, False)
    clip_tip.reset_state()
    preview(tip_client, ids["movies"][0])
    settle_tip(tip_client)
    assert tip_state(tip_client)[0]["count"] == 1
    assert tip_client.pushed == [1]


def test_old_apps_with_the_switch_on_retire_the_suggestion(tip_client, tmp_path):
    """本功能上线前就开着开关：老 App 放原片时直接作废，不提示也不推。"""
    from movieclaw_api.settings.playback import PlaybackPolicySetting
    from movieclaw_api.settings.store import get_setting_store

    ids = seed(tip_client, tmp_path, movies=1, episodes=0, extras=False)

    async def turn_on() -> None:
        store = get_setting_store()
        stored = await store.get(PlaybackPolicySetting)
        await store.set(stored.model_copy(update={"reel_clips_enabled": True}))

    tip_client.portal.call(turn_on)
    assert preview(tip_client, ids["movies"][0], modes="seek")["play"]["mode"] == "seek"
    settle_tip(tip_client)
    event, record = tip_state(tip_client)
    assert event == {} and record["invalidated_reason"] == "action_performed"
    assert tip_client.pushed == []


# --- 两级开关（管理员能力开关 × 成员级偏好）-------------------------------------------


def test_two_level_admin_off_member_on_falls_back_to_originals(clip_client, tmp_path):
    """管理员关 + 成员开：feed 与 preview 均放原片，不泄露 clips 进度，不排档 0。"""
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    make_clip(clip_client, ids["movies"][0])
    member_cookie = _create_member_and_login(clip_client, "alice")

    _use_cookie(clip_client, member_cookie)
    prefer_clips(clip_client, True)
    assert clip_policy(clip_client) == {"allowed": False, "preferred": True, "effective": False}

    data = feed(clip_client, modes="seek,clip")
    assert {i["title"]["media_item_id"] for i in data["items"]} == set(ids["movies"])
    assert all(i["play"]["mode"] == "seek" and i["play"]["clip_url"] is None for i in data["items"])
    assert data["clips"] is None
    # 只声明 clip 时不满足生效条件，返回空页且 clips 为 None
    clip_only = feed(clip_client, modes="clip")
    assert clip_only["items"] == [] and clip_only["clips"] is None

    # preview 同样走原片，不入档 0
    item_ready = preview(clip_client, ids["movies"][0], modes="seek,clip")
    item_missing = preview(clip_client, ids["movies"][1], modes="seek,clip")
    assert item_ready["play"]["mode"] == "seek" and item_ready["play"]["clip_url"] is None
    assert item_missing["play"]["mode"] == "seek"
    assert queue_of(clip_client).pending == 0


def test_two_level_admin_on_member_default_off_falls_back_to_originals(clip_client, tmp_path):
    """管理员开 + 成员默认关：feed 与 preview 均放原片且不给 clips 进度，preview 不入档 0。"""
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    make_clip(clip_client, ids["movies"][0])
    member_cookie = _create_member_and_login(clip_client, "bob")
    enable(clip_client, True)
    planned(clip_client)

    _use_cookie(clip_client, member_cookie)
    assert clip_policy(clip_client) == {"allowed": True, "preferred": False, "effective": False}

    data = feed(clip_client, modes="seek,clip")
    assert {i["title"]["media_item_id"] for i in data["items"]} == set(ids["movies"])
    assert all(i["play"]["mode"] == "seek" and i["play"]["clip_url"] is None for i in data["items"])
    assert data["clips"] is None

    item_ready = preview(clip_client, ids["movies"][0], modes="seek,clip")
    item_missing = preview(clip_client, ids["movies"][1], modes="seek,clip")
    assert item_ready["play"]["mode"] == "seek"
    assert item_missing["play"]["mode"] == "seek"
    assert list(queue_of(clip_client).tiers[clips.TIER_NOW]) == []


def test_two_level_member_isolation_for_feed_and_preview(clip_client, tmp_path):
    """管理员开：成员 A 关、成员 B 开，互不干扰（feed、preview、policy 均隔离）。"""
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    ready, missing = ids["movies"]
    info = make_clip(clip_client, ready)
    cookie_a = _create_member_and_login(clip_client, "member_a")
    cookie_b = _create_member_and_login(clip_client, "member_b")
    enable(clip_client, True)
    planned(clip_client)

    # 成员 B 打开个人偏好；成员 A 保持关闭（默认）
    _use_cookie(clip_client, cookie_b)
    prefer_clips(clip_client, True)
    assert clip_policy(clip_client) == {"allowed": True, "preferred": True, "effective": True}

    feed_b = feed(clip_client, modes="seek,clip")
    assert [i["title"]["media_item_id"] for i in feed_b["items"]] == [ready]
    assert feed_b["items"][0]["play"]["mode"] == "clip"
    assert feed_b["items"][0]["play"]["clip_url"].startswith(
        f"/api/v1/reels/clips/{info.file_id}/{info.start_ms}.mp4?token="
    )
    assert feed_b["clips"]["ready"] == 1 and feed_b["clips"]["total"] == 2
    assert preview(clip_client, ready, modes="seek,clip")["play"]["mode"] == "clip"
    assert preview(clip_client, missing, modes="seek,clip") is None
    assert list(queue_of(clip_client).tiers[clips.TIER_NOW]) == [missing]

    # 成员 A 关闭：同一时刻仍然拿到原片、clips=None、preview 照常放原片
    _use_cookie(clip_client, cookie_a)
    assert clip_policy(clip_client) == {"allowed": True, "preferred": False, "effective": False}
    feed_a = feed(clip_client, modes="seek,clip")
    assert {i["title"]["media_item_id"] for i in feed_a["items"]} == {ready, missing}
    assert all(i["play"]["mode"] == "seek" for i in feed_a["items"])
    assert feed_a["clips"] is None
    assert preview(clip_client, ready, modes="seek,clip")["play"]["mode"] == "seek"
    assert preview(clip_client, missing, modes="seek,clip")["play"]["mode"] == "seek"

    # 成员 B 依然有效，不受 A 影响
    _use_cookie(clip_client, cookie_b)
    assert feed(clip_client, modes="seek,clip")["items"][0]["play"]["mode"] == "clip"


def test_member_turning_off_keeps_background_queue_and_existing_files(clip_client, tmp_path):
    """成员（或管理员）关掉自己的偏好：后台队列不清空、作业不停、已切文件不删。"""
    ids = seed(clip_client, tmp_path, movies=3, episodes=0, extras=False)
    ready = ids["movies"][0]
    info = make_clip(clip_client, ready, payload=b"CLIPDATA" * 32)
    admin_cookie = clip_client.cookies["movieclaw_session"]
    member_cookie = _create_member_and_login(clip_client, "charlie")

    enable(clip_client, True)
    queue = planned(clip_client)
    pending_before = set(queue.queued)
    assert pending_before == set(ids["movies"][1:])
    active_job = _job(clip_client, active_only=True)

    # 成员先开后关
    _use_cookie(clip_client, member_cookie)
    prefer_clips(clip_client, True)
    assert feed(clip_client, modes="seek,clip")["items"][0]["play"]["mode"] == "clip"
    prefer_clips(clip_client, False)
    assert feed(clip_client, modes="seek,clip")["clips"] is None

    # 管理员自己也开后再关
    _use_cookie(clip_client, admin_cookie)
    prefer_clips(clip_client, True)
    prefer_clips(clip_client, False)

    # 后台队列、活跃作业、磁盘文件与统计全部完好无损
    assert set(queue_of(clip_client).queued) == pending_before
    assert _job(clip_client, active_only=True)["id"] == active_job["id"]
    assert info.path.is_file()
    assert clip_client.get("/api/v1/reels/clips/stats").json()["data"] == {
        "count": 1,
        "bytes": len(b"CLIPDATA" * 32),
    }
    assert clip_client.get("/api/v1/playback/policy").json()["data"]["reel_clips_enabled"] is True


def _set_member_ui_prefs(tc, username: str, raw_prefs) -> None:
    """直接写入成员表 ui_prefs，模拟历史版本遗留或异常结构。"""
    from movieclaw_db.models import Member

    async def write() -> None:
        async with get_database().session() as session:
            member = (
                await session.execute(select(Member).where(Member.username == username))
            ).scalar_one()
            member.ui_prefs = raw_prefs
            session.add(member)
            await session.commit()

    tc.portal.call(write)


def _set_global_ui_prefs_json(tc, value_json: str) -> None:
    """直接写入全局 ui.preferences 配置行并清缓存，模拟旧结构或脏数据。"""
    from movieclaw_api.settings.store import get_setting_store
    from movieclaw_db.models import AppSetting
    from movieclaw_db.repositories.setting_repo import SettingRepository

    async def write() -> None:
        async with get_database().session() as session:
            row = await SettingRepository(session).get("ui.preferences")
            if row is None:
                session.add(AppSetting(namespace="ui.preferences", value_json=value_json))
            else:
                row.value_json = value_json
                session.add(row)
            await session.commit()
        get_setting_store().invalidate("ui.preferences")

    tc.portal.call(write)


def test_legacy_member_ui_prefs_do_not_500_on_clips_endpoints(clip_client, tmp_path):
    """成员库里有旧偏好（缺 reels、残留 rated 行、异常字段）时，policy/feed/preview 不 500。"""
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    ready = ids["movies"][0]
    make_clip(clip_client, ready)
    member_cookie = _create_member_and_login(clip_client, "legacy_member")
    enable(clip_client, True)
    planned(clip_client)
    _use_cookie(clip_client, member_cookie)

    # 1. 残留已撤回的 rated 首页行 + 缺少 reels 字段（升级前真实存量形态）
    _set_member_ui_prefs(
        clip_client,
        "legacy_member",
        {
            "theme": "silver",
            "home": {"rows": [{"id": "rated"}, {"id": "up-next"}]},
            "poster_badges": {"rating": True, "my_rating": True},
        },
    )
    assert clip_policy(clip_client) == {"allowed": True, "preferred": False, "effective": False}
    data = feed(clip_client, modes="seek,clip")
    assert all(i["play"]["mode"] == "seek" for i in data["items"])
    assert data["clips"] is None
    assert preview(clip_client, ready, modes="seek,clip")["play"]["mode"] == "seek"

    # 2. 残留 rated 首页行且已开启 reels.use_clips
    _set_member_ui_prefs(
        clip_client,
        "legacy_member",
        {
            "theme": "silver",
            "home": {"rows": [{"id": "rated"}, {"id": "up-next"}]},
            "reels": {"use_clips": True},
        },
    )
    assert clip_policy(clip_client) == {"allowed": True, "preferred": True, "effective": True}
    assert feed(clip_client, modes="seek,clip")["items"][0]["play"]["mode"] == "clip"
    assert preview(clip_client, ready, modes="seek,clip")["play"]["mode"] == "clip"

    # 3. 其它不兼容旧结构 / reels 为 null 或非法类型：安全回落为 False，不抛 500
    for broken in (
        {"home": {"rows": [{"id": "legacy_unknown"}]}, "reels": None},
        {"reels": "bad"},
        {"reels": {"use_clips": "not-a-bool"}},
        ["not-a-dict"],
    ):
        _set_member_ui_prefs(clip_client, "legacy_member", broken)
        assert clip_policy(clip_client) == {
            "allowed": True,
            "preferred": False,
            "effective": False,
        }
        data = feed(clip_client, modes="seek,clip")
        assert all(i["play"]["mode"] == "seek" for i in data["items"])
        assert data["clips"] is None
        assert preview(clip_client, ready, modes="seek,clip")["play"]["mode"] == "seek"

    # 4. 无关分组不兼容但 reels 有效：保留用户的 reels.use_clips 偏好，不抛 500
    _set_member_ui_prefs(
        clip_client,
        "legacy_member",
        {"home": {"rows": [{"id": "legacy_unknown"}]}, "reels": {"use_clips": True}},
    )
    assert clip_policy(clip_client) == {"allowed": True, "preferred": True, "effective": True}
    assert feed(clip_client, modes="seek,clip")["items"][0]["play"]["mode"] == "clip"


def test_legacy_admin_ui_prefs_do_not_500_on_clips_endpoints(clip_client, tmp_path):
    """超管全局 ui.preferences 存在旧结构或损坏 JSON 时，policy/feed/preview 不得 500。"""
    ids = seed(clip_client, tmp_path, movies=2, episodes=0, extras=False)
    ready = ids["movies"][0]
    make_clip(clip_client, ready)
    enable(clip_client, True)
    planned(clip_client)

    # 1. 不兼容旧结构 + reels 为 null：回落为 False
    _set_global_ui_prefs_json(
        clip_client,
        json.dumps({"home": {"rows": [{"id": "legacy_unknown"}]}, "reels": None}),
    )
    assert clip_policy(clip_client) == {"allowed": True, "preferred": False, "effective": False}
    assert all(i["play"]["mode"] == "seek" for i in feed(clip_client, modes="seek,clip")["items"])
    assert preview(clip_client, ready, modes="seek,clip")["play"]["mode"] == "seek"

    # 2. 无关字段不兼容但 reels 有效：读取 reels.use_clips=True
    _set_global_ui_prefs_json(
        clip_client,
        json.dumps({"language": "legacy-unknown", "reels": {"use_clips": True}}),
    )
    assert clip_policy(clip_client) == {"allowed": True, "preferred": True, "effective": True}
    assert feed(clip_client, modes="seek,clip")["items"][0]["play"]["mode"] == "clip"

    # 3. JSON 损坏：安全回落为 False
    _set_global_ui_prefs_json(clip_client, "{broken json")
    assert clip_policy(clip_client) == {"allowed": True, "preferred": False, "effective": False}


@pytest.mark.parametrize(
    ("raw_prefs", "expected"),
    [
        (None, False),
        ({}, False),
        ({"theme": "silver"}, False),
        ({"reels": {}}, False),
        ({"reels": None}, False),
        ({"reels": "yes"}, False),
        ({"reels": {"use_clips": None}}, False),
        ({"reels": {"use_clips": "not-a-bool"}}, False),
        (["unexpected"], False),
        ({"home": {"rows": [{"id": "rated"}]}}, False),
        ({"home": {"rows": [{"id": "rated"}]}, "reels": {"use_clips": True}}, True),
        ({"home": {"rows": [{"id": "unknown-legacy"}]}}, False),
        ({"home": {"rows": [{"id": "unknown-legacy"}]}, "reels": {"use_clips": True}}, True),
    ],
)
def test_member_prefers_clips_legacy_and_malformed_prefs(raw_prefs, expected):
    """member_prefers_clips 对缺省值、旧结构与异常类型均不得抛异常。"""
    from types import SimpleNamespace

    principal = SimpleNamespace(
        kind="member",
        member_id=1,
        member=SimpleNamespace(ui_prefs=raw_prefs),
    )
    assert asyncio.run(clips.member_prefers_clips(principal)) is expected
