# SPDX-License-Identifier: GPL-3.0-or-later
"""Account-scoped directory paths, including the ancestor IDs needed for invalidation."""

import asyncio
import json
import logging
import shutil
import sqlite3
import threading
import time
from contextlib import closing, contextmanager, suppress
from pathlib import Path

from movieclaw_sdk.drives import DirectoryChain

logger = logging.getLogger(__name__)

TTL = 6 * 3600
MAX_ROWS = 200_000


class PathCache:
    def __init__(self, filename: Path) -> None:
        self.filename = filename
        self._lock = threading.Lock()
        self._initialized = False
        self._disabled = False

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(self.filename, timeout=5.0)) as db, db:
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def _initialize(self, *, create: bool) -> bool:
        if self._initialized:
            return True
        if not create and not self.filename.is_file():
            return False
        with self._lock:
            if self._initialized:
                return True
            self.filename.parent.mkdir(parents=True, exist_ok=True)
            with self._connection() as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("BEGIN IMMEDIATE")
                columns = {row[1] for row in db.execute("PRAGMA table_info(directory_paths)")}
                if "ancestors" in columns:
                    # Cache records from the preview delimiter format are disposable.
                    db.execute("DROP TABLE directory_paths")
                db.execute("""
                    CREATE TABLE IF NOT EXISTS directory_paths (
                        account TEXT NOT NULL, cid TEXT NOT NULL,
                        chain TEXT NOT NULL, expires INTEGER NOT NULL,
                        PRIMARY KEY (account, cid)
                    )
                """)
                db.execute("""
                    CREATE INDEX IF NOT EXISTS directory_paths_expires ON directory_paths(expires)
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS directory_path_ancestors (
                        account TEXT NOT NULL, ancestor TEXT NOT NULL, cid TEXT NOT NULL,
                        PRIMARY KEY (account, ancestor, cid),
                        FOREIGN KEY (account, cid)
                            REFERENCES directory_paths(account, cid) ON DELETE CASCADE
                    ) WITHOUT ROWID
                """)
                db.execute("""
                    CREATE INDEX IF NOT EXISTS directory_path_ancestors_cid
                        ON directory_path_ancestors(account, cid)
                """)
            self._initialized = True
            return True

    def _get(self, account: str, cids: set[str]) -> dict[str, DirectoryChain]:
        cids = cids - {""}
        if not cids or not self._initialize(create=False):
            return {}
        with self._connection() as db:
            rows = db.execute(
                """SELECT cid, chain FROM directory_paths
                   WHERE account = ? AND expires > ? AND cid IN (SELECT value FROM json_each(?))""",
                (account, time.time(), json.dumps(list(cids))),
            )
            return {cid: tuple(map(tuple, json.loads(chain))) for cid, chain in rows}

    def _put(self, account: str, paths: dict[str, DirectoryChain]) -> None:
        paths = {cid: chain for cid, chain in paths.items() if cid}
        if not paths:
            return
        self._initialize(create=True)
        with self._lock, self._connection() as db:
            now = int(time.time())
            db.execute("DELETE FROM directory_paths WHERE expires <= ?", (now,))
            db.executemany(
                """INSERT OR REPLACE INTO directory_paths(account, cid, chain, expires)
                   VALUES (?, ?, ?, ?)""",
                ((account, cid, json.dumps(chain), now + TTL) for cid, chain in paths.items()),
            )
            db.executemany(
                "INSERT INTO directory_path_ancestors(account, ancestor, cid) VALUES (?, ?, ?)",
                (
                    (account, ancestor, cid)
                    for cid, chain in paths.items()
                    for ancestor in ({cid} | {node for node, _ in chain if node})
                ),
            )
            excess = db.execute("SELECT count(*) FROM directory_paths").fetchone()[0] - MAX_ROWS
            if excess > 0:
                db.execute(
                    """DELETE FROM directory_paths WHERE rowid IN (
                           SELECT rowid FROM directory_paths ORDER BY expires, rowid LIMIT ?
                       )""",
                    (excess,),
                )

    def _invalidate(self, account: str, cids: set[str]) -> None:
        cids = cids - {""}
        if not cids or not self._initialize(create=False):
            return
        with self._lock, self._connection() as db:
            db.execute(
                """DELETE FROM directory_paths WHERE account = ? AND cid IN (
                       SELECT cid FROM directory_path_ancestors WHERE account = ?
                         AND ancestor IN (SELECT value FROM json_each(?))
                   )""",
                (account, account, json.dumps(list(cids))),
            )

    @contextmanager
    def _available(self):
        try:
            yield not self._disabled
        except (OSError, sqlite3.Error) as exc:
            with self._lock:
                if not self._disabled:
                    logger.warning("Disabling drive path cache at %s: %s", self.filename, exc)
                    self._disabled = True

    async def get(self, *, account: str, cids: set[str]) -> dict[str, DirectoryChain]:
        with self._available() as enabled:
            if enabled:
                return await asyncio.to_thread(self._get, account, cids)
        return {}

    async def put(self, *, account: str, paths: dict[str, DirectoryChain]) -> None:
        with self._available() as enabled:
            if enabled:
                await asyncio.to_thread(self._put, account, paths)

    async def invalidate(self, *, account: str, cids: set[str]) -> None:
        with self._available() as enabled:
            if enabled:
                await asyncio.to_thread(self._invalidate, account, cids)


class DrivePathCacheService:
    def __init__(self, data_dir: str) -> None:
        self.data_dir = Path(data_dir).absolute()

    def _plugin_directory(self, entry_id: str) -> Path:
        if not entry_id or "/" in entry_id or "\\" in entry_id or entry_id.startswith("."):
            raise ValueError(f"Invalid plugin entry ID: {entry_id!r}")
        return self.data_dir / "plugins" / "data" / entry_id

    def scoped(self, ctx) -> PathCache:
        directory = self._plugin_directory(ctx.entry_id)
        return PathCache(directory / "drive-path-cache" / "directory-paths.sqlite3")

    async def purge(self, entry_id: str) -> None:
        directory = self._plugin_directory(entry_id)
        await asyncio.to_thread(self._purge, directory)

    def _purge(self, directory: Path) -> None:
        if not directory.is_dir():
            return
        cache = directory / "drive-path-cache"
        if cache.is_symlink() or cache.is_file():
            cache.unlink(missing_ok=True)
        else:
            with suppress(FileNotFoundError):
                shutil.rmtree(cache)
        # Preview builds placed the database directly in the plugin data directory.
        for suffix in ("", "-shm", "-wal", "-journal"):
            (directory / f"directory-paths.sqlite3{suffix}").unlink(missing_ok=True)
