"""端到端模拟测试：完整闭环 + 与宿主自带订阅/媒体库的防冲突验证。"""

from __future__ import annotations

import hashlib
import io
import logging
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from PIL import Image
from pydantic import SecretStr

import mikan_subscribe.delivery as delivery_mod
from mikan_subscribe.config import Settings
from mikan_subscribe.delivery import deliver_episode
from mikan_subscribe.engine import poll_once
from mikan_subscribe.models import DeliveryFailedEvent, EpisodeLandedEvent, Subscription
from mikan_subscribe.pan115 import Pan115Client
from mikan_subscribe.storage import MikanStore
from movieclaw_sdk.jobs import JobFailed

from .test_storage import FakePluginStore

FAKE_COOKIE = "UID=123456_A1_1700000000; CID=cidvalue; SEID=seidvalue; KID=kidvalue"


def _make_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (400, 600), color=(40, 120, 200))
    img.save(buf, format="JPEG")
    return buf.getvalue()


@dataclass
class _Node:
    id: str
    parent_id: str
    name: str
    is_dir: bool
    size: int = 0
    content: bytes = b""


class Fake115Backend:
    """完整内存版 115 网盘模拟服务（支持目录树、离线、重命名、移动、回收站、小文件上传）。"""

    def __init__(self) -> None:
        self._seq = 1000
        self.nodes: dict[str, _Node] = {
            "0": _Node("0", "", "", True),
            "100": _Node("100", "0", "影视基地", True),
            "200": _Node("200", "100", "番剧", True),
        }
        self.tasks: dict[str, dict] = {}
        self.offline_calls: list[str] = []
        self.recycled: list[str] = []
        self.offline_plan: dict[str, list[tuple[str, bytes]]] = {}
        self.offline_status_override: dict[str, str] = {}

    def _next_id(self) -> str:
        self._seq += 1
        return str(self._seq)

    def _children(self, cid: str) -> list[_Node]:
        return [n for n in self.nodes.values() if n.parent_id == cid and n.id != "0"]

    def _path_chain(self, cid: str) -> list[dict]:
        chain: list[dict] = []
        cur = cid
        while cur and cur in self.nodes:
            node = self.nodes[cur]
            chain.append({"cid": node.id, "name": node.name})
            if cur == "0":
                break
            cur = node.parent_id
        return list(reversed(chain))

    def mkdir_path(self, parent: str, rel_parts: list[str]) -> str:
        cur = parent
        for part in rel_parts:
            existing = next((n for n in self._children(cur) if n.is_dir and n.name == part), None)
            if existing is None:
                nid = self._next_id()
                existing = _Node(nid, cur, part, True)
                self.nodes[nid] = existing
            cur = existing.id
        return cur

    def add_file(self, parent: str, rel_path: str, content: bytes = b"DATA") -> _Node:
        parts = [p for p in rel_path.split("/") if p]
        dir_cid = self.mkdir_path(parent, parts[:-1]) if len(parts) > 1 else parent
        fid = self._next_id()
        node = _Node(fid, dir_cid, parts[-1], False, size=len(content) or 1024, content=content)
        self.nodes[fid] = node
        return node

    def find_by_path(self, parent: str, rel_parts: list[str]) -> _Node | None:
        cur = parent
        for idx, part in enumerate(rel_parts):
            match = next((n for n in self._children(cur) if n.name == part), None)
            if match is None:
                return None
            if idx == len(rel_parts) - 1:
                return match
            cur = match.id
        return None

    def _seed_offline_files(self, cid: str, btih: str) -> None:
        for rel_path, content in self.offline_plan.get(btih) or []:
            self.add_file(cid, rel_path, content)

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        parsed = urlparse(url)
        path = parsed.path

        if "webapi.115.com" in parsed.netloc:
            if path == "/files" and request.method == "GET":
                qs = parse_qs(parsed.query)
                cid = (qs.get("cid") or ["0"])[0]
                children = self._children(cid)
                data = []
                for n in children:
                    if n.is_dir:
                        data.append({"cid": n.id, "pid": n.parent_id, "n": n.name})
                    else:
                        data.append({"fid": n.id, "cid": n.parent_id, "n": n.name, "s": n.size})
                return httpx.Response(
                    200,
                    json={"state": True, "count": len(data), "data": data, "path": self._path_chain(cid)},
                )
            if path == "/files/add" and request.method == "POST":
                form = parse_qs(request.content.decode("utf-8"))
                pid = (form.get("pid") or ["0"])[0]
                cname = (form.get("cname") or [""])[0]
                existing = next((n for n in self._children(pid) if n.is_dir and n.name == cname), None)
                if existing is not None:
                    return httpx.Response(200, json={"state": False, "error": "该目录名称已存在"})
                nid = self._next_id()
                self.nodes[nid] = _Node(nid, pid, cname, True)
                return httpx.Response(200, json={"state": True, "cid": nid})
            if path == "/files/batch_rename" and request.method == "POST":
                form = parse_qs(request.content.decode("utf-8"))
                for key, vals in form.items():
                    if key.startswith("files_new_name[") and key.endswith("]"):
                        fid = key[len("files_new_name[") : -1]
                        if fid in self.nodes and vals:
                            self.nodes[fid].name = vals[0]
                return httpx.Response(200, json={"state": True})
            if path == "/files/move" and request.method == "POST":
                form = parse_qs(request.content.decode("utf-8"))
                pid = (form.get("pid") or ["0"])[0]
                for key, vals in form.items():
                    if key.startswith("fid[") and vals:
                        fid = vals[0]
                        if fid in self.nodes:
                            self.nodes[fid].parent_id = pid
                return httpx.Response(200, json={"state": True})
            if path == "/rb/delete" and request.method == "POST":
                form = parse_qs(request.content.decode("utf-8"))
                fid = (form.get("fid[0]") or [""])[0]
                if fid in self.nodes:
                    self.recycled.append(self.nodes[fid].name)
                    stack = [fid]
                    while stack:
                        cur = stack.pop()
                        stack.extend(n.id for n in self._children(cur))
                        self.nodes.pop(cur, None)
                return httpx.Response(200, json={"state": True})

        if "115.com" in parsed.netloc and path == "/web/lixian/":
            qs = parse_qs(parsed.query)
            ac = (qs.get("ac") or [""])[0]
            if ac == "add_task_url":
                link = (qs.get("url") or [""])[0]
                wp_path_id = (qs.get("wp_path_id") or ["0"])[0]
                btih = link.split("btih:")[-1].split("&")[0].lower()
                self.offline_calls.append(btih)
                st = self.offline_status_override.get(btih, "2")
                self.tasks[btih] = {"info_hash": btih.upper(), "status": st, "name": btih}
                if st == "2":
                    self._seed_offline_files(wp_path_id, btih)
                return httpx.Response(200, json={"state": True, "info_hash": btih.upper()})
            if ac == "task_lists":
                return httpx.Response(200, json={"state": True, "tasks": list(self.tasks.values()), "page_count": 1})

        return httpx.Response(404, json={"state": False, "error": f"Unhandled {url}"})


class FakePan115Client(Pan115Client):
    """继承真实 Pan115Client，将 put_file 直接写入内存 Fake115Backend 以便校验侧车内容。"""

    def __init__(self, cookie: str, backend: Fake115Backend) -> None:
        super().__init__(cookie, transport=httpx.MockTransport(backend.handler))
        self._backend = backend

    async def put_file(self, name: str, content: bytes, *, dir_id: str) -> dict:
        fid = self._backend._next_id()
        self._backend.nodes[fid] = _Node(fid, dir_id, name, False, size=len(content), content=content)
        return {"name": name, "cid": dir_id, "sha1": hashlib.sha1(content).hexdigest().upper(), "reuse": False}


class FakeJobContext:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self.progress: dict = {}

    async def current_progress(self) -> dict:
        return dict(self.progress)

    async def update_progress(self, **kwargs) -> None:
        self.progress.update(kwargs)

    async def raise_if_cancelled(self) -> None:
        return None


class FakeJobsService:
    def __init__(self) -> None:
        self.created: list[dict] = []
        self._seen_keys: set[str] = set()

    async def create(self, job_type: str, *, input: dict, subject: str = "", dedupe_key: str = ""):
        @dataclass
        class Ref:
            id: str
            status: str
            created: bool

        if dedupe_key in self._seen_keys:
            return Ref(id=f"job-{len(self.created)}", status="queued", created=False)
        self._seen_keys.add(dedupe_key)
        jid = f"job-{len(self.created) + 1}"
        self.created.append({"id": jid, "type": job_type, "input": input, "subject": subject, "dedupe_key": dedupe_key})
        return Ref(id=jid, status="queued", created=True)


class FakeHostOps:
    def __init__(self) -> None:
        self.scan_calls: list[dict] = []
        self.library_scanning = False
        self.host_items: list[dict] = []
        self.host_details: dict[int, dict] = {}

    async def call(self, op_id: str, params: dict):
        if op_id == "library.list":
            return [
                {
                    "id": 7,
                    "name": "动漫剧集",
                    "kind": "tv",
                    "scanning": self.library_scanning,
                    "organizing": False,
                    "cloud_folders": [
                        {"backend": "cloud-115", "remote_dir_id": "200", "display_path": "影视基地/番剧"}
                    ],
                }
            ]
        if op_id == "library.items.list":
            return list(self.host_items)
        if op_id == "library.items.get":
            return dict(self.host_details.get(int(params["media_item_id"]), {}))
        if op_id == "library.scan.start":
            self.scan_calls.append(params)
            return {"started": True, "job_id": f"scan-{len(self.scan_calls)}", "created": True}
        raise AssertionError(f"Unexpected op: {op_id}")


def _rss_xml(entries: list[tuple[str, str]]) -> str:
    items = []
    for title, btih in entries:
        items.append(
            f"""<item>
              <title>{title}</title>
              <link>https://mikanani.me/Home/Episode/{btih}</link>
              <torrent xmlns="https://mikanani.me/0.1/">
                <contentLength>500000000</contentLength>
                <pubDate>2026-12-07T08:00:00</pubDate>
              </torrent>
              <enclosure type="application/x-bittorrent" length="500000000"
                         url="https://mikanani.me/Download/20261207/{btih}.torrent" />
            </item>"""
        )
    return f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>{"".join(items)}</channel></rss>'


def _fast_delivery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(delivery_mod, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(delivery_mod, "SCAN_DELAY_SECONDS", 0)
    monkeypatch.setattr(delivery_mod, "SCAN_WAIT_INTERVAL", 0.01)
    monkeypatch.setattr(delivery_mod, "RETRY_COOLDOWN_SECONDS", 0)


@pytest.mark.asyncio
async def test_e2e_poll_deliver_rename_v2_upgrade_and_timeout_alert(monkeypatch: pytest.MonkeyPatch) -> None:
    _fast_delivery(monkeypatch)
    raw_store = FakePluginStore()
    mikan_store = MikanStore(raw_store)
    backend = Fake115Backend()
    ops = FakeHostOps()
    jobs = FakeJobsService()
    settings = Settings(cookie_115=SecretStr(FAKE_COOKIE), target_directory_id="200")
    log = logging.getLogger("test-e2e")

    sub = Subscription(
        id="sub_3141_370",
        mikan_bangumi_id="3141",
        subgroup_id="370",
        subgroup_name="LoliHouse",
        rss_url="https://mikanani.me/RSS/Bangumi?bangumiId=3141&subgroupid=370",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        bgm_id=400602,
        poster_url="https://images.example.com/frieren.jpg",
        season=1,
        start_episode=1,
        episode_offset=0,
    )
    await mikan_store.save_subscription(sub)

    ep1_v1 = "1" * 40
    ep1_v2 = "2" * 40
    ep2_v1 = "3" * 40
    ep2_v2 = "4" * 40
    ep3_fail = "5" * 40
    batch_hash = "9" * 40

    backend.offline_plan[ep1_v2] = [
        ("WrapperDir/[LoliHouse] Frieren - 01v2.mkv", b"VIDEO-EP1-V2"),
        ("WrapperDir/[LoliHouse] Frieren - 01v2.sc.ass", b"SUB-EP1-SC"),
        ("WrapperDir/最新网址-广告.mp4", b"PROMO-AD"),
    ]
    backend.offline_plan[ep2_v1] = [("[LoliHouse] Frieren - 02.mkv", b"VIDEO-EP2-V1")]
    backend.offline_plan[ep2_v2] = [("[LoliHouse] Frieren - 02v2.mkv", b"VIDEO-EP2-V2")]
    backend.offline_status_override[ep3_fail] = "-1"

    feed_state = {
        "etag": '"v1"',
        "xml": _rss_xml(
            [
                ("[LoliHouse] 葬送的芙莉莲 - 01 [1080p][简日]", ep1_v1),
                ("[LoliHouse] 葬送的芙莉莲 - 01v2 [1080p][简日]", ep1_v2),
                ("[LoliHouse] 葬送的芙莉莲 - 01 [720p][简日]", "a" * 40),
                ("[LoliHouse] 葬送的芙莉莲 [01-12 合集][1080p]", batch_hash),
            ]
        ),
    }

    def mikan_handler(req: httpx.Request) -> httpx.Response:
        if req.headers.get("if-none-match") == feed_state["etag"]:
            return httpx.Response(304)
        return httpx.Response(200, text=feed_state["xml"], headers={"ETag": feed_state["etag"]})

    poster_bytes = _make_jpeg_bytes()
    poster_transport = httpx.MockTransport(lambda req: httpx.Response(200, content=poster_bytes))
    landed_events: list[EpisodeLandedEvent] = []
    failed_events: list[DeliveryFailedEvent] = []

    async with httpx.AsyncClient(transport=httpx.MockTransport(mikan_handler)) as rss_client:
        # 第 1 轮：同批次 v1/v2 只取 v2，720p 与合集被过滤
        stat1 = await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0)
        assert stat1["queued"] == 1
        assert jobs.created[0]["input"]["btih"] == ep1_v2
        assert jobs.created[0]["input"]["revision"] == 2

        res1 = await deliver_episode(
            FakeJobContext("job-1"),
            jobs.created[0]["input"],
            settings,
            ops,
            mikan_store,
            emit_landed=landed_events.append,
            emit_failed=failed_events.append,
            pan_factory=lambda c: FakePan115Client(c, backend),
            poster_client_factory=lambda: httpx.AsyncClient(transport=poster_transport),
        )
        assert res1["file_name"] == "葬送的芙莉莲 (2023) - S01E01.mkv"
        assert ops.scan_calls[-1] == {
            "library_id": 7,
            "body": {"cloud_paths": ["影视基地/番剧/葬送的芙莉莲 (2023)"]},
        }
        nfo_node = backend.find_by_path("200", ["葬送的芙莉莲 (2023)", "tvshow.nfo"])
        poster_node = backend.find_by_path("200", ["葬送的芙莉莲 (2023)", "poster.jpg"])
        ep1_node = backend.find_by_path("200", ["葬送的芙莉莲 (2023)", "Season 01", "葬送的芙莉莲 (2023) - S01E01.mkv"])
        sub1_node = backend.find_by_path("200", ["葬送的芙莉莲 (2023)", "Season 01", "葬送的芙莉莲 (2023) - S01E01.zh-Hans.ass"])
        assert nfo_node is not None and b"<tmdbid>209867</tmdbid>" in nfo_node.content
        assert poster_node is not None and len(poster_node.content) == len(poster_bytes)
        assert ep1_node is not None and ep1_node.content == b"VIDEO-EP1-V2"
        assert sub1_node is not None and sub1_node.content == b"SUB-EP1-SC"
        assert len(landed_events) == 1

        # 第 2 轮：ETag 304
        stat2 = await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0)
        assert stat2["not_modified"] == 1 and stat2["queued"] == 0

        # 第 3 轮：EP02v1 追加到同目录，不覆写用户已改过的 tvshow.nfo
        nfo_node.content = b"<tvshow><custom>user-edited</custom></tvshow>"
        feed_state["etag"] = '"v2"'
        feed_state["xml"] = _rss_xml([("[LoliHouse] 葬送的芙莉莲 - 02 [1080p][简日]", ep2_v1)])
        stat3 = await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0)
        assert stat3["queued"] == 1
        await deliver_episode(
            FakeJobContext("job-2"),
            jobs.created[-1]["input"],
            settings,
            ops,
            mikan_store,
            emit_landed=landed_events.append,
            pan_factory=lambda c: FakePan115Client(c, backend),
            poster_client_factory=lambda: httpx.AsyncClient(transport=poster_transport),
        )
        ep2_node = backend.find_by_path("200", ["葬送的芙莉莲 (2023)", "Season 01", "葬送的芙莉莲 (2023) - S01E02.mkv"])
        assert ep2_node is not None and ep2_node.content == b"VIDEO-EP2-V1"
        assert nfo_node.content == b"<tvshow><custom>user-edited</custom></tvshow>"

        # 第 4 轮：EP02v2 修正版自动替换旧版
        feed_state["etag"] = '"v3"'
        feed_state["xml"] = _rss_xml([("[LoliHouse] 葬送的芙莉莲 - 02v2 [1080p][简日]", ep2_v2)])
        stat4 = await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0)
        assert stat4["queued"] == 1 and jobs.created[-1]["input"]["replace_existing"] is True
        await deliver_episode(
            FakeJobContext("job-3"),
            jobs.created[-1]["input"],
            settings,
            ops,
            mikan_store,
            emit_landed=landed_events.append,
            pan_factory=lambda c: FakePan115Client(c, backend),
            poster_client_factory=lambda: httpx.AsyncClient(transport=poster_transport),
        )
        ep2_new = backend.find_by_path("200", ["葬送的芙莉莲 (2023)", "Season 01", "葬送的芙莉莲 (2023) - S01E02.mkv"])
        assert ep2_new is not None and ep2_new.content == b"VIDEO-EP2-V2"
        assert "葬送的芙莉莲 (2023) - S01E02.mkv" in backend.recycled

        # 第 5 轮：离线失败跨轮最多重试 2 次（第 3 次失败后转告警且不再入队）
        for attempt in range(3):
            feed_state["etag"] = f'"v4-{attempt}"'
            feed_state["xml"] = _rss_xml([("[LoliHouse] 葬送的芙莉莲 - 03 [1080p][简日]", ep3_fail)])
            jobs._seen_keys.clear()
            stat_fail = await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0)
            assert stat_fail["queued"] == 1
            with pytest.raises(JobFailed):
                await deliver_episode(
                    FakeJobContext(f"job-fail-{attempt}"),
                    jobs.created[-1]["input"],
                    settings,
                    ops,
                    mikan_store,
                    emit_failed=failed_events.append,
                    pan_factory=lambda c: FakePan115Client(c, backend),
                )
        assert len(failed_events) == 1 and failed_events[0].episode == 3
        feed_state["etag"] = '"v4-after"'
        jobs._seen_keys.clear()
        assert (await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0))["queued"] == 0


@pytest.mark.asyncio
async def test_no_conflict_reuse_host_existing_entry_and_skip_owned_episode(monkeypatch: pytest.MonkeyPatch) -> None:
    """防冲突测试 1：宿主已有同番（不同目录名）且已有 EP01 → EP01 不投离线，EP02 复用宿主目录且不写 NFO/海报。"""
    _fast_delivery(monkeypatch)
    mikan_store = MikanStore(FakePluginStore())
    backend = Fake115Backend()
    ops = FakeHostOps()
    settings = Settings(cookie_115=SecretStr(FAKE_COOKIE), target_directory_id="200")

    # 宿主库已有条目，目录名为自定义写法「葬送的芙莉莲 [tmdbid-209867]/Season 1」且已有 EP01
    backend.add_file("200", "葬送的芙莉莲 [tmdbid-209867]/Season 1/Frieren.S01E01.mkv", b"HOST-EP1")
    ops.host_items = [
        {"media_item_id": 42, "kind": "tv", "tmdb_id": 209867, "title": "葬送的芙莉莲", "year": 2023}
    ]
    ops.host_details[42] = {
        "media_item_id": 42,
        "tmdb_id": 209867,
        "files": [
            {
                "season_number": 1,
                "episode_number": 1,
                "state": "in_place",
                "missing": False,
                "cloud": {"remote_path": "影视基地/番剧/葬送的芙莉莲 [tmdbid-209867]/Season 1/Frieren.S01E01.mkv"},
            }
        ],
    }

    sub = Subscription(
        id="sub_3141_370",
        rss_url="https://mikanani.me/RSS/Bangumi?bangumiId=3141&subgroupid=370",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        poster_url="https://images.example.com/frieren.jpg",
        season=1,
    )
    await mikan_store.save_subscription(sub)

    # 尝试投递 EP01 → 宿主库已有，连 115 离线都不发起
    ep1_hash = "b" * 40
    res1 = await deliver_episode(
        FakeJobContext("job-skip-ep1"),
        {"sub_id": sub.id, "episode": 1, "revision": 1, "btih": ep1_hash, "magnet": f"magnet:?xt=urn:btih:{ep1_hash}", "raw_title": "EP01"},
        settings,
        ops,
        mikan_store,
        pan_factory=lambda c: FakePan115Client(c, backend),
    )
    assert res1["skipped"] is True and res1["reason"] == "host_library"
    assert backend.offline_calls == []

    # 尝试投递 EP02 → 复用既有目录「葬送的芙莉莲 [tmdbid-209867]/Season 1」，不新建「葬送的芙莉莲 (2023)」，不抢写 tvshow.nfo/poster.jpg
    ep2_hash = "c" * 40
    backend.offline_plan[ep2_hash] = [("[LoliHouse] Frieren - 02.mkv", b"MIKAN-EP2")]
    res2 = await deliver_episode(
        FakeJobContext("job-reuse-ep2"),
        {"sub_id": sub.id, "episode": 2, "revision": 1, "btih": ep2_hash, "magnet": f"magnet:?xt=urn:btih:{ep2_hash}", "raw_title": "EP02"},
        settings,
        ops,
        mikan_store,
        pan_factory=lambda c: FakePan115Client(c, backend),
    )
    assert res2["cloud_path"] == "影视基地/番剧/葬送的芙莉莲 [tmdbid-209867]"
    assert backend.find_by_path("200", ["葬送的芙莉莲 (2023)"]) is None
    assert backend.find_by_path("200", ["葬送的芙莉莲 [tmdbid-209867]", "Season 1", "葬送的芙莉莲 (2023) - S01E02.mkv"]) is not None
    # 宿主已建档条目：绝不抢写 tvshow.nfo 与 poster.jpg
    assert backend.find_by_path("200", ["葬送的芙莉莲 [tmdbid-209867]", "tvshow.nfo"]) is None
    assert backend.find_by_path("200", ["葬送的芙莉莲 [tmdbid-209867]", "poster.jpg"]) is None
    assert ops.scan_calls[-1] == {
        "library_id": 7,
        "body": {"cloud_paths": ["影视基地/番剧/葬送的芙莉莲 [tmdbid-209867]"]},
    }


@pytest.mark.asyncio
async def test_no_conflict_skip_when_115_file_already_exists_pre_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """防冲突测试 2：即使宿主还没扫描入账，115 目标季目录已存在同集视频 → 离线前直接跳过。"""
    _fast_delivery(monkeypatch)
    mikan_store = MikanStore(FakePluginStore())
    backend = Fake115Backend()
    ops = FakeHostOps()
    settings = Settings(cookie_115=SecretStr(FAKE_COOKIE), target_directory_id="200")

    backend.add_file("200", "葬送的芙莉莲 (2023)/Season 01/Frieren.S01E05.1080p.mkv", b"EXISTING")
    sub = Subscription(
        id="sub_3141_370",
        rss_url="https://mikanani.me/RSS/Bangumi?bangumiId=3141&subgroupid=370",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        season=1,
    )
    await mikan_store.save_subscription(sub)

    ep5_hash = "d" * 40
    res = await deliver_episode(
        FakeJobContext("job-skip-115"),
        {"sub_id": sub.id, "episode": 5, "revision": 1, "btih": ep5_hash, "magnet": f"magnet:?xt=urn:btih:{ep5_hash}", "raw_title": "EP05"},
        settings,
        ops,
        mikan_store,
        pan_factory=lambda c: FakePan115Client(c, backend),
    )
    assert res["skipped"] is True and res["reason"] == "existing_115_file"
    assert backend.offline_calls == []


@pytest.mark.asyncio
async def test_no_conflict_skip_scan_when_host_scan_in_flight(monkeypatch: pytest.MonkeyPatch) -> None:
    """防冲突测试 3：宿主正在扫描该库时，单集正常落库，但跳过重复触发扫描且绝不触发全库扫描。"""
    _fast_delivery(monkeypatch)
    mikan_store = MikanStore(FakePluginStore())
    backend = Fake115Backend()
    ops = FakeHostOps()
    ops.library_scanning = True
    settings = Settings(cookie_115=SecretStr(FAKE_COOKIE), target_directory_id="200")

    sub = Subscription(
        id="sub_3141_370",
        rss_url="https://mikanani.me/RSS/Bangumi?bangumiId=3141&subgroupid=370",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        season=1,
    )
    await mikan_store.save_subscription(sub)

    ep6_hash = "e" * 40
    backend.offline_plan[ep6_hash] = [("[LoliHouse] Frieren - 06.mkv", b"VIDEO-EP6")]
    res = await deliver_episode(
        FakeJobContext("job-busy-scan"),
        {"sub_id": sub.id, "episode": 6, "revision": 1, "btih": ep6_hash, "magnet": f"magnet:?xt=urn:btih:{ep6_hash}", "raw_title": "EP06"},
        settings,
        ops,
        mikan_store,
        pan_factory=lambda c: FakePan115Client(c, backend),
    )
    assert res["file_name"] == "葬送的芙莉莲 (2023) - S01E06.mkv"
    assert res["scan_triggered"] is False
    assert res["scan_skipped_reason"] == "library_busy"
    assert ops.scan_calls == []


@pytest.mark.asyncio
async def test_category_routing_and_multilevel_dir_auto_create(monkeypatch: pytest.MonkeyPatch) -> None:
    """按日番/国漫分类取不同目录与媒体库，且多级路径缺失时由 ensure_dir 自动建齐。"""
    _fast_delivery(monkeypatch)
    mikan_store = MikanStore(FakePluginStore())
    backend = Fake115Backend()
    # 预先只建「影视」根目录（cid=300），「番剧/日番」与「番剧/国漫」均不存在，验证自动逐级创建
    yingshi_cid = backend.mkdir_path("0", ["影视"])

    class DualLibOps:
        def __init__(self) -> None:
            self.scan_calls: list[dict] = []

        async def call(self, op_id: str, params: dict):
            if op_id == "library.list":
                return [
                    {
                        "id": 11,
                        "name": "日番",
                        "kind": "tv",
                        "scanning": False,
                        "organizing": False,
                        "cloud_folders": [
                            {"backend": "cloud-115", "remote_dir_id": yingshi_cid, "display_path": "影视"}
                        ],
                    },
                    {
                        "id": 12,
                        "name": "国漫",
                        "kind": "tv",
                        "scanning": False,
                        "organizing": False,
                        "cloud_folders": [
                            {"backend": "cloud-115", "remote_dir_id": yingshi_cid, "display_path": "影视"}
                        ],
                    },
                ]
            if op_id == "library.items.list":
                return []
            if op_id == "library.scan.start":
                self.scan_calls.append(params)
                return {"started": True, "job_id": "scan-1", "created": True}
            raise AssertionError(op_id)

    ops = DualLibOps()
    jobs = FakeJobsService()
    settings = Settings(
        cookie_115=SecretStr(FAKE_COOKIE),
        target_dir_cid_jp="影视/番剧/日番",
        target_library_id_jp=11,
        target_dir_cid_cn="影视/番剧/国漫",
        target_library_id_cn=12,
    )

    cn_sub = Subscription(
        id="sub_cn_200",
        category="cn",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=200",
        title="凡人修仙传",
        year=2020,
        tmdb_id=107089,
        season=1,
    )
    await mikan_store.save_subscription(cn_sub)

    cn_hash = "f" * 40
    backend.offline_plan[cn_hash] = [("[LoliHouse] 凡人修仙传 - 01.mkv", b"CN-VIDEO")]
    xml = _rss_xml([("[LoliHouse] 凡人修仙传 - 01 [1080p][简日]", cn_hash)])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=xml))) as rss_client:
        stat = await poll_once(mikan_store, settings, jobs, rss_client, logging.getLogger("test-cat"), jitter_fn=lambda: 0)
        assert stat["queued"] == 1
        job_input = jobs.created[0]["input"]
        # 验证 deliver job 载荷显式包含 category
        assert job_input["category"] == "cn"

    res = await deliver_episode(
        FakeJobContext("job-cn-1"),
        job_input,
        settings,
        ops,
        mikan_store,
        pan_factory=lambda c: FakePan115Client(c, backend),
    )
    assert res["category"] == "cn"
    assert res["cloud_path"] == "影视/番剧/国漫/凡人修仙传 (2020)"
    assert backend.find_by_path("0", ["影视", "番剧", "国漫", "凡人修仙传 (2020)", "Season 01", "凡人修仙传 (2020) - S01E01.mkv"]) is not None
    assert ops.scan_calls[-1] == {
        "library_id": 12,
        "body": {"cloud_paths": ["影视/番剧/国漫/凡人修仙传 (2020)"]},
    }

    # 验证缺失凭据时返回明确的 HOST_CREDENTIAL_UNAVAILABLE（宿主没开放网盘凭据接口）
    empty_settings = Settings(target_dir_cid_cn="影视/番剧/国漫", target_library_id_cn=12)
    with pytest.raises(JobFailed) as exc_info:
        await deliver_episode(
            FakeJobContext("job-no-cred"),
            job_input,
            empty_settings,
            ops,
            mikan_store,
            pan_factory=lambda c: FakePan115Client(c, backend),
        )
    assert exc_info.value.code == "HOST_CREDENTIAL_UNAVAILABLE"
    assert "宿主未开放网盘凭据接口" in str(exc_info.value)


@pytest.mark.asyncio
async def test_event_handoff_mode_emits_pan_deliver_compatible_payload_without_cookie():
    """0.1.3 默认 event 模式：无需 115 Cookie，发现新集后发 mikan-subscribe.deliver-requested，载荷通过 pan-deliver 严格校验。"""
    import sys
    from pathlib import Path

    pan_deliver_root = str(Path(__file__).resolve().parents[2] / "pan-deliver")
    if pan_deliver_root not in sys.path:
        sys.path.insert(0, pan_deliver_root)
    from pan_deliver.note import DeliveryEventPayload

    from mikan_subscribe.models import DeliverRequestedEvent

    raw_store = FakePluginStore()
    mikan_store = MikanStore(raw_store)
    jobs = FakeJobsService()

    # 不填任何 115 Cookie，按日番/国漫分别配纯数字 CID 与库 ID
    settings = Settings(
        target_dir_cid_jp="1001",
        target_library_id_jp=10,
        target_dir_cid_cn="1002",
        target_library_id_cn=11,
    )
    assert settings.delivery_mode == "event"

    jp_sub = Subscription(
        id="sub_jp_evt",
        category="jp",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=4126",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        poster_url="https://image.tmdb.org/t/p/w500/frieren.jpg",
        season=1,
    )
    cn_sub = Subscription(
        id="sub_cn_evt",
        category="cn",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=5002",
        title="凡人修仙传 100%",
        year=2020,
        tmdb_id=106436,
        poster_url="",
        season=2,
    )
    await mikan_store.save_subscription(jp_sub)
    await mikan_store.save_subscription(cn_sub)

    jp_hash = "1" * 40
    cn_hash = "2" * 40

    def rss_handler(req: httpx.Request) -> httpx.Response:
        if "4126" in str(req.url):
            xml = _rss_xml([("[LoliHouse] 葬送的芙莉莲 - 01 [WebRip 1080p][简日]", jp_hash)])
        else:
            xml = _rss_xml([("[国漫组] 凡人修仙传 - 03 [1080p]", cn_hash)])
        return httpx.Response(200, text=xml)

    emitted: list[DeliverRequestedEvent] = []

    async def capture_event(evt: DeliverRequestedEvent) -> None:
        emitted.append(evt)

    async with httpx.AsyncClient(transport=httpx.MockTransport(rss_handler)) as rss_client:
        stat = await poll_once(
            mikan_store,
            settings,
            jobs,
            rss_client,
            logging.getLogger("test-event-handoff"),
            jitter_fn=lambda: 0,
            emit_deliver_request=capture_event,
        )
        assert stat["queued"] == 2
        assert stat["errors"] == []
        # 不创建本地 115 投递 Job
        assert jobs.created == []
        assert len(emitted) == 2

        # 再跑一轮，已发事件的 BTIH 幂等跳过
        stat2 = await poll_once(
            mikan_store,
            settings,
            jobs,
            rss_client,
            logging.getLogger("test-event-handoff"),
            jitter_fn=lambda: 0,
            emit_deliver_request=capture_event,
        )
        assert stat2["queued"] == 0
        assert len(emitted) == 2

    by_title = {evt.title: evt for evt in emitted}
    jp_evt = by_title["葬送的芙莉莲"]
    cn_evt = by_title["凡人修仙传 100%"]

    assert jp_evt.media_type == "tv"
    assert jp_evt.season == 1
    assert jp_evt.target_directory_id == "1001"
    assert jp_evt.library_id == 10
    assert jp_evt.directory_name == "葬送的芙莉莲 (2023)"
    assert jp_evt.poster_url == "https://image.tmdb.org/t/p/w500/frieren.jpg"

    assert cn_evt.season == 2
    assert cn_evt.target_directory_id == "1002"
    assert cn_evt.library_id == 11
    assert "%" not in cn_evt.directory_name
    assert cn_evt.poster_url is None

    # 跨插件契约严格校验：必须通过 pan-deliver 的 DeliveryEventPayload（extra="forbid"）
    for evt in emitted:
        validated = DeliveryEventPayload.model_validate(evt.model_dump(mode="json"))
        assert validated.link == evt.link
        assert validated.season == evt.season
        assert validated.episode == evt.episode
        assert validated.revision == evt.revision
        assert validated.library_id == evt.library_id
        assert validated.target_directory_id == evt.target_directory_id

    # 0.1.6：publish 时先记 pending，收到 pan-deliver.delivery-finished(succeeded) 回执后才转 delivered 并增加 delivered_count
    from mikan_subscribe.engine import handle_delivery_finished
    from mikan_subscribe.models import DeliveryFinishedEvent

    jp_eps = await mikan_store.get_season_episodes(jp_sub.id, 1)
    assert jp_eps["01"]["status"] == "pending"
    summaries = {s.id: s for s in await mikan_store.list_summaries()}
    assert summaries[jp_sub.id].delivered_count == 0
    assert jp_evt.episode == 1 and jp_evt.revision == 1
    assert cn_evt.episode == 3 and cn_evt.revision == 1

    await handle_delivery_finished(
        mikan_store,
        settings,
        DeliveryFinishedEvent(job_id="j-jp", btih=jp_hash, status="succeeded", title=jp_sub.title, season=1, episode=1),
        logging.getLogger("test-receipt"),
    )
    await handle_delivery_finished(
        mikan_store,
        settings,
        DeliveryFinishedEvent(job_id="j-cn", btih=cn_hash, status="succeeded", title=cn_sub.title, season=2, episode=3),
        logging.getLogger("test-receipt"),
    )
    jp_eps_after = await mikan_store.get_season_episodes(jp_sub.id, 1)
    assert jp_eps_after["01"]["status"] == "delivered"
    summaries_after = {s.id: s for s in await mikan_store.list_summaries()}
    assert summaries_after[jp_sub.id].delivered_count == 1
    assert summaries_after[jp_sub.id].max_episode == 1
    assert summaries_after[cn_sub.id].delivered_count == 1
    assert summaries_after[cn_sub.id].max_episode == 3


@pytest.mark.asyncio
async def test_event_mode_marks_episode_and_enforces_same_episode_policy():
    """event 模式：同集 E28 被三组字幕组发布时，first_only 仅投递一次并增长 delivered_count；allow_alternatives 允许其他组但同 BTIH 仍幂等跳过。"""
    from mikan_subscribe.models import DeliverRequestedEvent

    raw_store = FakePluginStore()
    mikan_store = MikanStore(raw_store)
    jobs = FakeJobsService()

    # 全字幕组订阅（subgroup_id=""），模拟实测 E28 出现 3 个字幕组的场景
    sub = Subscription(
        id="sub_multi_group",
        category="jp",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=4126",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        season=1,
    )
    await mikan_store.save_subscription(sub)

    h_a1 = "a" * 40
    h_b1 = "b" * 40
    h_c1 = "c" * 40
    h_b2 = "d" * 40
    h_a2 = "e" * 40

    feed_xml = {"body": _rss_xml([
        ("[SubA] 葬送的芙莉莲 - 28 [1080p][简日]", h_a1),
        ("[SubB] 葬送的芙莉莲 - 28 [1080p][简日]", h_b1),
        ("[SubC] 葬送的芙莉莲 - 28 [1080p][简日]", h_c1),
    ])}
    emitted: list[DeliverRequestedEvent] = []

    async def capture(evt: DeliverRequestedEvent) -> None:
        emitted.append(evt)

    settings_first = Settings(target_dir_cid_jp="1001", target_library_id_jp=10)
    assert settings_first.same_episode_policy == "first_only"

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, text=feed_xml["body"]))
    ) as rss_client:
        # 第 1 轮：三组同时发 E28 → first_only 只投 1 次，publish 时先记 pending，收到 succeeded 回执后转 delivered
        from mikan_subscribe.engine import handle_delivery_finished
        from mikan_subscribe.models import DeliveryFinishedEvent

        stat1 = await poll_once(
            mikan_store, settings_first, jobs, rss_client, logging.getLogger("test-policy"),
            jitter_fn=lambda: 0, emit_deliver_request=capture,
        )
        assert stat1["queued"] == 1
        assert len(emitted) == 1
        assert emitted[0].episode == 28 and emitted[0].revision == 1
        assert h_a1 in emitted[0].link

        eps = await mikan_store.get_season_episodes(sub.id, 1)
        assert eps["28"]["status"] == "pending"
        assert eps["28"]["btih"] == h_a1
        await handle_delivery_finished(
            mikan_store,
            settings_first,
            DeliveryFinishedEvent(job_id="j-a1", btih=h_a1, status="succeeded", title=sub.title, season=1, episode=28),
            logging.getLogger("test-policy"),
        )
        eps = await mikan_store.get_season_episodes(sub.id, 1)
        assert eps["28"]["status"] == "delivered"
        summaries = {s.id: s for s in await mikan_store.list_summaries()}
        assert summaries[sub.id].delivered_count == 1
        assert summaries[sub.id].max_episode == 28

        # 第 2 轮：SubB 发了 28v2（不同字幕组），SubC 仍在 RSS → first_only 全部跳过
        feed_xml["body"] = _rss_xml([
            ("[SubA] 葬送的芙莉莲 - 28 [1080p][简日]", h_a1),
            ("[SubB] 葬送的芙莉莲 - 28v2 [1080p][简日]", h_b2),
            ("[SubC] 葬送的芙莉莲 - 28 [1080p][简日]", h_c1),
        ])
        stat2 = await poll_once(
            mikan_store, settings_first, jobs, rss_client, logging.getLogger("test-policy"),
            jitter_fn=lambda: 0, emit_deliver_request=capture,
        )
        assert stat2["queued"] == 0
        assert len(emitted) == 1

        # 第 3 轮：同一字幕组 SubA 发了 28v2 → first_only 允许同组修订版升级
        feed_xml["body"] = _rss_xml([
            ("[SubA] 葬送的芙莉莲 - 28v2 [1080p][简日]", h_a2),
            ("[SubB] 葬送的芙莉莲 - 28v2 [1080p][简日]", h_b2),
        ])
        stat3 = await poll_once(
            mikan_store, settings_first, jobs, rss_client, logging.getLogger("test-policy"),
            jitter_fn=lambda: 0, emit_deliver_request=capture,
        )
        assert stat3["queued"] == 1
        assert len(emitted) == 2
        assert h_a2 in emitted[-1].link and emitted[-1].revision == 2

        # 第 4 轮：切换 allow_alternatives → 允许不同字幕组新 BTIH（SubB 的 h_b2）投递
        settings_alt = Settings(
            target_dir_cid_jp="1001", target_library_id_jp=10, same_episode_policy="allow_alternatives",
        )
        stat4 = await poll_once(
            mikan_store, settings_alt, jobs, rss_client, logging.getLogger("test-policy"),
            jitter_fn=lambda: 0, emit_deliver_request=capture,
        )
        assert stat4["queued"] == 1
        assert len(emitted) == 3
        assert h_b2 in emitted[-1].link

        # 第 5 轮：allow_alternatives 下相同 BTIH 仍然幂等跳过
        stat5 = await poll_once(
            mikan_store, settings_alt, jobs, rss_client, logging.getLogger("test-policy"),
            jitter_fn=lambda: 0, emit_deliver_request=capture,
        )
        assert stat5["queued"] == 0
        assert len(emitted) == 3


@pytest.mark.asyncio
async def test_frieren_3821_cross_season_absolute_episode_mapping(caplog):
    """3821（葬送的芙莉莲第二季，TMDB 209867）真实案例：绝对集号 38 → S02E10、末季缺失推算、手动覆盖与 season_unresolved 拦截。"""
    from mikan_subscribe.engine import resolve_season_episode
    from mikan_subscribe.mikan import TmdbSeasonMap, fetch_tmdb_season_map
    from mikan_subscribe.models import DeliverRequestedEvent

    # 1) TMDB 有 S1=28, S2=10：自动换算 38 → S02E10（无论 season=None 还是 season=2）
    tmdb_split = TmdbSeasonMap(seasons={1: 28, 2: 10}, total_episodes=38, source="discover")
    sub_auto = Subscription(
        id="sub_3821_auto",
        category="jp",
        mikan_bangumi_id="3821",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=3821",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        # season 默认 None → 自动换算
    )
    assert sub_auto.season is None
    assert sub_auto.episode_offset == 0
    assert resolve_season_episode(sub_auto, 28, tmdb_seasons=tmdb_split) == (1, 28)
    assert resolve_season_episode(sub_auto, 29, tmdb_seasons=tmdb_split) == (2, 1)
    assert resolve_season_episode(sub_auto, 38, tmdb_seasons=tmdb_split) == (2, 10)
    assert resolve_season_episode(sub_auto, 39, tmdb_seasons=tmdb_split) is None

    # 2) TMDB 209867 S2 集数为 0（元数据空）但有 total_episodes=38：用 total - sum(前季) 推算出 S2=10 → 38 → S02E10
    tmdb_s2_empty = TmdbSeasonMap(seasons={1: 28, 2: 0}, total_episodes=38, source="discover")
    assert resolve_season_episode(sub_auto, 38, tmdb_seasons=tmdb_s2_empty) == (2, 10)

    # 3) 实测 NAS TMDB 209867 现状（TMDB 仅录 S1=38、无 S2）：
    tmdb_real_209867 = TmdbSeasonMap(seasons={1: 38}, total_episodes=38, source="library")
    # 3a) season=None 跟随 TMDB 结构 → S01E38（不会错写成 S01E66）
    assert resolve_season_episode(sub_auto, 38, tmdb_seasons=tmdb_real_209867) == (1, 38)
    # 3b) 手动固定 season=2 但未给 offset → TMDB 无 S2 信息，记 season_unresolved（拒绝把 38 硬塞进 S02）
    sub_s2_no_offset = sub_auto.model_copy(update={"season": 2, "episode_offset": 0})
    assert resolve_season_episode(sub_s2_no_offset, 38, tmdb_seasons=tmdb_real_209867) is None
    # 3c) 订阅级手动覆盖 season=2 + episode_offset=-28：strict_season_check=True（默认）拒绝不存在的 S2；关闭后放行 → S02E10
    sub_manual_override = sub_auto.model_copy(update={"season": 2, "episode_offset": -28})
    assert resolve_season_episode(sub_manual_override, 38, tmdb_seasons=tmdb_real_209867, strict_season_check=True) is None
    assert resolve_season_episode(sub_manual_override, 38, tmdb_seasons=tmdb_real_209867, strict_season_check=False) == (2, 10)

    # 4) 无 tmdb_id 且无手动覆盖 → season_unresolved（绝不猜 season=1）
    sub_no_tmdb = Subscription(
        id="sub_no_tmdb",
        category="jp",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=9999",
        title="未知新番",
        tmdb_id=None,
    )
    assert resolve_season_episode(sub_no_tmdb, 1, tmdb_seasons=None) is None

    # 5) poll_once 端到端验证：3821 绝对集号 38 通过宿主库元数据换算为 S02E10 发出事件；无 TMDB 订阅记 season_unresolved 并跳过
    raw_store = FakePluginStore()
    mikan_store = MikanStore(raw_store)
    jobs = FakeJobsService()
    await mikan_store.save_subscription(sub_auto)
    await mikan_store.save_subscription(sub_no_tmdb)

    ep38_hash = "8" * 40
    unk_hash = "9" * 40

    def rss_handler(req: httpx.Request) -> httpx.Response:
        if "3821" in str(req.url):
            xml = _rss_xml([("[UHA-Wing] 葬送的芙莉莲 - 38 [1080p][简日]", ep38_hash)])
        else:
            xml = _rss_xml([("[SubX] 未知新番 - 01 [1080p]", unk_hash)])
        return httpx.Response(200, text=xml)

    from movieclaw_api.services.host_ops import _operation_index
    from movieclaw_mcp.dispatch import build_request

    op_index = _operation_index()

    class MockSeasonOps:
        async def call(self, op_id: str, params: dict):
            # 用真实宿主 build_request 校验所有 host-op 入参
            build_request(op_index[op_id], params or {})
            if op_id == "discover.get-title-details":
                # 模拟实测宿主 discover 不带 seasons 字段，触发 library 兜底
                return {"title": {"title_ref": "tmdb:tv:209867", "extent_label": "2 季"}, "metadata": {}}
            if op_id == "library.list":
                return [{"id": 6, "kind": "tv", "name": "日番剧集"}]
            if op_id == "library.items.list":
                return [{"media_item_id": 95214, "tmdb_id": 209867, "kind": "tv", "title": "葬送的芙莉莲"}]
            if op_id == "library.items.get":
                return {"media_item_id": 95214, "seasons": [1, 2], "number_of_episodes": 38}
            if op_id == "library.items.list-episodes":
                if params["season_number"] == 1:
                    return {"episodes": [{"episode_number": i} for i in range(1, 29)]}
                if params["season_number"] == 2:
                    # 模拟 S2 元数据为空，验证 total_episodes - sum(前季) 推算
                    return {"episodes": []}
            return {}

    mock_ops = MockSeasonOps()
    fetched_map = await fetch_tmdb_season_map(mock_ops, 209867, preferred_library_ids=[6])
    assert fetched_map == TmdbSeasonMap(seasons={1: 28, 2: 0}, total_episodes=38, season_count=2, source="library")

    emitted: list[DeliverRequestedEvent] = []

    async def capture(evt: DeliverRequestedEvent) -> None:
        emitted.append(evt)

    settings = Settings(target_dir_cid_jp="1001", target_library_id_jp=6)
    with caplog.at_level("WARNING"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(rss_handler)) as rss_client:
            stat = await poll_once(
                mikan_store,
                settings,
                jobs,
                rss_client,
                logging.getLogger("test-3821"),
                jitter_fn=lambda: 0,
                emit_deliver_request=capture,
                ops=mock_ops,
            )

    assert stat["queued"] == 1
    assert len(emitted) == 1
    assert emitted[0].title == "葬送的芙莉莲"
    assert emitted[0].season == 2
    assert emitted[0].episode == 10
    assert emitted[0].library_id == 6

    # 3821 的 S02E10 正确记入 Season 02 水位（publish 时先记 pending，回执成功转 delivered）
    s2_eps = await mikan_store.get_season_episodes(sub_auto.id, 2)
    assert s2_eps["10"]["status"] == "pending"
    # 未知新番没有瞎投 season=1，而是记为 season_unresolved 并写告警日志
    assert "season_unresolved" in caplog.text
    unk_items, _ = await mikan_store.query_history(sub_id=sub_no_tmdb.id)
    assert any(h.get("status") == "season_unresolved" for h in unk_items)


@pytest.mark.parametrize(("label", "expected"), [
    ("1 季", 1),
    ("1季", 1),
    ("共 2 季", 2),
    ("3 季 · 36 集", 3),
    ("1 Season", 1),
    ("2 Seasons", 2),
    ("1 season", 1),
    ("", None),
    (None, None),
    ("12 集", None),
    ("未知", None),
    ("0 季", None),
    ("第 2 季", None),
])
def test_parse_extent_season_count(label, expected):
    from mikan_subscribe.mikan import parse_extent_season_count

    assert parse_extent_season_count(label) == expected


@pytest.mark.asyncio
async def test_new_anime_first_poll_uses_extent_label_and_avoids_deadlock(caplog):
    """新番尚未入库：extent_label='1 季' 首轮直接投 S01E38；extent_label='2 季' 且无各季集数时仍跳过不猜。"""
    from mikan_subscribe.models import DeliverRequestedEvent

    raw_store = FakePluginStore()
    mikan_store = MikanStore(raw_store)
    jobs = FakeJobsService()

    sub_one = Subscription(
        id="sub_new_1s",
        category="jp",
        mikan_bangumi_id="3821",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=3821",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
    )
    sub_two = Subscription(
        id="sub_new_2s",
        category="jp",
        mikan_bangumi_id="4000",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=4000",
        title="多季未入库新番",
        year=2024,
        tmdb_id=999002,
    )
    await mikan_store.save_subscription(sub_one)
    await mikan_store.save_subscription(sub_two)

    h1 = "1" * 40
    h2 = "2" * 40

    def rss_handler(req: httpx.Request) -> httpx.Response:
        if "3821" in str(req.url):
            return httpx.Response(200, text=_rss_xml([("[UHA-Wing] 葬送的芙莉莲 - 38 [1080p]", h1)]))
        return httpx.Response(200, text=_rss_xml([("[SubA] 多季未入库新番 - 15 [1080p]", h2)]))

    class EmptyLibraryOps:
        async def call(self, op_id: str, params: dict):
            if op_id == "discover.get-title-details":
                if params["title_ref"] == "tmdb:tv:209867":
                    return {"title": {"extent_label": "1 季"}, "metadata": {}}
                return {"title": {"extent_label": "2 Seasons"}, "metadata": {}}
            if op_id == "library.list":
                return [{"id": 6, "kind": "tv", "name": "日番剧集"}]
            if op_id == "library.items.list":
                return []  # 新番尚未入库！
            return {}

    emitted: list[DeliverRequestedEvent] = []

    async def capture(evt: DeliverRequestedEvent) -> None:
        emitted.append(evt)

    settings = Settings(target_dir_cid_jp="1001", target_library_id_jp=6)
    with caplog.at_level("WARNING"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(rss_handler)) as rss_client:
            stat = await poll_once(
                mikan_store, settings, jobs, rss_client, logging.getLogger("test-new-anime"),
                jitter_fn=lambda: 0, emit_deliver_request=capture, ops=EmptyLibraryOps(),
            )
    assert stat["queued"] == 1
    assert len(emitted) == 1
    assert emitted[0].title == "葬送的芙莉莲"
    assert emitted[0].season == 1 and emitted[0].episode == 38
    two_hist, _ = await mikan_store.query_history(sub_id=sub_two.id)
    assert any(h.get("status") == "season_unresolved" for h in two_hist)


@pytest.mark.asyncio
async def test_strict_season_check_rejects_nonexistent_season_and_can_be_disabled(caplog):
    """strict_season_check=True（默认）拒绝手动填不存在的 season=2 并输出明确告警；关闭则尊重手填。"""
    from mikan_subscribe.models import DeliverRequestedEvent

    raw_store = FakePluginStore()
    mikan_store = MikanStore(raw_store)
    jobs = FakeJobsService()

    sub = Subscription(
        id="sub_strict_s2",
        category="jp",
        mikan_bangumi_id="3821",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=3821",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        season=2,
        episode_offset=-28,
    )
    await mikan_store.save_subscription(sub)

    h38 = "7" * 40
    xml = _rss_xml([("[UHA-Wing] 葬送的芙莉莲 - 38 [1080p]", h38)])

    class OneSeasonDiscoverOps:
        async def call(self, op_id: str, params: dict):
            if op_id == "discover.get-title-details":
                return {"title": {"extent_label": "1 季"}, "metadata": {}}
            if op_id == "library.list":
                return [{"id": 6, "kind": "tv", "name": "日番剧集"}]
            if op_id == "library.items.list":
                return []
            return {}

    emitted: list[DeliverRequestedEvent] = []

    async def capture(evt: DeliverRequestedEvent) -> None:
        emitted.append(evt)

    # 1) 默认 strict_season_check=True：拒绝 season=2，写明确提示日志，不投递
    settings_strict = Settings(target_dir_cid_jp="1001", target_library_id_jp=6)
    assert settings_strict.strict_season_check is True
    with caplog.at_level("WARNING"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=xml))) as rss_client:
            stat1 = await poll_once(
                mikan_store, settings_strict, jobs, rss_client, logging.getLogger("test-strict"),
                jitter_fn=lambda: 0, emit_deliver_request=capture, ops=OneSeasonDiscoverOps(),
            )
    assert stat1["queued"] == 0
    assert emitted == []
    assert "TMDB 显示只有 1 季，season=2 不可用，请用绝对集号或等元数据补齐" in caplog.text
    hist, _ = await mikan_store.query_history(sub_id=sub.id)
    assert any(h.get("status") == "season_unresolved" for h in hist)

    # 2) 关闭 strict_season_check=False：尊重用户手填 season=2, episode_offset=-28 → S02E10
    settings_relaxed = Settings(target_dir_cid_jp="1001", target_library_id_jp=6, strict_season_check=False)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=xml))) as rss_client:
        stat2 = await poll_once(
            mikan_store, settings_relaxed, jobs, rss_client, logging.getLogger("test-strict"),
            jitter_fn=lambda: 0, emit_deliver_request=capture, ops=OneSeasonDiscoverOps(),
        )
    assert stat2["queued"] == 1
    assert len(emitted) == 1
    assert emitted[0].season == 2 and emitted[0].episode == 10


@pytest.mark.asyncio
async def test_delivery_finished_receipt_confirm_rollback_and_retry_limit(caplog):
    """事件回执闭环：publish 记 pending；succeeded 转 delivered；failed/cancelled 回滚重投；超过 max_event_retries 标 give_up。"""
    from mikan_subscribe.engine import handle_delivery_finished
    from mikan_subscribe.models import DeliverRequestedEvent, DeliveryFinishedEvent

    raw_store = FakePluginStore()
    mikan_store = MikanStore(raw_store)
    jobs = FakeJobsService()

    sub = Subscription(
        id="sub_receipt",
        category="jp",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=4126",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        season=1,
    )
    await mikan_store.save_subscription(sub)

    h_bad = "a" * 40
    h_ok = "b" * 40
    feed_xml = {"body": _rss_xml([("[SubA] 葬送的芙莉莲 - 01 [1080p]", h_bad)])}
    emitted: list[DeliverRequestedEvent] = []

    async def capture(evt: DeliverRequestedEvent) -> None:
        emitted.append(evt)

    settings = Settings(target_dir_cid_jp="1001", target_library_id_jp=6, max_event_retries=3)
    log = logging.getLogger("test-receipt-loop")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=feed_xml["body"]))
    ) as rss_client:
        # 第 1 次尝试：publish 记 pending，delivered_count 仍为 0；pending 期间再 poll 不重复投
        assert (await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0, emit_deliver_request=capture))["queued"] == 1
        assert (await mikan_store.get_season_episodes(sub.id, 1))["01"]["status"] == "pending"
        assert (await mikan_store.list_summaries())[0].delivered_count == 0
        assert (await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0, emit_deliver_request=capture))["queued"] == 0

        # 回执 1（failed）：回滚水位，下轮可重投
        r1 = await handle_delivery_finished(
            mikan_store, settings,
            DeliveryFinishedEvent(job_id="j1", btih=h_bad, status="failed", title=sub.title, season=1, episode=1, error="OFFLINE_FAILED"),
            log,
        )
        assert r1 == {"matched": 1, "actions": ["rolled_back"]}
        assert "01" not in await mikan_store.get_season_episodes(sub.id, 1)

        # 第 2 次尝试 + 回执 2（cancelled）：再回滚
        assert (await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0, emit_deliver_request=capture))["queued"] == 1
        r2 = await handle_delivery_finished(
            mikan_store, settings,
            DeliveryFinishedEvent(job_id="j2", btih=h_bad, status="cancelled", title=sub.title, season=1, episode=1, error="cancelled"),
            log,
        )
        assert r2 == {"matched": 1, "actions": ["rolled_back"]}

        # 第 3 次尝试 + 回执 3（failed）：达到 max_event_retries=3，标 give_up 不再重试
        assert (await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0, emit_deliver_request=capture))["queued"] == 1
        with caplog.at_level("WARNING"):
            r3 = await handle_delivery_finished(
                mikan_store, settings,
                DeliveryFinishedEvent(job_id="j3", btih=h_bad, status="failed", title=sub.title, season=1, episode=1, error="OFFLINE_FAILED"),
                log,
            )
        assert r3 == {"matched": 1, "actions": ["give_up"]}
        assert "give_up" in caplog.text
        assert (await mikan_store.get_season_episodes(sub.id, 1))["01"]["status"] == "give_up"

        # 第 4 轮：已 give_up 的 BTIH 永久跳过（防死循环）
        assert (await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0, emit_deliver_request=capture))["queued"] == 0

        # 正常第 2 集：publish 记 pending → succeeded 回执转 delivered，delivered_count 涨到 1
        feed_xml["body"] = _rss_xml([
            ("[SubA] 葬送的芙莉莲 - 01 [1080p]", h_bad),
            ("[SubA] 葬送的芙莉莲 - 02 [1080p]", h_ok),
        ])
        assert (await poll_once(mikan_store, settings, jobs, rss_client, log, jitter_fn=lambda: 0, emit_deliver_request=capture))["queued"] == 1
        assert (await mikan_store.list_summaries())[0].delivered_count == 0
        r_ok = await handle_delivery_finished(
            mikan_store, settings,
            DeliveryFinishedEvent(job_id="j4", btih=h_ok, status="succeeded", title=sub.title, season=1, episode=2),
            log,
        )
        assert r_ok == {"matched": 1, "actions": ["delivered"]}
        assert (await mikan_store.get_season_episodes(sub.id, 1))["02"]["status"] == "delivered"
        summary = (await mikan_store.list_summaries())[0]
        assert summary.delivered_count == 1
        assert summary.max_episode == 2


@pytest.mark.asyncio
async def test_pending_timeout_rolls_back_and_respects_max_event_retries(caplog):
    """pending 超过 pending_timeout_seconds 未收到回执时自动按 failed 回滚重投（即使 RSS 304），计入 attempts 直至 give_up。"""
    from mikan_subscribe.models import DeliverRequestedEvent

    raw_store = FakePluginStore()
    mikan_store = MikanStore(raw_store)
    jobs = FakeJobsService()

    sub = Subscription(
        id="sub_pending_timeout",
        category="jp",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=3821",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        season=1,
    )
    await mikan_store.save_subscription(sub)

    h38 = "e" * 40
    xml = _rss_xml([("[SubA] 葬送的芙莉莲 - 38 [1080p]", h38)])
    emitted: list[DeliverRequestedEvent] = []

    async def capture(evt: DeliverRequestedEvent) -> None:
        emitted.append(evt)

    def rss_handler(request: httpx.Request) -> httpx.Response:
        # 模拟真实蜜柑 ETag 缓存：携带相同 ETag 时返回 304
        if request.headers.get("If-None-Match") == '"etag-v1"':
            return httpx.Response(304)
        return httpx.Response(200, text=xml, headers={"ETag": '"etag-v1"'})

    settings = Settings(target_dir_cid_jp="1001", target_library_id_jp=6, max_event_retries=3)
    assert settings.pending_timeout_seconds == 900
    log = logging.getLogger("test-pending-timeout")

    async with httpx.AsyncClient(transport=httpx.MockTransport(rss_handler)) as rss_client:
        # t=1000：第 1 次发事件，记录 pending_since=1000, attempts=1
        st1 = await poll_once(
            mikan_store, settings, jobs, rss_client, log,
            jitter_fn=lambda: 0, emit_deliver_request=capture, now=1000,
        )
        assert st1["queued"] == 1
        ep_row = (await mikan_store.get_season_episodes(sub.id, 1))["38"]
        assert ep_row["status"] == "pending"
        assert ep_row["pending_since"] == 1000
        assert ep_row["attempts"] == 1

        # t=1500（仅过 500s < 900s）：未超时，保持 pending 不重投
        st_early = await poll_once(
            mikan_store, settings, jobs, rss_client, log,
            jitter_fn=lambda: 0, emit_deliver_request=capture, now=1500,
        )
        assert st_early["queued"] == 0
        assert len(emitted) == 1

        # t=1900（已过 900s >= 900s）：超时回滚并绕过 ETag 304 当轮立即重投，attempts=2
        st2 = await poll_once(
            mikan_store, settings, jobs, rss_client, log,
            jitter_fn=lambda: 0, emit_deliver_request=capture, now=1900,
        )
        assert st2["queued"] == 1
        assert len(emitted) == 2
        ep_row2 = (await mikan_store.get_season_episodes(sub.id, 1))["38"]
        assert ep_row2["status"] == "pending"
        assert ep_row2["pending_since"] == 1900
        assert ep_row2["attempts"] == 2

        # t=2800：再次超时回滚并第 3 次投递，attempts=3
        st3 = await poll_once(
            mikan_store, settings, jobs, rss_client, log,
            jitter_fn=lambda: 0, emit_deliver_request=capture, now=2800,
        )
        assert st3["queued"] == 1
        assert len(emitted) == 3
        assert (await mikan_store.get_season_episodes(sub.id, 1))["38"]["attempts"] == 3

        # t=3700：第 3 次仍超时（attempts=3 >= max_event_retries=3），标记 give_up 不再重投
        with caplog.at_level("WARNING"):
            st4 = await poll_once(
                mikan_store, settings, jobs, rss_client, log,
                jitter_fn=lambda: 0, emit_deliver_request=capture, now=3700,
            )
        assert st4["queued"] == 0
        assert len(emitted) == 3
        assert "give_up" in caplog.text
        assert (await mikan_store.get_season_episodes(sub.id, 1))["38"]["status"] == "give_up"
        assert (await mikan_store.get_seen_btihs(sub.id))[h38]["status"] == "give_up"

        # t=5000：已 give_up 永久跳过
        st5 = await poll_once(
            mikan_store, settings, jobs, rss_client, log,
            jitter_fn=lambda: 0, emit_deliver_request=capture, now=5000,
        )
        assert st5["queued"] == 0
        assert len(emitted) == 3
