"""插件持久化存储：按番剧独立 scope 隔离 + 40 KB 历史分片存储。

宿主 ``plugin-data`` 单值硬上限为 64 KB（按 ``json.dumps(value, ensure_ascii=False)`` 的
UTF-8 字节算）。本模块确保：

- 全局索引 ``subs:index`` 只保存轻量摘要；
- 每部番剧的配置、分季集数水位、BTIH 去重表和历史记录全部落在 ``scope = f"sub:{sub_id}"``；
- 历史记录按 40 KB 字节预算切分成 ``history:meta`` + ``history:<i>``，取 UTF-8 与 ASCII 转义
  两者较大值计算，保证任何宿主键值始终远低于 64 KB；
- 所有写入按事件循环内 ``asyncio.Lock`` 串行化，变更分片先写、``meta`` 最后原子切换。
"""

from __future__ import annotations

import asyncio
import json
import time
import weakref
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Self

from .models import Subscription, SubscriptionSummary

MAX_VALUE_BYTES = 48 * 1024
SHARD_BUDGET_BYTES = 40 * 1024
ENTRY_BUDGET_BYTES = 16 * 1024
TEXT_FIELD_KEEP = 384

META_KEY = "history:meta"
SHARD_PREFIX = "history:"
FORMAT = "mikan-sub-history-shards"
FORMAT_VERSION = 1
MAX_SHARDS = 2000
MAX_HISTORY_PER_SUB = 500
MAX_SEEN_BTIHS = 200

_TEXT_FIELDS = ("title", "raw_title", "file_name", "reason", "error", "subgroup")


def sub_scope(sub_id: str) -> str:
    return f"sub:{sub_id}"


def season_eps_key(season: int) -> str:
    return f"eps:s{season:02d}"


def json_bytes(value: Any) -> int:
    utf8 = len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
    escaped = len(json.dumps(value))
    return max(utf8, escaped)


def _shrink_record(key: str, record: dict, budget: int = ENTRY_BUDGET_BYTES) -> dict:
    item = [key, record]
    if json_bytes(item) <= budget:
        return record
    shrunk = dict(record)
    for field_name in _TEXT_FIELDS:
        val = shrunk.get(field_name)
        if isinstance(val, str) and len(val) > TEXT_FIELD_KEEP:
            shrunk[field_name] = val[:TEXT_FIELD_KEEP] + "…"
            shrunk["truncated"] = True
    if json_bytes([key, shrunk]) <= budget:
        return shrunk
    summary = {
        "sub_id": shrunk.get("sub_id", ""),
        "title": str(shrunk.get("title", ""))[:128],
        "season": shrunk.get("season"),
        "episode": shrunk.get("episode"),
        "btih": shrunk.get("btih", ""),
        "status": shrunk.get("status", ""),
        "at": shrunk.get("at"),
        "truncated": True,
    }
    return {k: v for k, v in summary.items() if v not in (None, "")}


def pack_shards(records: dict[str, dict], *, budget: int = SHARD_BUDGET_BYTES) -> list[list]:
    """将 ``{key: record}`` 按字节预算贪心打包成多片。"""
    shards: list[list] = []
    current: list[list] = []
    current_size = 2  # "[]"
    for key, record in records.items():
        item = [key, record]
        item_size = json_bytes(item)
        if item_size + 2 > budget:
            item = [key, _shrink_record(str(key), record)]
            item_size = json_bytes(item)
        extra = item_size if not current else item_size + 2
        if current and current_size + extra > budget:
            shards.append(current)
            current = []
            current_size = 2
            extra = item_size
        current.append(item)
        current_size += extra
    if current:
        shards.append(current)
    return shards


class _LoopLock:
    """按当前运行中的事件循环惰性绑定的异步锁。"""

    __slots__ = ("_lock", "_loop")

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock: asyncio.Lock | None = None

    def _current(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._loop is not loop:
            self._loop = loop
            self._lock = asyncio.Lock()
        return self._lock

    async def __aenter__(self) -> Self:
        await self._current().acquire()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        assert self._lock is not None
        self._lock.release()


@dataclass
class _ShardState:
    data: dict[str, dict] = field(default_factory=dict)
    payloads: list[list] = field(default_factory=list)
    meta: dict | None = None
    rev: int = 0

    @property
    def shard_count(self) -> int:
        if isinstance(self.meta, dict) and isinstance(self.meta.get("shards"), int):
            return int(self.meta["shards"])
        return len(self.payloads)


class ShardedHistoryStore:
    """作用于指定 scope 的 40 KB 分片历史存储器。"""

    def __init__(self, store: Any, *, scope: str, max_records: int = MAX_HISTORY_PER_SUB) -> None:
        self._store = store
        self._scope = scope
        self._max_records = max_records
        self._lock = _LoopLock()

    async def load(self) -> dict[str, dict]:
        async with self._lock:
            state = await self._read()
            return dict(state.data)

    async def append_or_update(self, key: str, record: dict) -> dict[str, dict]:
        async with self._lock:
            state = await self._read()
            current = dict(state.data)
            current[key] = dict(record)
            if self._max_records > 0 and len(current) > self._max_records:
                ordered = sorted(
                    current.items(),
                    key=lambda kv: (int(kv[1].get("at") or 0), kv[0]),
                    reverse=True,
                )[: self._max_records]
                current = dict(reversed(ordered))
            await self._write(current, state)
            return current

    async def clear(self) -> None:
        async with self._lock:
            state = await self._read()
            for idx in range(max(len(state.payloads), state.shard_count)):
                await self._delete(f"{SHARD_PREFIX}{idx}")
            await self._delete(META_KEY)

    async def _read(self) -> _ShardState:
        meta = await self._get(META_KEY)
        if _valid_meta(meta):
            payloads: list[list] = []
            for idx in range(int(meta["shards"])):
                raw = await self._get(f"{SHARD_PREFIX}{idx}")
                payloads.append(_normalize_payload(raw))
            return _ShardState(
                data=_merge_payloads(payloads),
                payloads=payloads,
                meta=meta,
                rev=int(meta.get("rev") or 0),
            )
        return _ShardState()

    async def _write(self, records: dict[str, dict], previous: _ShardState) -> None:
        shards = pack_shards(records)
        old_payloads = previous.payloads if previous.meta else []
        for idx, payload in enumerate(shards):
            if idx < len(old_payloads) and old_payloads[idx] == payload:
                continue
            await self._set(f"{SHARD_PREFIX}{idx}", payload)
        meta = {
            "format": FORMAT,
            "version": FORMAT_VERSION,
            "count": len(records),
            "shards": len(shards),
            "rev": previous.rev + 1,
            "updated_at": int(time.time()),
        }
        await self._set(META_KEY, meta)
        for idx in range(len(shards), len(old_payloads)):
            await self._delete(f"{SHARD_PREFIX}{idx}")

    async def _get(self, key: str) -> Any:
        return await self._store.get(key, scope=self._scope, default=None)

    async def _set(self, key: str, value: Any) -> None:
        await self._store.set(key, value, scope=self._scope)

    async def _delete(self, key: str) -> None:
        delete = getattr(self._store, "delete", None)
        if callable(delete):
            await delete(key, scope=self._scope)
        else:
            await self._store.set(key, None, scope=self._scope)


def _valid_meta(meta: Any) -> bool:
    return (
        isinstance(meta, dict)
        and meta.get("format") == FORMAT
        and isinstance(meta.get("shards"), int)
        and 0 <= meta["shards"] <= MAX_SHARDS
    )


def _normalize_payload(payload: Any) -> list[list]:
    if not isinstance(payload, list):
        return []
    pairs: list[list] = []
    for item in payload:
        if isinstance(item, (list, tuple)) and len(item) == 2 and isinstance(item[1], dict):
            pairs.append([str(item[0]), item[1]])
    return pairs


def _merge_payloads(payloads: list[list]) -> dict[str, dict]:
    data: dict[str, dict] = {}
    for payload in payloads:
        for key, record in payload:
            data[key] = record
    return data


_LOCK_REGISTRY: weakref.WeakKeyDictionary[Any, _LoopLock] = weakref.WeakKeyDictionary()


class MikanStore:
    """统一管理订阅索引、单番配置、分季集数水位、BTIH 去重与分片历史。"""

    def __init__(self, store: Any) -> None:
        self._store = store
        try:
            lock = _LOCK_REGISTRY.get(store)
            if lock is None:
                lock = _LoopLock()
                _LOCK_REGISTRY[store] = lock
        except TypeError:
            lock = _LoopLock()
        self._lock = lock
        self._histories: dict[str, ShardedHistoryStore] = {}

    def history_for(self, sub_id: str) -> ShardedHistoryStore:
        hs = self._histories.get(sub_id)
        if hs is None:
            hs = ShardedHistoryStore(self._store, scope=sub_scope(sub_id))
            self._histories[sub_id] = hs
        return hs

    # ---- 订阅 CRUD --------------------------------------------------------

    async def list_summaries(self) -> list[SubscriptionSummary]:
        raw = await self._store.get("subs:index", default=[]) or []
        result: list[SubscriptionSummary] = []
        for item in raw:
            if isinstance(item, dict) and item.get("id"):
                result.append(SubscriptionSummary.model_validate(item))
        return result

    async def get_subscription(self, sub_id: str) -> Subscription | None:
        raw = await self._store.get("config", scope=sub_scope(sub_id), default=None)
        if not isinstance(raw, dict):
            return None
        return Subscription.model_validate(raw)

    async def list_subscriptions(self) -> list[Subscription]:
        summaries = await self.list_summaries()
        subs: list[Subscription] = []
        for summary in summaries:
            sub = await self.get_subscription(summary.id)
            if sub is not None:
                subs.append(sub)
        return subs

    async def save_subscription(self, sub: Subscription) -> Subscription:
        async with self._lock:
            now = int(time.time())
            if not sub.created_at:
                sub = sub.model_copy(update={"created_at": now})
            sub = sub.model_copy(update={"updated_at": now})
            await self._store.set("config", sub.model_dump(mode="json"), scope=sub_scope(sub.id))
            all_eps = await self.get_all_season_episodes(sub.id, hint_season=sub.season)
            if sub.season is not None:
                eps_pool = [all_eps.get(sub.season) or {}]
            else:
                eps_pool = list(all_eps.values())
            delivered = [
                int(k)
                for eps in eps_pool
                for k, v in eps.items()
                if str(k).isdigit() and v.get("status") == "delivered"
            ]
            summary = SubscriptionSummary(
                id=sub.id,
                category=sub.category,
                title=sub.title,
                year=sub.year,
                season=sub.season,
                subgroup_name=sub.subgroup_name,
                poster_url=sub.poster_url,
                enabled=sub.enabled,
                completed=sub.completed,
                max_episode=max(delivered) if delivered else 0,
                delivered_count=len(delivered),
                updated_at=sub.updated_at,
            )
            await self._upsert_summary(summary)
            return sub

    async def migrate_legacy_categories(self) -> int:
        """存量订阅迁移：为缺少 category 字段的旧订阅补齐默认值 ``jp``（幂等）。"""
        async with self._lock:
            raw_index = await self._store.get("subs:index", default=[]) or []
            if not isinstance(raw_index, list) or not raw_index:
                return 0
            migrated = 0
            index_changed = False
            new_index: list[dict] = []
            for item in raw_index:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                sub_id = str(item["id"])
                raw_cfg = await self._store.get("config", scope=sub_scope(sub_id), default=None)
                effective_cat = "jp"
                if isinstance(raw_cfg, dict):
                    if raw_cfg.get("category") not in ("jp", "cn"):
                        patched_cfg = {**raw_cfg, "category": "jp"}
                        await self._store.set("config", patched_cfg, scope=sub_scope(sub_id))
                        migrated += 1
                    else:
                        effective_cat = str(raw_cfg["category"])
                if item.get("category") not in ("jp", "cn"):
                    item = {**item, "category": effective_cat}
                    index_changed = True
                    if not isinstance(raw_cfg, dict):
                        migrated += 1
                new_index.append(item)
            if index_changed:
                await self._store.set("subs:index", new_index)
            return migrated

    async def delete_subscription(self, sub_id: str) -> bool:
        async with self._lock:
            existing = await self.get_subscription(sub_id)
            summaries = await self.list_summaries()
            new_summaries = [s for s in summaries if s.id != sub_id]
            if existing is None and len(new_summaries) == len(summaries):
                return False
            await self._store.set("subs:index", [s.model_dump(mode="json") for s in new_summaries])
            scope = sub_scope(sub_id)
            await self.history_for(sub_id).clear()
            items_fn = getattr(self._store, "items", None)
            delete_fn = getattr(self._store, "delete", None)
            if callable(items_fn) and callable(delete_fn):
                keys = list((await items_fn(scope=scope) or {}).keys())
                for key in keys:
                    await delete_fn(key, scope=scope)
            else:
                for key in ("config", "seen_btih", "etag"):
                    if callable(delete_fn):
                        await delete_fn(key, scope=scope)
                    else:
                        await self._store.set(key, None, scope=scope)
                if existing is not None and existing.season is not None:
                    ekey = season_eps_key(existing.season)
                    if callable(delete_fn):
                        await delete_fn(ekey, scope=scope)
                    else:
                        await self._store.set(ekey, None, scope=scope)
            self._histories.pop(sub_id, None)
            return True

    async def _upsert_summary(self, summary: SubscriptionSummary) -> None:
        summaries = await self.list_summaries()
        replaced = False
        out: list[dict] = []
        for item in summaries:
            if item.id == summary.id:
                out.append(summary.model_dump(mode="json"))
                replaced = True
            else:
                out.append(item.model_dump(mode="json"))
        if not replaced:
            out.append(summary.model_dump(mode="json"))
        await self._store.set("subs:index", out)

    # ---- 分季集数水位 -----------------------------------------------------

    async def get_season_episodes(self, sub_id: str, season: int) -> dict[str, dict]:
        raw = await self._store.get(season_eps_key(season), scope=sub_scope(sub_id), default={})
        return dict(raw) if isinstance(raw, dict) else {}

    async def get_all_season_episodes(
        self, sub_id: str, *, hint_season: int | None = None
    ) -> dict[int, dict[str, dict]]:
        result: dict[int, dict[str, dict]] = {}
        items_fn = getattr(self._store, "items", None)
        if callable(items_fn):
            scope_items = await items_fn(scope=sub_scope(sub_id)) or {}
            for key, val in scope_items.items():
                if isinstance(key, str) and key.startswith("eps:s") and key[5:].isdigit() and isinstance(val, dict):
                    result[int(key[5:])] = dict(val)
        if hint_season is not None and hint_season not in result:
            eps = await self.get_season_episodes(sub_id, hint_season)
            if eps:
                result[hint_season] = eps
        return result

    async def mark_episode(
        self, sub: Subscription, episode: int, entry: dict, *, season: int | None = None
    ) -> None:
        async with self._lock:
            target_season = season if season is not None else (sub.season if sub.season is not None else 1)
            eps = await self.get_season_episodes(sub.id, target_season)
            eps[f"{episode:02d}"] = dict(entry)
            await self._store.set(season_eps_key(target_season), eps, scope=sub_scope(sub.id))
            if sub.season is not None:
                delivered = [
                    int(k) for k, v in eps.items() if str(k).isdigit() and v.get("status") == "delivered"
                ]
            else:
                all_eps = await self.get_all_season_episodes(sub.id, hint_season=target_season)
                all_eps[target_season] = eps
                delivered = [
                    int(k)
                    for season_map in all_eps.values()
                    for k, v in season_map.items()
                    if str(k).isdigit() and v.get("status") == "delivered"
                ]
            summary = SubscriptionSummary(
                id=sub.id,
                category=sub.category,
                title=sub.title,
                year=sub.year,
                season=sub.season,
                subgroup_name=sub.subgroup_name,
                poster_url=sub.poster_url,
                enabled=sub.enabled,
                completed=sub.completed,
                max_episode=max(delivered) if delivered else 0,
                delivered_count=len(delivered),
                updated_at=int(time.time()),
            )
            await self._upsert_summary(summary)

    async def clear_episode(
        self,
        sub: Subscription,
        episode: int,
        *,
        season: int | None = None,
        expected_btih: str | None = None,
    ) -> bool:
        """回滚指定集的水位记录（若传入 expected_btih，仅在匹配时清除，避免误伤其他成功的版本）。"""
        async with self._lock:
            target_season = season if season is not None else (sub.season if sub.season is not None else 1)
            eps = await self.get_season_episodes(sub.id, target_season)
            ep_key = f"{episode:02d}"
            cur = eps.get(ep_key)
            if cur is None:
                return False
            if expected_btih:
                cur_btih = str(cur.get("btih") or "").lower()
                if cur_btih and cur_btih != expected_btih.lower():
                    return False
            eps.pop(ep_key, None)
            await self._store.set(season_eps_key(target_season), eps, scope=sub_scope(sub.id))
            if sub.season is not None:
                delivered = [
                    int(k) for k, v in eps.items() if str(k).isdigit() and v.get("status") == "delivered"
                ]
            else:
                all_eps = await self.get_all_season_episodes(sub.id, hint_season=target_season)
                all_eps[target_season] = eps
                delivered = [
                    int(k)
                    for season_map in all_eps.values()
                    for k, v in season_map.items()
                    if str(k).isdigit() and v.get("status") == "delivered"
                ]
            summary = SubscriptionSummary(
                id=sub.id,
                category=sub.category,
                title=sub.title,
                year=sub.year,
                season=sub.season,
                subgroup_name=sub.subgroup_name,
                poster_url=sub.poster_url,
                enabled=sub.enabled,
                completed=sub.completed,
                max_episode=max(delivered) if delivered else 0,
                delivered_count=len(delivered),
                updated_at=int(time.time()),
            )
            await self._upsert_summary(summary)
            return True

    # ---- BTIH 去重与重试状态 ----------------------------------------------

    async def get_seen_btihs(self, sub_id: str) -> dict[str, dict]:
        raw = await self._store.get("seen_btih", scope=sub_scope(sub_id), default={})
        return dict(raw) if isinstance(raw, dict) else {}

    async def update_seen_btih(self, sub_id: str, btih: str, entry: dict) -> None:
        async with self._lock:
            seen = await self.get_seen_btihs(sub_id)
            seen[btih.lower()] = dict(entry)
            if len(seen) > MAX_SEEN_BTIHS:
                ordered = sorted(
                    seen.items(),
                    key=lambda kv: int(kv[1].get("updated_at") or kv[1].get("at") or 0),
                    reverse=True,
                )[:MAX_SEEN_BTIHS]
                seen = dict(reversed(ordered))
            await self._store.set("seen_btih", seen, scope=sub_scope(sub_id))

    # ---- ETag / Last-Modified 条件请求缓存 --------------------------------

    async def get_feed_cache(self, sub_id: str) -> dict[str, str]:
        raw = await self._store.get("etag", scope=sub_scope(sub_id), default={})
        return dict(raw) if isinstance(raw, dict) else {}

    async def set_feed_cache(self, sub_id: str, *, etag: str = "", last_modified: str = "") -> None:
        payload = {"etag": etag, "last_modified": last_modified, "updated_at": int(time.time())}
        await self._store.set("etag", payload, scope=sub_scope(sub_id))

    # ---- 分片历史记录与全局运行状态 ---------------------------------------

    async def record_history(self, sub_id: str, key: str, record: dict) -> None:
        enriched = {"sub_id": sub_id, **record}
        if not enriched.get("at"):
            enriched["at"] = int(time.time())
        await self.history_for(sub_id).append_or_update(key, enriched)

    async def query_history(
        self,
        *,
        sub_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        sub_ids = [sub_id] if sub_id else [s.id for s in await self.list_summaries()]
        rows: list[dict] = []
        for sid in sub_ids:
            records = await self.history_for(sid).load()
            for rec_key, rec in records.items():
                if status and status != "all" and rec.get("status") != status:
                    continue
                rows.append({"key": rec_key, **rec})
        rows.sort(key=lambda r: (int(r.get("at") or 0), str(r.get("key") or "")), reverse=True)
        total = len(rows)
        start = max(0, offset)
        end = start + max(1, min(limit, 500))
        return rows[start:end], total

    async def get_last_run(self) -> dict | None:
        raw = await self._store.get("state:last_run", default=None)
        return dict(raw) if isinstance(raw, dict) else None

    async def set_last_run(self, stat: dict) -> None:
        await self._store.set("state:last_run", dict(stat))
