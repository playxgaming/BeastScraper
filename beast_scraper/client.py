"""Lightweight Python SDK client for BeastScraper (with Scrapingdog-style convenience methods)."""

from typing import Any
import httpx


class BeastScraperClient:
    """Sync-friendly HTTP client for a running BeastScraper server."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        api_key: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self.api_key} if self.api_key else {}

    def scrape(
        self,
        url: str,
        *,
        dynamic: bool = False,
        format: str = "markdown",
        engine: str = "auto",
        country: str | None = None,
        premium: bool = False,
        wait: int = 0,
        wait_for: str | None = None,
        extract_links: bool = False,
        extract_images: bool = False,
        screenshot: bool = False,
        block_resources: bool = True,
        actions: list[dict[str, Any]] | None = None,
        auto_index: bool = False,
        bypass_cache: bool = False,
    ) -> dict[str, Any]:
        payload = {
            "url": url,
            "dynamic": dynamic,
            "format": format,
            "engine": engine,
            "country": country,
            "premium": premium,
            "wait": wait,
            "wait_for": wait_for,
            "extract_links": extract_links,
            "extract_images": extract_images,
            "screenshot": screenshot,
            "block_resources": block_resources,
            "actions": actions or [],
            "auto_index": auto_index,
            "bypass_cache": bypass_cache,
        }
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.post(f"{self.base_url}/scrape", json=payload)
            r.raise_for_status()
            return r.json()

    def scrape_batch(
        self,
        urls: list[str],
        *,
        dynamic: bool = False,
        format: str = "markdown",
        concurrency: int = 5,
        auto_index: bool = False,
    ) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout * 2, headers=self._headers()) as client:
            r = client.post(
                f"{self.base_url}/scrape/batch",
                json={
                    "urls": urls,
                    "dynamic": dynamic,
                    "format": format,
                    "concurrency": concurrency,
                    "auto_index": auto_index,
                },
            )
            r.raise_for_status()
            return r.json()

    def crawl(
        self,
        url: str,
        *,
        max_pages: int = 10,
        max_depth: int = 2,
        dynamic: bool = False,
        sitemap_discovery: bool = True,
        auto_index: bool = False,
    ) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout * 3, headers=self._headers()) as client:
            r = client.post(
                f"{self.base_url}/crawl",
                json={
                    "url": url,
                    "max_pages": max_pages,
                    "max_depth": max_depth,
                    "dynamic": dynamic,
                    "sitemap_discovery": sitemap_discovery,
                    "auto_index": auto_index,
                },
            )
            r.raise_for_status()
            return r.json()

    def search(self, query: str, *, results: int = 10, search_type: str = "web") -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(
                f"{self.base_url}/search",
                params={"query": query, "results": results, "search_type": search_type},
            )
            r.raise_for_status()
            return r.json()

    def extract_product(
        self,
        url: str,
        *,
        dynamic: bool = False,
        track: bool = True,
        target_price: float | None = None,
    ) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.post(
                f"{self.base_url}/products/extract",
                json={"url": url, "dynamic": dynamic, "track": track, "target_price": target_price},
            )
            r.raise_for_status()
            return r.json()

    def research_product(
        self, query: str, *, max_results: int = 10, scrape_top: int = 5, track: bool = True
    ) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout * 2, headers=self._headers()) as client:
            r = client.get(
                f"{self.base_url}/products/research",
                params={
                    "query": query,
                    "max_results": max_results,
                    "scrape_top": scrape_top,
                    "track": str(track).lower(),
                },
            )
            r.raise_for_status()
            return r.json()

    def product_history(self, url_or_key: str) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(
                f"{self.base_url}/products/history", params={"url_or_key": url_or_key}
            )
            r.raise_for_status()
            return r.json()

    def deep_research(
        self,
        topic: str,
        *,
        web_results: int = 6,
        scrape_top: int = 4,
        paper_limit: int = 5,
        youtube_limit: int = 3,
    ) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout * 3, headers=self._headers()) as client:
            r = client.post(
                f"{self.base_url}/research/deep",
                json={
                    "topic": topic,
                    "web_results": web_results,
                    "scrape_top": scrape_top,
                    "paper_limit": paper_limit,
                    "youtube_limit": youtube_limit,
                },
            )
            r.raise_for_status()
            return r.json()

    def github(self, query_or_repo: str, *, limit: int = 10) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(
                f"{self.base_url}/intel/github", params={"q": query_or_repo, "limit": limit}
            )
            r.raise_for_status()
            return r.json()

    def hackernews(
        self, *, mode: str = "top", query: str | None = None, limit: int = 15
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"mode": mode, "limit": limit}
        if query:
            params["query"] = query
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(f"{self.base_url}/intel/hackernews", params=params)
            r.raise_for_status()
            return r.json()

    def search_papers(self, query: str, *, limit: int = 10) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(f"{self.base_url}/papers/search", params={"query": query, "limit": limit})
            r.raise_for_status()
            return r.json()

    def paper_citations(self, identifier: str, *, limit: int = 10) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(
                f"{self.base_url}/papers/citations",
                params={"identifier": identifier, "limit": limit},
            )
            r.raise_for_status()
            return r.json()

    def parse_paper(
        self,
        identifier: str,
        *,
        page_chunks: bool = False,
        max_pages: int | None = None,
        auto_index: bool = False,
    ) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout * 2, headers=self._headers()) as client:
            r = client.post(
                f"{self.base_url}/papers/parse",
                json={
                    "identifier": identifier,
                    "page_chunks": page_chunks,
                    "max_pages": max_pages,
                    "auto_index": auto_index,
                },
            )
            r.raise_for_status()
            return r.json()

    def youtube_info(self, url: str) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(f"{self.base_url}/youtube/info", params={"url": url})
            r.raise_for_status()
            return r.json()

    def youtube_transcript(
        self,
        url: str,
        *,
        lang: str = "en",
        format: str = "markdown",
        include_chapters: bool = True,
        auto_index: bool = False,
    ) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(
                f"{self.base_url}/youtube/transcript",
                params={
                    "url": url,
                    "lang": lang,
                    "format": format,
                    "include_chapters": include_chapters,
                    "auto_index": auto_index,
                },
            )
            r.raise_for_status()
            return r.json()

    def youtube_comments(self, url: str, *, limit: int = 25) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(
                f"{self.base_url}/youtube/comments", params={"url": url, "limit": limit}
            )
            r.raise_for_status()
            return r.json()

    def youtube_channel(self, channel: str, *, limit: int = 15) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(
                f"{self.base_url}/youtube/channel", params={"channel": channel, "limit": limit}
            )
            r.raise_for_status()
            return r.json()

    def knowledge_query(
        self, q: str, *, source_type: str | None = None, limit: int = 10
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"q": q, "limit": limit}
        if source_type:
            params["source_type"] = source_type
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            r = client.get(f"{self.base_url}/knowledge/query", params=params)
            r.raise_for_status()
            return r.json()
