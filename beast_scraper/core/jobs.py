"""Async background job queue backed by SQLite with optional webhook delivery."""

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import aiosqlite
import httpx


class JobManager:
    """Runs heavy crawl/paper/batch tasks asynchronously and persists results in SQLite."""

    def __init__(self, db_path: Path, max_concurrency: int = 2) -> None:
        self.db_path = Path(db_path)
        self._conn: aiosqlite.Connection | None = None
        self._sem = asyncio.Semaphore(max_concurrency)
        self._tasks: set[asyncio.Task[Any]] = set()

    async def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                job_type TEXT NOT NULL,
                status TEXT NOT NULL,
                payload TEXT NOT NULL,
                result TEXT,
                error TEXT,
                webhook_url TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        await self._conn.commit()

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def submit(
        self,
        job_type: str,
        payload: dict[str, Any],
        runner: Callable[[], Awaitable[Any]],
        webhook_url: str | None = None,
    ) -> dict[str, Any]:
        if self._conn is None:
            raise RuntimeError("JobManager is not initialized.")
        job_id = uuid.uuid4().hex[:16]
        now = time.time()
        await self._conn.execute(
            """
            INSERT INTO jobs (job_id, job_type, status, payload, webhook_url, created_at, updated_at)
            VALUES (?, ?, 'queued', ?, ?, ?, ?)
            """,
            (job_id, job_type, json.dumps(payload, default=str), webhook_url, now, now),
        )
        await self._conn.commit()

        task = asyncio.create_task(self._execute(job_id, job_type, runner, webhook_url))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return {"job_id": job_id, "job_type": job_type, "status": "queued", "created_at": now}

    async def _execute(
        self,
        job_id: str,
        job_type: str,
        runner: Callable[[], Awaitable[Any]],
        webhook_url: str | None,
    ) -> None:
        async with self._sem:
            await self._update_status(job_id, "running")
            final_payload: dict[str, Any]
            try:
                result = await runner()
                await self._update_status(job_id, "completed", result=result)
                final_payload = {"job_id": job_id, "job_type": job_type, "status": "completed", "result": result}
            except Exception as exc:
                await self._update_status(job_id, "failed", error=str(exc))
                final_payload = {"job_id": job_id, "job_type": job_type, "status": "failed", "error": str(exc)}

            if webhook_url:
                try:
                    async with httpx.AsyncClient(timeout=10.0) as client:
                        await client.post(webhook_url, json=final_payload)
                except Exception:
                    pass

    async def _update_status(
        self,
        job_id: str,
        status: str,
        result: Any = None,
        error: str | None = None,
    ) -> None:
        if self._conn is None:
            return
        await self._conn.execute(
            """
            UPDATE jobs SET status = ?, result = ?, error = ?, updated_at = ?
            WHERE job_id = ?
            """,
            (
                status,
                json.dumps(result, default=str) if result is not None else None,
                error,
                time.time(),
                job_id,
            ),
        )
        await self._conn.commit()

    async def get(self, job_id: str) -> dict[str, Any] | None:
        if self._conn is None:
            return None
        async with self._conn.execute(
            "SELECT job_id, job_type, status, payload, result, error, created_at, updated_at FROM jobs WHERE job_id = ?",
            (job_id,),
        ) as cursor:
            r = await cursor.fetchone()
        if not r:
            return None
        return {
            "job_id": r[0],
            "job_type": r[1],
            "status": r[2],
            "payload": json.loads(r[3]),
            "result": json.loads(r[4]) if r[4] else None,
            "error": r[5],
            "created_at": r[6],
            "updated_at": r[7],
        }

    async def list_recent(self, limit: int = 25) -> list[dict[str, Any]]:
        if self._conn is None:
            return []
        async with self._conn.execute(
            "SELECT job_id, job_type, status, error, created_at, updated_at FROM jobs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            {
                "job_id": r[0],
                "job_type": r[1],
                "status": r[2],
                "error": r[3],
                "created_at": r[4],
                "updated_at": r[5],
            }
            for r in rows
        ]
