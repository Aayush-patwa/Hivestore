"""SQLite metadata store: users, files, content-addressed chunks and where their replicas live.

All access goes through one lock + one connection. That is plenty for a single coordinator and
keeps the code easy to reason about; swapping in Postgres means re-implementing this class only.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    pw_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    seq INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    size INTEGER NOT NULL,
    n INTEGER NOT NULL,
    w INTEGER NOT NULL,
    chunk_size INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    hash TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    refcount INTEGER NOT NULL,
    n INTEGER NOT NULL,
    tier TEXT NOT NULL DEFAULT 'hot',
    last_access REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS file_chunks (
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    hash TEXT NOT NULL REFERENCES chunks(hash),
    PRIMARY KEY (file_id, idx)
);
CREATE TABLE IF NOT EXISTS replicas (
    hash TEXT NOT NULL,
    node_id TEXT NOT NULL,
    PRIMARY KEY (hash, node_id)
);
CREATE INDEX IF NOT EXISTS idx_replicas_node ON replicas(node_id);
CREATE INDEX IF NOT EXISTS idx_file_chunks_hash ON file_chunks(hash);
"""


class UploadConflict(Exception):
    """A chunk we planned to reuse (dedup) disappeared before the upload committed."""


@dataclass
class ChunkInfo:
    hash: str
    size: int
    n: int
    replicas: list[str] = field(default_factory=list)
    deduped: bool = False
    tier: str = "hot"


class Database:
    def __init__(self, path: str, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _all(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def _one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    def _exec(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            return self._conn.execute(sql, params).rowcount

    # ---- users ------------------------------------------------------------------------
    def create_user(self, username: str, pw_hash: str, is_admin: bool) -> int:
        with self._lock:
            try:
                cur = self._conn.execute(
                    "INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES (?,?,?,?)",
                    (username, pw_hash, int(is_admin), self._clock()),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("username already taken") from exc
            return int(cur.lastrowid or 0)

    def user_by_name(self, username: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM users WHERE username=?", (username,))

    def user_by_id(self, user_id: int) -> dict[str, Any] | None:
        return self._one("SELECT * FROM users WHERE id=?", (user_id,))

    def user_count(self) -> int:
        return int((self._one("SELECT COUNT(*) c FROM users") or {"c": 0})["c"])

    # ---- cluster membership -----------------------------------------------------------
    def add_member(self, node_id: str, url: str) -> None:
        with self._lock:
            seq = int((self._one("SELECT COALESCE(MAX(seq),-1)+1 s FROM members") or {"s": 0})["s"])
            self._conn.execute(
                "INSERT INTO members(id,url,seq) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET url=excluded.url",
                (node_id, url, seq),
            )

    def members(self) -> list[dict[str, Any]]:
        return self._all("SELECT id, url, seq FROM members ORDER BY seq")

    # ---- files ------------------------------------------------------------------------
    def commit_upload(self, owner_id: int, name: str, n: int, w: int, chunk_size: int, chunks: list[ChunkInfo]) -> int:
        """Atomically record a finished upload. Nothing is visible until this succeeds."""
        now = self._clock()
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                size = sum(c.size for c in chunks)
                cur = self._conn.execute(
                    "INSERT INTO files(owner_id,name,size,n,w,chunk_size,created_at) VALUES (?,?,?,?,?,?,?)",
                    (owner_id, name, size, n, w, chunk_size, now),
                )
                file_id = int(cur.lastrowid or 0)
                for idx, c in enumerate(chunks):
                    updated = self._conn.execute(
                        "UPDATE chunks SET refcount=refcount+1, n=MAX(n,?), last_access=? WHERE hash=?",
                        (c.n, now, c.hash),
                    ).rowcount
                    if updated == 0:
                        if c.deduped:
                            raise UploadConflict(c.hash)
                        self._conn.execute(
                            "INSERT INTO chunks(hash,size,refcount,n,tier,last_access,created_at) "
                            "VALUES (?,?,?,?,?,?,?)",
                            (c.hash, c.size, 1, c.n, c.tier, now, now),
                        )
                    self._conn.execute(
                        "INSERT INTO file_chunks(file_id,idx,hash) VALUES (?,?,?)", (file_id, idx, c.hash)
                    )
                    for node in c.replicas:
                        self._conn.execute("INSERT OR IGNORE INTO replicas(hash,node_id) VALUES (?,?)", (c.hash, node))
                self._conn.execute("COMMIT")
                return file_id
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def get_file(self, file_id: int, owner_id: int | None = None) -> dict[str, Any] | None:
        if owner_id is None:
            return self._one("SELECT * FROM files WHERE id=?", (file_id,))
        return self._one("SELECT * FROM files WHERE id=? AND owner_id=?", (file_id, owner_id))

    def list_files(self, owner_id: int | None = None) -> list[dict[str, Any]]:
        base = (
            "SELECT f.*, (SELECT COUNT(*) FROM file_chunks fc WHERE fc.file_id=f.id) AS chunks, "
            "u.username AS owner FROM files f JOIN users u ON u.id=f.owner_id"
        )
        if owner_id is None:
            return self._all(base + " ORDER BY f.id DESC")
        return self._all(base + " WHERE f.owner_id=? ORDER BY f.id DESC", (owner_id,))

    def file_chunks(self, file_id: int) -> list[dict[str, Any]]:
        return self._all(
            "SELECT fc.idx, fc.hash, c.size, c.tier, c.n FROM file_chunks fc JOIN chunks c ON c.hash=fc.hash "
            "WHERE fc.file_id=? ORDER BY fc.idx",
            (file_id,),
        )

    def delete_file(self, file_id: int) -> None:
        now = self._clock()
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                self._conn.execute(
                    "UPDATE chunks SET refcount=refcount-1, last_access=? WHERE hash IN "
                    "(SELECT hash FROM file_chunks WHERE file_id=?)",
                    (now, file_id),
                )
                self._conn.execute("DELETE FROM file_chunks WHERE file_id=?", (file_id,))
                self._conn.execute("DELETE FROM files WHERE id=?", (file_id,))
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    # ---- chunks & replicas ------------------------------------------------------------
    def get_chunk(self, chunk_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM chunks WHERE hash=?", (chunk_id,))

    def touch_chunk(self, chunk_id: str) -> None:
        self._exec("UPDATE chunks SET last_access=? WHERE hash=?", (self._clock(), chunk_id))

    def set_tier(self, chunk_id: str, tier: str) -> None:
        self._exec("UPDATE chunks SET tier=?, last_access=? WHERE hash=?", (tier, self._clock(), chunk_id))

    def hot_chunks(self, file_id: int | None = None) -> list[dict[str, Any]]:
        if file_id is None:
            return self._all("SELECT * FROM chunks WHERE tier='hot' AND refcount>0")
        return self._all(
            "SELECT c.* FROM chunks c WHERE c.tier='hot' AND c.refcount>0 AND c.hash IN "
            "(SELECT hash FROM file_chunks WHERE file_id=?)",
            (file_id,),
        )

    def live_chunks(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM chunks WHERE refcount>0")

    def pop_dead_chunks(self, older_than: float) -> list[dict[str, Any]]:
        """Remove unreferenced chunk rows (and their replica rows); returns what was removed."""
        with self._lock:
            dead = self._all("SELECT * FROM chunks WHERE refcount<=0 AND last_access<=?", (older_than,))
            for c in dead:
                c["replicas"] = [
                    r["node_id"] for r in self._all("SELECT node_id FROM replicas WHERE hash=?", (c["hash"],))
                ]
                self._conn.execute("DELETE FROM replicas WHERE hash=?", (c["hash"],))
                self._conn.execute("DELETE FROM chunks WHERE hash=?", (c["hash"],))
            return dead

    def replicas_of(self, chunk_id: str) -> list[str]:
        return [r["node_id"] for r in self._all("SELECT node_id FROM replicas WHERE hash=?", (chunk_id,))]

    def all_replicas(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for r in self._all("SELECT hash, node_id FROM replicas"):
            out.setdefault(r["hash"], []).append(r["node_id"])
        return out

    def replicas_on(self, node_id: str) -> list[str]:
        return [r["hash"] for r in self._all("SELECT hash FROM replicas WHERE node_id=?", (node_id,))]

    def add_replica(self, chunk_id: str, node_id: str) -> None:
        self._exec("INSERT OR IGNORE INTO replicas(hash,node_id) VALUES (?,?)", (chunk_id, node_id))

    def remove_replica(self, chunk_id: str, node_id: str) -> None:
        self._exec("DELETE FROM replicas WHERE hash=? AND node_id=?", (chunk_id, node_id))

    def clear_replicas(self, chunk_id: str) -> None:
        self._exec("DELETE FROM replicas WHERE hash=?", (chunk_id,))

    # ---- aggregates -------------------------------------------------------------------
    def totals(self) -> dict[str, int]:
        logical = self._one("SELECT COALESCE(SUM(size),0) s, COUNT(*) c FROM files") or {"s": 0, "c": 0}
        unique = self._one("SELECT COALESCE(SUM(size),0) s, COUNT(*) c FROM chunks WHERE refcount>0") or {
            "s": 0,
            "c": 0,
        }
        return {
            "files": int(logical["c"]),
            "logical_bytes": int(logical["s"]),
            "unique_chunks": int(unique["c"]),
            "unique_bytes": int(unique["s"]),
        }
