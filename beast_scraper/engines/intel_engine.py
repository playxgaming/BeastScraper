"""Free public intelligence APIs (GitHub, Hacker News, Wikipedia, Open Library) and multi-source Deep Research synthesizer."""

import asyncio
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from beast_scraper.core.knowledge import KnowledgeStore
from beast_scraper.engines.papers_engine import PapersEngine
from beast_scraper.engines.search_engine import SearchEngine
from beast_scraper.engines.web_engine import WebScraperEngine
from beast_scraper.engines.youtube_engine import YouTubeEngine
from beast_scraper.schemas import DeepResearchRequest, ScrapeRequest


class IntelEngine:
    """Queries official free public APIs and synthesizes multi-source deep research briefings."""

    def __init__(
        self,
        *,
        web_engine: WebScraperEngine,
        search_engine: SearchEngine,
        papers_engine: PapersEngine,
        youtube_engine: YouTubeEngine,
        knowledge_store: KnowledgeStore,
        github_token: str = "",
    ) -> None:
        self.web = web_engine
        self.search = search_engine
        self.papers = papers_engine
        self.youtube = youtube_engine
        self.knowledge = knowledge_store
        self.github_token = github_token.strip()
        self._client: httpx.AsyncClient | None = None

    async def init(self) -> None:
        headers = {"User-Agent": "BeastScraper/0.3 (https://localhost)"}
        self._client = httpx.AsyncClient(
            timeout=20.0,
            follow_redirects=True,
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
            headers=headers,
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _get_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._client is not None:
            return self._client, False
        return (
            httpx.AsyncClient(
                timeout=20.0,
                follow_redirects=True,
                headers={"User-Agent": "BeastScraper/0.3"},
            ),
            True,
        )

    async def github(self, query_or_repo: str, limit: int = 10) -> dict[str, Any]:
        """Fetch GitHub repository metadata + releases, or search repositories."""
        raw = query_or_repo.strip()
        if raw.startswith(("http://", "https://")):
            parts = [p for p in urlparse(raw).path.strip("/").split("/") if p]
            if len(parts) >= 2:
                raw = f"{parts[0]}/{parts[1]}"

        headers = {"Accept": "application/vnd.github+json"}
        if self.github_token:
            headers["Authorization"] = f"Bearer {self.github_token}"

        client, should_close = self._get_client()
        try:
            if "/" in raw and " " not in raw:
                repo_resp, rel_resp = await asyncio.gather(
                    client.get(f"https://api.github.com/repos/{raw}", headers=headers),
                    client.get(
                        f"https://api.github.com/repos/{raw}/releases",
                        params={"per_page": 3},
                        headers=headers,
                    ),
                )
                repo_resp.raise_for_status()
                r = repo_resp.json()
                releases = rel_resp.json() if rel_resp.status_code == 200 else []
                return {
                    "mode": "repo",
                    "full_name": r.get("full_name"),
                    "description": r.get("description"),
                    "url": r.get("html_url"),
                    "stars": r.get("stargazers_count"),
                    "forks": r.get("forks_count"),
                    "open_issues": r.get("open_issues_count"),
                    "language": r.get("language"),
                    "license": (r.get("license") or {}).get("spdx_id"),
                    "topics": r.get("topics") or [],
                    "updated_at": r.get("updated_at"),
                    "latest_releases": [
                        {
                            "tag": rel.get("tag_name"),
                            "name": rel.get("name"),
                            "published_at": rel.get("published_at"),
                        }
                        for rel in releases[:3]
                    ],
                }

            resp = await client.get(
                "https://api.github.com/search/repositories",
                params={"q": raw, "sort": "stars", "order": "desc", "per_page": limit},
                headers=headers,
            )
            resp.raise_for_status()
            items = resp.json().get("items", [])
            return {
                "mode": "search",
                "query": raw,
                "count": len(items),
                "repositories": [
                    {
                        "full_name": it.get("full_name"),
                        "description": it.get("description"),
                        "url": it.get("html_url"),
                        "stars": it.get("stargazers_count"),
                        "forks": it.get("forks_count"),
                        "language": it.get("language"),
                        "topics": (it.get("topics") or [])[:6],
                    }
                    for it in items
                ],
            }
        finally:
            if should_close:
                await client.aclose()

    async def hackernews(
        self, mode: str = "top", query: str | None = None, limit: int = 15
    ) -> dict[str, Any]:
        """Query Hacker News via Algolia search or Firebase REST API."""
        client, should_close = self._get_client()
        try:
            if query:
                resp = await client.get(
                    "https://hn.algolia.com/api/v1/search",
                    params={"query": query, "tags": "story", "hitsPerPage": limit},
                )
                resp.raise_for_status()
                hits = resp.json().get("hits", [])
                return {
                    "mode": "search",
                    "query": query,
                    "count": len(hits),
                    "stories": [
                        {
                            "id": h.get("objectID"),
                            "title": h.get("title"),
                            "url": h.get("url")
                            or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                            "points": h.get("points"),
                            "comments": h.get("num_comments"),
                            "author": h.get("author"),
                            "created_at": h.get("created_at"),
                        }
                        for h in hits
                    ],
                }

            feed_map = {
                "top": "topstories",
                "new": "newstories",
                "best": "beststories",
                "ask": "askstories",
                "show": "showstories",
            }
            feed = feed_map.get(mode, "topstories")
            ids_resp = await client.get(f"https://hacker-news.firebaseio.com/v0/{feed}.json")
            ids_resp.raise_for_status()
            ids = (ids_resp.json() or [])[:limit]
            items = await asyncio.gather(
                *(
                    client.get(f"https://hacker-news.firebaseio.com/v0/item/{sid}.json")
                    for sid in ids
                ),
                return_exceptions=True,
            )
            stories = []
            for resp in items:
                if isinstance(resp, Exception) or resp.status_code != 200:
                    continue
                d = resp.json() or {}
                stories.append(
                    {
                        "id": d.get("id"),
                        "title": d.get("title"),
                        "url": d.get("url")
                        or f"https://news.ycombinator.com/item?id={d.get('id')}",
                        "points": d.get("score"),
                        "comments": d.get("descendants"),
                        "author": d.get("by"),
                    }
                )
            return {"mode": mode, "count": len(stories), "stories": stories}
        finally:
            if should_close:
                await client.aclose()

    async def wikipedia(self, topic: str) -> dict[str, Any]:
        """Fetch clean Wikipedia summary (with opensearch and MediaWiki Action API fallbacks)."""
        client, should_close = self._get_client()
        wiki_headers = {
            "User-Agent": "BeastScraper/0.3 (https://github.com/local/beast-scraper; contact@example.org)",
            "Accept": "application/json",
        }
        try:
            slug = quote(topic.strip().replace(" ", "_"))
            resp = await client.get(
                f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}",
                headers=wiki_headers,
            )
            if resp.status_code == 404:
                search_r = await client.get(
                    "https://en.wikipedia.org/w/api.php",
                    params={
                        "action": "opensearch",
                        "search": topic,
                        "limit": 1,
                        "namespace": 0,
                        "format": "json",
                    },
                    headers=wiki_headers,
                )
                search_r.raise_for_status()
                arr = search_r.json()
                if len(arr) >= 2 and arr[1]:
                    slug = quote(arr[1][0].replace(" ", "_"))
                    resp = await client.get(
                        f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}",
                        headers=wiki_headers,
                    )

            if resp.status_code == 200:
                d = resp.json()
                return {
                    "title": d.get("title"),
                    "description": d.get("description"),
                    "extract": d.get("extract"),
                    "url": ((d.get("content_urls") or {}).get("desktop") or {}).get("page"),
                    "thumbnail": (d.get("thumbnail") or {}).get("source"),
                }

            # Fallback to MediaWiki Action API if REST v1 is rate-limited
            action_r = await client.get(
                "https://en.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "prop": "extracts|pageimages|info",
                    "inprop": "url",
                    "exintro": 1,
                    "explaintext": 1,
                    "redirects": 1,
                    "titles": topic.strip(),
                    "format": "json",
                },
                headers=wiki_headers,
            )
            action_r.raise_for_status()
            pages = (action_r.json().get("query") or {}).get("pages") or {}
            page = next(iter(pages.values()), {})
            return {
                "title": page.get("title"),
                "description": None,
                "extract": page.get("extract"),
                "url": page.get("fullurl"),
                "thumbnail": (page.get("thumbnail") or {}).get("source"),
            }
        finally:
            if should_close:
                await client.aclose()

    async def books(self, query: str, limit: int = 10) -> dict[str, Any]:
        """Search books via Open Library API."""
        client, should_close = self._get_client()
        try:
            resp = await client.get(
                "https://openlibrary.org/search.json",
                params={"q": query, "limit": limit},
            )
            resp.raise_for_status()
            docs = resp.json().get("docs", [])
            return {
                "query": query,
                "count": len(docs),
                "books": [
                    {
                        "title": b.get("title"),
                        "authors": b.get("author_name") or [],
                        "first_publish_year": b.get("first_publish_year"),
                        "isbn": (b.get("isbn") or [None])[0],
                        "edition_count": b.get("edition_count"),
                        "url": f"https://openlibrary.org{b['key']}" if b.get("key") else None,
                    }
                    for b in docs
                ],
            }
        finally:
            if should_close:
                await client.aclose()

    async def deep_research(self, req: DeepResearchRequest) -> dict[str, Any]:
        """Run multi-source deep research across Web, Academic Papers, and YouTube in parallel."""
        web_search_task = self.search.search(query=req.topic, max_results=req.web_results)
        papers_task = (
            self.papers.search(query=req.topic, limit=req.paper_limit)
            if req.paper_limit > 0
            else asyncio.sleep(0, result=None)
        )
        yt_task = (
            self.youtube.search(query=req.topic, limit=req.youtube_limit)
            if req.youtube_limit > 0
            else asyncio.sleep(0, result=None)
        )

        search_res, papers_res, yt_res = await asyncio.gather(
            web_search_task, papers_task, yt_task, return_exceptions=True
        )

        web_hits = (
            search_res.get("organic_results", [])
            if not isinstance(search_res, Exception)
            else []
        )

        # Concurrently scrape top N web pages into clean Markdown
        sem = asyncio.Semaphore(4)

        async def _scrape_hit(hit: dict[str, Any]) -> dict[str, Any]:
            async with sem:
                try:
                    scraped = await self.web.scrape(
                        ScrapeRequest(url=hit["link"], format="markdown")
                    )
                    content = str(scraped.get("content") or "")
                    if req.auto_index and content:
                        await self.knowledge.upsert(
                            source_type="web",
                            title=scraped.get("title") or hit.get("title") or hit["link"],
                            url=scraped.get("final_url") or hit["link"],
                            content=content,
                        )
                    return {
                        "url": hit["link"],
                        "title": scraped.get("title") or hit.get("title"),
                        "snippet": hit.get("snippet"),
                        "markdown": content[:4000],
                    }
                except Exception as exc:
                    return {
                        "url": hit.get("link"),
                        "title": hit.get("title"),
                        "snippet": hit.get("snippet"),
                        "error": str(exc),
                    }

        scraped_pages = await asyncio.gather(
            *(_scrape_hit(h) for h in web_hits[: req.scrape_top] if h.get("link"))
        )

        # Fetch YouTube transcripts for top matches if requested
        yt_videos = yt_res.get("videos", []) if not isinstance(yt_res, Exception) and yt_res else []
        if req.include_transcripts and yt_videos:
            async def _enrich_yt(v: dict[str, Any]) -> dict[str, Any]:
                try:
                    tr = await self.youtube.transcript(v["id"], fmt="text")
                    v_out = {**v, "transcript_excerpt": (tr.get("text") or "")[:2000]}
                    if req.auto_index and tr.get("text"):
                        await self.knowledge.upsert(
                            source_type="youtube",
                            title=v.get("title") or v["id"],
                            url=v.get("url") or "",
                            content=tr["text"],
                        )
                    return v_out
                except Exception:
                    return v

            yt_videos = await asyncio.gather(*(_enrich_yt(v) for v in yt_videos))

        papers = papers_res.get("papers", []) if not isinstance(papers_res, Exception) and papers_res else []

        # Build unified Markdown briefing
        md_lines = [f"# Deep Research Briefing: {req.topic}", ""]
        if scraped_pages:
            md_lines.append("## Web Sources")
            for p in scraped_pages:
                md_lines.append(f"### [{p.get('title') or p.get('url')}]({p.get('url')})")
                if p.get("markdown"):
                    md_lines.append(p["markdown"][:1500])
                elif p.get("snippet"):
                    md_lines.append(p["snippet"])
                md_lines.append("")

        if papers:
            md_lines.append("## Academic Papers")
            for pap in papers[: req.paper_limit]:
                year = pap.get("year") or "n.d."
                md_lines.append(
                    f"- **{pap.get('title')}** ({year}) — citations: {pap.get('citations') or 0} | {pap.get('url') or pap.get('pdf_url')}"
                )
                if pap.get("abstract"):
                    md_lines.append(f"  > {pap['abstract'][:450]}")
            md_lines.append("")

        if yt_videos:
            md_lines.append("## YouTube Videos")
            for v in yt_videos:
                md_lines.append(f"- **{v.get('title')}** ({v.get('channel')}) — {v.get('url')}")
                if v.get("transcript_excerpt"):
                    md_lines.append(f"  > {v['transcript_excerpt'][:450]}")
            md_lines.append("")

        return {
            "topic": req.topic,
            "web_pages": scraped_pages,
            "papers": papers[: req.paper_limit],
            "youtube": yt_videos,
            "report_markdown": "\n".join(md_lines).strip(),
        }
