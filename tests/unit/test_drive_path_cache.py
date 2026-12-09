"""The host-owned drive cache honors its limits and invalidates exact directory IDs."""

import asyncio
import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from movieclaw_api.services.drives import path_cache
from movieclaw_api.services.drives.path_cache import TTL, DrivePathCacheService, PathCache


async def test_invalidation_removes_descendants_and_preserves_siblings_and_accounts(tmp_path):
    cache = PathCache(tmp_path / "paths.sqlite3")
    paths = {
        "parent": (("root", "Root"), ("parent", "Parent")),
        "child": (("root", "Root"), ("parent", "Parent"), ("child", "Child")),
        "sibling": (("root", "Root"), ("sibling", "Sibling")),
        "a/b": (("a/b", "Slash"),),
        "detached": (),
        "": (),
    }
    for account in ("one", "two"):
        await cache.put(account=account, paths=paths)
    await cache.invalidate(account="one", cids={"", "parent", "a", "b"})
    assert await cache.get(account="one", cids=set(paths)) == {
        cid: paths[cid] for cid in ("sibling", "a/b", "detached")
    }
    assert await cache.get(account="two", cids=set(paths)) == {
        cid: chain for cid, chain in paths.items() if cid
    }
    await cache.invalidate(account="one", cids={"a/b", "detached"})
    assert await cache.get(account="one", cids=set(paths)) == {"sibling": paths["sibling"]}


async def test_read_misses_and_empty_operations_do_not_create_database(tmp_path):
    filename = tmp_path / "cache" / "paths.sqlite3"
    cache = PathCache(filename)
    assert await cache.get(account="one", cids={"missing"}) == {}
    assert await cache.get(account="one", cids=set()) == {}
    await cache.put(account="one", paths={})
    await cache.put(account="one", paths={"": ()})
    await cache.invalidate(account="one", cids=set())
    await cache.invalidate(account="one", cids={"missing"})
    assert not filename.parent.exists()


async def test_expiration_and_eviction_remove_index_entries(tmp_path, monkeypatch):
    now = 40_000
    monkeypatch.setattr(path_cache, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(path_cache, "MAX_ROWS", 2)
    filename = tmp_path / "paths.sqlite3"
    cache = PathCache(filename)
    await cache.put(account="one", paths={"first": ()})
    now += 1
    await cache.put(account="one", paths={"second": (), "third": ()})
    assert await cache.get(account="one", cids={"first", "second", "third"}) == {
        "second": (),
        "third": (),
    }
    now += TTL
    assert await cache.get(account="one", cids={"second", "third"}) == {}
    await cache.put(account="one", paths={"fourth": ()})
    with closing(sqlite3.connect(filename)) as db:
        assert db.execute("SELECT cid FROM directory_path_ancestors").fetchall() == [("fourth",)]


async def test_concurrent_reads_writes_and_invalidations(tmp_path):
    filename = tmp_path / "paths.sqlite3"
    cache = PathCache(filename)
    await cache.put(account="one", paths={"keep": (("keep", "Keep"),)})

    async def churn(i):
        cid = str(i)
        chain = (("shared", "Parent"), (cid, cid))
        await cache.put(account="one", paths={cid: chain})
        assert await cache.get(account="one", cids={cid}) == {cid: chain}
        await cache.invalidate(account="one", cids={cid})

    await asyncio.gather(*(churn(i) for i in range(32)))
    assert await cache.get(account="one", cids={"keep", *(str(i) for i in range(32))}) == {
        "keep": (("keep", "Keep"),)
    }
    with closing(sqlite3.connect(filename)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)


async def test_reinitializes_legacy_preview_schema(tmp_path):
    filename = tmp_path / "paths.sqlite3"
    with closing(sqlite3.connect(filename)) as db, db:
        db.execute("""CREATE TABLE directory_paths (
            account TEXT, cid TEXT, chain TEXT, ancestors TEXT, expires INTEGER
        )""")
        db.execute(
            "INSERT INTO directory_paths VALUES ('one', 'old', '[]', '/old/', ?)",
            (int(time.time()) + TTL,),
        )
    cache = PathCache(filename)
    assert await cache.get(account="one", cids={"old"}) == {}
    await cache.put(account="one", paths={"new": ()})
    assert await cache.get(account="one", cids={"new"}) == {"new": ()}


@pytest.mark.parametrize("entry_id", ["", "..", ".hidden", "x/y", "x\\y"])
def test_rejects_unsafe_plugin_entry_id(tmp_path, entry_id):
    with pytest.raises(ValueError, match="Invalid plugin entry ID"):
        DrivePathCacheService(str(tmp_path)).scoped(SimpleNamespace(entry_id=entry_id))
