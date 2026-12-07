"""独立 scope 存储与 40 KB 历史分片压力测试（严格模拟宿主 64 KB 上限）。"""

from __future__ import annotations

import json

import pytest

from mikan_subscribe.models import Subscription
from mikan_subscribe.storage import MikanStore, ShardedHistoryStore, json_bytes, sub_scope

HOST_MAX_BYTES = 64 * 1024


class FakePluginStore:
    """模拟 MovieClaw 宿主的 PluginStore，强制执行 64 KB 单值上限。"""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], object] = {}
        self.write_count = 0

    async def get(self, key: str, *, scope: str = "global", default=None):
        return self.rows.get((scope, key), default)

    async def set(self, key: str, value, *, scope: str = "global", secret: bool = False) -> None:
        encoded = json.dumps(value, ensure_ascii=False).encode("utf-8")
        if len(encoded) > HOST_MAX_BYTES:
            raise ValueError(f"值超过 64 KB（{len(encoded)} 字节）")
        self.rows[(scope, key)] = json.loads(encoded.decode("utf-8"))
        self.write_count += 1

    async def delete(self, key: str, *, scope: str = "global") -> bool:
        return self.rows.pop((scope, key), None) is not None

    async def items(self, *, scope: str = "global") -> dict:
        return {k: v for (sc, k), v in self.rows.items() if sc == scope}


@pytest.mark.asyncio
async def test_subscription_scope_isolation_and_delete() -> None:
    raw = FakePluginStore()
    store = MikanStore(raw)

    sub = Subscription(
        id="sub_3141_370",
        rss_url="https://mikanani.me/RSS/Bangumi?bangumiId=3141&subgroupid=370",
        title="葬送的芙莉莲",
        year=2023,
        tmdb_id=209867,
        subgroup_name="LoliHouse",
        season=1,
    )
    await store.save_subscription(sub)
    await store.mark_episode(sub, 1, {"status": "delivered", "btih": "a" * 40, "revision": 1})
    await store.record_history(sub.id, "s01e01:aaaaaaaa", {"title": sub.title, "episode": 1, "status": "delivered", "at": 100})

    # 数据落在独立 scope sub:sub_3141_370
    assert (sub_scope(sub.id), "config") in raw.rows
    assert (sub_scope(sub.id), "eps:s01") in raw.rows
    assert (sub_scope(sub.id), "history:meta") in raw.rows

    loaded = await store.get_subscription(sub.id)
    assert loaded is not None and loaded.title == "葬送的芙莉莲"
    summaries = await store.list_summaries()
    assert len(summaries) == 1 and summaries[0].max_episode == 1

    # 删除订阅应清干净对应 scope 下所有键
    assert await store.delete_subscription(sub.id) is True
    assert await store.list_summaries() == []
    assert await raw.items(scope=sub_scope(sub.id)) == {}


@pytest.mark.asyncio
async def test_sharded_history_under_64kb_stress() -> None:
    raw = FakePluginStore()
    hs = ShardedHistoryStore(raw, scope="sub:stress_test", max_records=400)

    # 写入 220 条较长记录（总大小 > 100 KB），验证分片完全不触碰 64 KB 上限
    for idx in range(220):
        await hs.append_or_update(
            f"ep_{idx:03d}",
            {
                "title": "葬送的芙莉莲",
                "season": 1,
                "episode": idx + 1,
                "raw_title": f"[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - {idx + 1:03d} [WebRip 1080p HEVC-10bit AAC][简繁内封字幕]",
                "file_name": f"葬送的芙莉莲 (2023) - S01E{idx + 1:03d}.mkv",
                "btih": f"{idx:040x}",
                "status": "delivered",
                "at": 1700000000 + idx,
            },
        )

    meta = await raw.get("history:meta", scope="sub:stress_test")
    assert meta is not None
    assert meta["count"] == 220
    assert meta["shards"] >= 3

    for i in range(meta["shards"]):
        shard = await raw.get(f"history:{i}", scope="sub:stress_test")
        assert json_bytes(shard) <= 40 * 1024

    all_records = await hs.load()
    assert len(all_records) == 220
    assert all_records["ep_219"]["episode"] == 220

    # 追加一条新记录时，旧分片未变化不应重复写
    writes_before = raw.write_count
    await hs.append_or_update("ep_220", {"title": "葬送的芙莉莲", "episode": 221, "status": "delivered", "at": 1700000500})
    writes_delta = raw.write_count - writes_before
    # 只写最后 1 片 + 1 次 meta = 2 次写入
    assert writes_delta <= 2


@pytest.mark.asyncio
async def test_category_persistence_and_legacy_migration() -> None:
    raw = FakePluginStore()
    store = MikanStore(raw)

    # 模拟 0.1.0/0.1.1 存量订阅（config 与 subs:index 中均无 category 字段）
    await raw.set(
        "subs:index",
        [{"id": "sub_legacy_1", "title": "旧日番", "season": 1, "enabled": True, "completed": False}],
    )
    await raw.set(
        "config",
        {
            "id": "sub_legacy_1",
            "rss_url": "https://mikanime.tv/RSS/Bangumi?bangumiId=1",
            "title": "旧日番",
            "season": 1,
        },
        scope=sub_scope("sub_legacy_1"),
    )

    migrated = await store.migrate_legacy_categories()
    assert migrated == 1
    # 幂等：再次迁移应为 0
    assert await store.migrate_legacy_categories() == 0

    legacy_sub = await store.get_subscription("sub_legacy_1")
    assert legacy_sub is not None and legacy_sub.category == "jp"
    summaries = await store.list_summaries()
    assert summaries[0].category == "jp"

    # 新增国漫订阅，确认 category="cn" 正确落库
    cn_sub = Subscription(
        id="sub_cn_100",
        category="cn",
        rss_url="https://mikanime.tv/RSS/Bangumi?bangumiId=100",
        title="凡人修仙传",
        year=2020,
        season=1,
    )
    await store.save_subscription(cn_sub)
    loaded_cn = await store.get_subscription("sub_cn_100")
    assert loaded_cn is not None and loaded_cn.category == "cn"
    cn_summary = next(s for s in await store.list_summaries() if s.id == "sub_cn_100")
    assert cn_summary.category == "cn"
