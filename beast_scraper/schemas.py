"""Pydantic schemas for BeastScraper request and response payloads."""

from typing import Any, Literal
from pydantic import BaseModel, Field


ScrapeFormat = Literal["markdown", "html", "text", "json"]
ScrapeEngine = Literal["auto", "http", "playwright", "crawl4ai", "scrapling"]


class BrowserAction(BaseModel):
    """Interactive browser action executed in Playwright before extraction."""

    type: Literal["click", "fill", "scroll", "wait_ms", "wait_for", "press"]
    selector: str | None = None
    value: str | None = None
    timeout_ms: int = Field(10000, ge=500, le=35000)


class ScrapeRequest(BaseModel):
    """Request body for POST /scrape."""

    url: str = Field(..., description="Target webpage URL")
    dynamic: bool = Field(False, description="Use headless Chromium for JS rendering")
    engine: ScrapeEngine = Field("auto", description="Fetching engine to use")
    format: ScrapeFormat = Field("markdown", description="Primary content format")
    wait: int = Field(0, ge=0, le=35000, description="Extra wait time in ms after load")
    wait_for: str | None = Field(None, description="CSS selector to wait for in browser mode")
    css_selector: str | None = Field(None, description="Optional CSS selector to scope extraction")
    country: str | None = Field(None, description="ISO country code for proxy geo-targeting")
    premium: bool = Field(False, description="Prefer configured proxy pool (Scrapingdog compatibility)")
    proxy: str | None = Field(None, description="Per-request explicit proxy URL override")
    custom_headers: dict[str, str] | None = Field(None, description="Custom HTTP headers")
    extract_links: bool = Field(False, description="Include extracted page links")
    extract_images: bool = Field(False, description="Include extracted image URLs")
    screenshot: bool = Field(False, description="Return base64 PNG screenshot (uses Playwright)")
    block_resources: bool = Field(
        True,
        description="Block images/fonts/media in Playwright when screenshot=false for faster rendering",
    )
    actions: list[BrowserAction] = Field(default_factory=list, description="Playwright actions before extraction")
    max_retries: int = Field(2, ge=0, le=5, description="Retries with backoff/proxy rotation on transient errors")
    auto_index: bool = Field(False, description="Also save extracted content into local FTS5 knowledge base")
    bypass_cache: bool = Field(False, description="Skip two-tier response cache")


class BatchScrapeRequest(BaseModel):
    """Request body for POST /scrape/batch."""

    urls: list[str] = Field(..., min_length=1, max_length=50)
    dynamic: bool = False
    format: ScrapeFormat = "markdown"
    concurrency: int = Field(5, ge=1, le=15)
    country: str | None = None
    block_resources: bool = True
    auto_index: bool = False
    bypass_cache: bool = False


class ScrapeResponse(BaseModel):
    """Unified response for /scrape."""

    url: str
    final_url: str | None = None
    status_code: int
    engine: str
    cached: bool = False
    proxy_used: str | None = None
    title: str | None = None
    author: str | None = None
    date: str | None = None
    description: str | None = None
    format: ScrapeFormat = "markdown"
    content: str | dict[str, Any]
    links: list[dict[str, str]] | None = None
    images: list[dict[str, str]] | None = None
    screenshot_base64: str | None = None
    elapsed_ms: int = 0


class CrawlRequest(BaseModel):
    """Request body for POST /crawl."""

    url: str = Field(..., description="Seed URL to start crawling")
    max_pages: int = Field(10, ge=1, le=100)
    max_depth: int = Field(2, ge=0, le=5)
    same_domain: bool = Field(True, description="Stay on seed hostname")
    dynamic: bool = Field(False, description="Render pages with Playwright")
    format: Literal["markdown", "text", "html"] = "markdown"
    include_patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    sitemap_discovery: bool = Field(True, description="Seed BFS queue from sitemap.xml / robots.txt")
    concurrency: int = Field(4, ge=1, le=10)
    country: str | None = None
    auto_index: bool = Field(False, description="Index crawled pages into local FTS5 knowledge base")


class PaperParseRequest(BaseModel):
    """Request body for POST /papers/parse."""

    identifier: str = Field(..., description="arXiv ID (e.g. 2301.07041), DOI, or direct PDF URL")
    page_chunks: bool = Field(False, description="Return page-by-page chunks with metadata")
    max_pages: int | None = Field(None, ge=1, le=300, description="Optional max pages to extract")
    auto_index: bool = Field(False, description="Index extracted paper text into local FTS5 knowledge base")
    bypass_cache: bool = False


class ProductExtractRequest(BaseModel):
    """Request body for POST /products/extract."""

    url: str = Field(..., description="Product webpage URL")
    dynamic: bool = Field(False, description="Use Playwright JS rendering")
    country: str | None = None
    track: bool = Field(True, description="Record snapshot in SQLite price history database")
    target_price: float | None = Field(None, ge=0, description="Optional target price alert threshold")


class ProductRefreshRequest(BaseModel):
    """Request body for POST /products/refresh."""

    url: str | None = Field(None, description="Specific tracked URL to refresh, or omit for all")
    limit: int = Field(10, ge=1, le=50)
    dynamic: bool = False


class DeepResearchRequest(BaseModel):
    """Request body for POST /research/deep."""

    topic: str = Field(..., min_length=2, description="Topic or research question")
    web_results: int = Field(6, ge=1, le=15)
    scrape_top: int = Field(4, ge=0, le=10)
    paper_limit: int = Field(5, ge=0, le=15)
    youtube_limit: int = Field(3, ge=0, le=10)
    include_transcripts: bool = Field(True, description="Fetch transcripts for top YouTube matches")
    auto_index: bool = Field(True, description="Index gathered sources into FTS5 knowledge base")


class JobSubmitRequest(BaseModel):
    """Request body for POST /jobs."""

    job_type: Literal["crawl", "paper_parse", "batch_scrape", "deep_research"]
    params: dict[str, Any]
    webhook_url: str | None = None


class KnowledgeIndexRequest(BaseModel):
    """Request body for POST /knowledge/index."""

    source_type: Literal["web", "crawl", "paper", "youtube", "product", "note"] = "note"
    title: str
    url: str
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProxyAddRequest(BaseModel):
    """Request body to register proxies at runtime."""

    proxies: list[str] = Field(..., description="Proxy URLs or `country|url` entries")
    replace: bool = Field(False, description="Replace existing static proxy pool")
