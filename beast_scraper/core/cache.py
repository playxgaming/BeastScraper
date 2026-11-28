"""Two-tier cache: in-memory LRU hot cache backed by persistent async SQLite."""

import hashlib
import json
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import aiosqlite


class AsyncSQLiteCache:
    """Fast two-level cache (in-memory LRU + persistent SQLite with TTL)."""

    def __init__(
        self,
        db_path: Path,
        default_ttl: int = 3600,
        max_memory_items: int = 256,
    ) -> None:
        self.db_path = Path(db_path)
        self.default_ttl = default_ttl
        self.max_memory_items = max(0, max_memory_items)
        self._mem: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._conn: aiosqlite.Connection | None = None
        self.memory_hits = 0
        self.sqlite_hits = 0
        self.misses = 0

    async def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA synchronous=NORMAL")
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS response_cache (
                cache_key TEXT PRIMARY KEY,
                namespace TEXT NOT NULL,
                payload TEXT NOT NULL,
                expires_at REAL NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        await self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cache_expires ON response_cache(expires_at)"
        )
        await self._conn.commit()
        await self.prune_expired()

    async def close(self) -> None:
        self._mem.clear()
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @staticmethod
    def make_key(namespace: str, params: dict[str, Any]) -> str:
        raw = json.dumps({"ns": namespace, "p": params}, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _mem_put(self, key: str, expires_at: float, value: Any) -> None:
        if self.max_memory_items <= 0:
            return
        if key in self._mem:
            self._mem.move_to_end(key)
        self._mem[key] = (expires_at, value)
        while len(self._mem) > self.max_memory_items:
            self._mem.popitem(last=False)

    async def get(self, namespace: str, params: dict[str, Any]) -> Any | None:
        key = self.make_key(namespace, params)
        now = time.time()

        # Tier 1: Hot in-memory LRU
        mem_entry = self._mem.get(key)
        if mem_entry is not None:
            expires_at, value = mem_entry
            if expires_at >= now:
                self._mem.move_to_end(key)
                self.memory_hits += 1
                # Return shallow copy if dict so caller mutating `cached=True` doesn't pollute RAM
                return dict(value) if isinstance(value, dict) else value
            self._mem.pop(key, None)

        if self._conn is None:
            self.misses += 1
            return None

        # Tier 2: SQLite
        async with self._conn.execute(
            "SELECT payload, expires_at FROM response_cache WHERE cache_key = ?",
            (key,),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            self.misses += 1
            return None

        payload, expires_at = row
        if expires_at < now:
            await self._conn.execute("DELETE FROM response_cache WHERE cache_key = ?", (key,))
            await self._conn.commit()
            self.misses += 1
            return None

        value = json.loads(payload)
        self._mem_put(key, expires_at, value)
        self.sqlite_hits += 1
        return dict(value) if isinstance(value, dict) else value

    async def set(
        self,
        namespace: str,
        params: dict[str, Any],
        value: Any,
        ttl: int | None = None,
    ) -> None:
        ttl_sec = self.default_ttl if ttl is None else ttl
        if ttl_sec <= 0:
            return
        key = self.make_key(namespace, params)
        now = time.time()
        expires_at = now + ttl_sec
        self._mem_put(key, expires_at, value)

        if self._conn is None:
            return
        payload = json.dumps(value, default=str)
        await self._conn.execute(
            """
            INSERT INTO response_cache (cache_key, namespace, payload, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload = excluded.payload,
                expires_at = excluded.expires_at,
                created_at = excluded.created_at
            """,
            (key, namespace, payload, expires_at, now),
        )
        await self._conn.commit()

    async def prune_expired(self) -> int:
        if self._conn is None:
            return 0
        now = time.time()
        cur = await self._conn.execute("DELETE FROM response_cache WHERE expires_at < ?", (now,))
        await self._conn.commit()
        return cur.rowcount

    async def clear(self, namespace: str | None = None) -> int:
        self._mem.clear()
        if self._conn is None:
            return 0
        if namespace:
            cur = await self._conn.execute(
                "DELETE FROM response_cache WHERE namespace = ?", (namespace,)
            )
        else:
            cur = await self._conn.execute("DELETE FROM response_cache")
        await self._conn.commit()
        return cur.rowcount

    async def stats(self) -> dict[str, int | float]:
        total = 0
        active = 0
        if self._conn is not None:
            now = time.time()
            async with self._conn.execute("SELECT COUNT(*) FROM response_cache") as c1:
                total = (await c1.fetchone())[0]
            async with self._conn.execute(
                "SELECT COUNT(*) FROM response_cache WHERE expires_at >= ?", (now,)
            ) as c2:
                active = (await c2.fetchone())[0]
        total_lookups = self.memory_hits + self.sqlite_hits + self.misses
        hit_rate = round((self.memory_hits + self.sqlite_hits) / total_lookups, 4) if total_lookups else 0.0
        return {
            "entries": total,
            "active_entries": active,
            "memory_entries": len(self._mem),
            "memory_hits": self.memory_hits,
            "sqlite_hits": self.sqlite_hits,
            "misses": self.misses,
            "hit_rate": hit_rate,
        }
