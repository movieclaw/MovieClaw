# SPDX-License-Identifier: GPL-3.0-or-later
"""Account-scoped directory paths, including the ancestor IDs needed for invalidation."""

import asyncio
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from movieclaw_sdk.drives import DirectoryChain

TTL = 6 * 3600
MAX_ROWS = 200_000


class PathCache:
    def __init__(self, filename: Path) -> None:
        self.filename = filename

    @contextmanager
    def _transaction(self):
        self.filename.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.filename)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS directory_paths (
                    account TEXT NOT NULL, cid TEXT NOT NULL,
                    chain TEXT NOT NULL, ancestors TEXT NOT NULL, expires INTEGER NOT NULL,
                    PRIMARY KEY (account, cid)
                )
            """)
            db.execute(
                "CREATE INDEX IF NOT EXISTS directory_paths_expires ON directory_paths(expires)"
            )
            yield db

    def _get(self, account: str, cids: set[str]) -> dict[str, DirectoryChain]:
        if not cids:
            return {}
        with self._transaction() as db:
            rows = db.execute(
                """SELECT cid, chain FROM directory_paths
                   WHERE account = ? AND expires > ? AND cid IN (SELECT value FROM json_each(?))""",
                (account, time.time(), json.dumps(list(cids))),
            )
            return {cid: tuple(map(tuple, json.loads(chain))) for cid, chain in rows}

    def _put(self, account: str, paths: dict[str, DirectoryChain]) -> None:
        if not paths:
            return
        now = int(time.time())
        with self._transaction() as db:
            db.execute("DELETE FROM directory_paths WHERE expires <= ?", (now,))
            db.executemany(
                "INSERT OR REPLACE INTO directory_paths VALUES (?, ?, ?, ?, ?)",
                (
                    (
                        account,
                        cid,
                        json.dumps(chain),
                        "/" + "/".join(node for node, _ in chain) + "/",
                        now + TTL,
                    )
                    for cid, chain in paths.items()
                ),
            )
            count = db.execute("SELECT count(*) FROM directory_paths").fetchone()[0]
            excess = count - MAX_ROWS
            if excess > 0:
                db.execute(
                    """DELETE FROM directory_paths WHERE rowid IN (
                           SELECT rowid FROM directory_paths ORDER BY expires, rowid LIMIT ?
                       )""",
                    (excess,),
                )

    def _invalidate(self, account: str, cids: set[str]) -> None:
        if not cids:
            return
        with self._transaction() as db:
            db.execute(
                """DELETE FROM directory_paths WHERE account = ? AND EXISTS (
                       SELECT 1 FROM json_each(?) AS changed
                       WHERE instr(directory_paths.ancestors, '/' || changed.value || '/') > 0
                   )""",
                (account, json.dumps(list(cids))),
            )

    async def get(self, *, account: str, cids: set[str]) -> dict[str, DirectoryChain]:
        return await asyncio.to_thread(self._get, account, cids)

    async def put(self, *, account: str, paths: dict[str, DirectoryChain]) -> None:
        await asyncio.to_thread(self._put, account, paths)

    async def invalidate(self, *, account: str, cids: set[str]) -> None:
        await asyncio.to_thread(self._invalidate, account, cids)


class DrivePathCacheService:
    def __init__(self, data_dir: str) -> None:
        self.data_dir = Path(data_dir).resolve()

    def scoped(self, ctx) -> PathCache:
        directory = self.data_dir / "plugins" / "data" / ctx.entry_id
        return PathCache(directory / "directory-paths.sqlite3")
