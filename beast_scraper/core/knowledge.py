"""Zero-cost local full-text search index (SQLite FTS5 BM25) for scraped knowledge."""

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import aiosqlite


class KnowledgeStore:
    """Stores and searches scraped web pages, crawled docs, papers, and YouTube transcripts using SQLite FTS5."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._conn: aiosqlite.Connection | None = None

    async def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS knowledge_docs (
                doc_id TEXT PRIMARY KEY,
                source_type TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                content TEXT NOT NULL,
                metadata TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        await self._conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                doc_id UNINDEXED,
                source_type,
                title,
                url,
                content,
                tokenize='porter unicode61'
            )
            """
        )
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @staticmethod
    def make_doc_id(source_type: str, url: str) -> str:
        return hashlib.sha256(f"{source_type}:{url}".encode("utf-8")).hexdigest()[:24]

    async def upsert(
        self,
        *,
        source_type: str,
        title: str,
        url: str,
        content: str,
        metadata: dict[str, Any] | None = None,
        doc_id: str | None = None,
    ) -> str:
        if self._conn is None:
            raise RuntimeError("KnowledgeStore is not initialized.")
        did = doc_id or self.make_doc_id(source_type, url)
        now = time.time()
        meta_json = json.dumps(metadata or {}, default=str)

        await self._conn.execute(
            """
            INSERT INTO knowledge_docs (doc_id, source_type, title, url, content, metadata, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id) DO UPDATE SET
                source_type = excluded.source_type,
                title = excluded.title,
                url = excluded.url,
                content = excluded.content,
                metadata = excluded.metadata,
                updated_at = excluded.updated_at
            """,
            (did, source_type, title, url, content, meta_json, now),
        )
        await self._conn.execute("DELETE FROM knowledge_fts WHERE doc_id = ?", (did,))
        await self._conn.execute(
            "INSERT INTO knowledge_fts (doc_id, source_type, title, url, content) VALUES (?, ?, ?, ?, ?)",
            (did, source_type, title, url, content),
        )
        await self._conn.commit()
        return did

    async def query(
        self,
        q: str,
        *,
        source_type: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        if self._conn is None:
            return []
        # Escape raw punctuation so user queries don't trigger FTS5 syntax errors
        tokens = [tok for tok in q.replace('"', " ").split() if tok]
        if not tokens:
            return []
        fts_query = " OR ".join(f'"{t}"' for t in tokens)

        sql = """
            SELECT
                d.doc_id,
                d.source_type,
                d.title,
                d.url,
                d.metadata,
                d.updated_at,
                snippet(knowledge_fts, 4, '[', ']', '...', 24) AS snippet,
                bm25(knowledge_fts) AS rank
            FROM knowledge_fts
            JOIN knowledge_docs d ON d.doc_id = knowledge_fts.doc_id
            WHERE knowledge_fts MATCH ?
        """
        args: list[Any] = [fts_query]
        if source_type:
            sql += " AND d.source_type = ?"
            args.append(source_type)
        sql += " ORDER BY rank LIMIT ?"
        args.append(limit)

        async with self._conn.execute(sql, args) as cursor:
            rows = await cursor.fetchall()

        return [
            {
                "doc_id": r[0],
                "source_type": r[1],
                "title": r[2],
                "url": r[3],
                "metadata": json.loads(r[4]),
                "updated_at": r[5],
                "snippet": r[6],
                "score": round(-float(r[7]), 4),
            }
            for r in rows
        ]

    async def get_doc(self, doc_id: str) -> dict[str, Any] | None:
        if self._conn is None:
            return None
        async with self._conn.execute(
            "SELECT doc_id, source_type, title, url, content, metadata, updated_at FROM knowledge_docs WHERE doc_id = ?",
            (doc_id,),
        ) as cursor:
            r = await cursor.fetchone()
        if not r:
            return None
        return {
            "doc_id": r[0],
            "source_type": r[1],
            "title": r[2],
            "url": r[3],
            "content": r[4],
            "metadata": json.loads(r[5]),
            "updated_at": r[6],
        }

    async def stats(self) -> dict[str, Any]:
        if self._conn is None:
            return {"total_docs": 0, "by_type": {}}
        async with self._conn.execute(
            "SELECT source_type, COUNT(*) FROM knowledge_docs GROUP BY source_type"
        ) as cursor:
            rows = await cursor.fetchall()
        by_type = {r[0]: r[1] for r in rows}
        return {"total_docs": sum(by_type.values()), "by_type": by_type}

    async def clear(self) -> int:
        if self._conn is None:
            return 0
        cur = await self._conn.execute("DELETE FROM knowledge_docs")
        await self._conn.execute("DELETE FROM knowledge_fts")
        await self._conn.commit()
        return cur.rowcount
