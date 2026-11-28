"""Model Context Protocol (MCP) server exposing BeastScraper tools to AI assistants."""

from contextlib import asynccontextmanager
from typing import Any

from mcp.server.mcpserver import MCPServer

from beast_scraper.config import get_settings
from beast_scraper.core.knowledge import KnowledgeStore
from beast_scraper.core.proxy_manager import ProxyManager
from beast_scraper.core.rate_limit import DomainRateLimiter
from beast_scraper.engines.intel_engine import IntelEngine
from beast_scraper.engines.papers_engine import PapersEngine
from beast_scraper.engines.price_engine import PriceResearchEngine
from beast_scraper.engines.search_engine import SearchEngine
from beast_scraper.engines.web_engine import PlaywrightPool, WebScraperEngine
from beast_scraper.engines.youtube_engine import YouTubeEngine
from beast_scraper.schemas import CrawlRequest, DeepResearchRequest, ScrapeRequest


class _MCPState:
    web: WebScraperEngine
    papers: PapersEngine
    youtube: YouTubeEngine
    search: SearchEngine
    knowledge: KnowledgeStore
    prices: PriceResearchEngine
    intel: IntelEngine
    browser_pool: PlaywrightPool


_state = _MCPState()


@asynccontextmanager
async def _lifespan(_server: MCPServer):
    settings = get_settings()
    pm = ProxyManager(
        proxies_raw=settings.proxies,
        proxy_template=settings.proxy_template,
        proxy_file=settings.proxy_file,
        premium_only=settings.proxies_premium_only,
    )
    rl = DomainRateLimiter(settings.rate_limit_per_domain_rpm)
    _state.browser_pool = PlaywrightPool(
        headless=settings.playwright_headless,
        max_contexts=settings.max_browser_contexts,
    )
    _state.web = WebScraperEngine(
        browser_pool=_state.browser_pool,
        proxy_manager=pm,
        rate_limiter=rl,
        timeout_seconds=settings.request_timeout_seconds,
        allow_private_urls=settings.allow_private_urls,
        default_block_resources=settings.default_block_resources,
    )
    await _state.web.init()
    _state.papers = PapersEngine(pdf_max_mb=settings.pdf_max_mb)
    await _state.papers.init()
    _state.youtube = YouTubeEngine(proxy_manager=pm)
    _state.search = SearchEngine(proxy_manager=pm, searxng_url=settings.searxng_url)
    _state.knowledge = KnowledgeStore(settings.knowledge_db_path)
    await _state.knowledge.init()
    _state.prices = PriceResearchEngine(
        db_path=settings.prices_db_path, web_engine=_state.web, search_engine=_state.search
    )
    await _state.prices.init()
    _state.intel = IntelEngine(
        web_engine=_state.web,
        search_engine=_state.search,
        papers_engine=_state.papers,
        youtube_engine=_state.youtube,
        knowledge_store=_state.knowledge,
        github_token=settings.github_token,
    )
    await _state.intel.init()

    try:
        yield
    finally:
        await _state.browser_pool.close()
        await _state.intel.close()
        await _state.prices.close()
        await _state.web.close()
        await _state.papers.close()
        await _state.knowledge.close()


mcp = MCPServer(
    name="BeastScraper",
    description="Self-hosted web scraper, site crawler, price researcher & history tracker, deep research synthesizer, GitHub/HN/Wiki/Books intel, papers, YouTube, and FTS5 knowledge base.",
    lifespan=_lifespan,
)


@mcp.tool()
async def scrape_url(
    url: str,
    dynamic: bool = False,
    format: str = "markdown",
    extract_links: bool = False,
    auto_index: bool = False,
) -> dict[str, Any]:
    """Scrape a webpage into clean Markdown, HTML, text, or structured JSON."""
    res = await _state.web.scrape(
        ScrapeRequest(url=url, dynamic=dynamic, format=format, extract_links=extract_links)  # type: ignore[arg-type]
    )
    if auto_index and isinstance(res.get("content"), str):
        await _state.knowledge.upsert(
            source_type="web",
            title=res.get("title") or url,
            url=res.get("final_url") or url,
            content=res["content"],
        )
    return res


@mcp.tool()
async def crawl_site(url: str, max_pages: int = 5, max_depth: int = 1, auto_index: bool = True) -> dict[str, Any]:
    """Crawl a website (with sitemap discovery) and return Markdown for each page."""
    res = await _state.web.crawl(CrawlRequest(url=url, max_pages=max_pages, max_depth=max_depth))
    if auto_index:
        for p in res.get("pages", []):
            if p.get("content") and not p.get("error"):
                await _state.knowledge.upsert(
                    source_type="crawl",
                    title=p.get("title") or p.get("url") or url,
                    url=p.get("url") or url,
                    content=str(p["content"]),
                )
    return res


@mcp.tool()
async def web_search(query: str, max_results: int = 10) -> dict[str, Any]:
    """Search the web via local SearXNG or DuckDuckGo (ddgs)."""
    return await _state.search.search(query=query, max_results=max_results)


@mcp.tool()
async def extract_product(url: str, track: bool = True, target_price: float | None = None) -> dict[str, Any]:
    """Extract structured product price, currency, availability, and rating from a product URL and optionally record price history."""
    return await _state.prices.extract_and_track(url, track=track, target_price=target_price)


@mcp.tool()
async def research_product(query: str, scrape_top: int = 5, track: bool = True) -> dict[str, Any]:
    """Search and compare prices for a product across multiple stores."""
    return await _state.prices.research_product(query=query, scrape_top=scrape_top, track=track)


@mcp.tool()
async def product_history(url_or_key: str) -> dict[str, Any]:
    """Retrieve stored price history, min/max/average price, and snapshots for a tracked product."""
    res = await _state.prices.get_history(url_or_key)
    return res or {"error": "Product not found in tracker."}


@mcp.tool()
async def deep_research(topic: str, scrape_top: int = 4, paper_limit: int = 5, youtube_limit: int = 3) -> dict[str, Any]:
    """Run a multi-source deep research briefing across Web, Research Papers, and YouTube."""
    return await _state.intel.deep_research(
        DeepResearchRequest(
            topic=topic, scrape_top=scrape_top, paper_limit=paper_limit, youtube_limit=youtube_limit
        )
    )


@mcp.tool()
async def github_lookup(query_or_repo: str, limit: int = 10) -> dict[str, Any]:
    """Inspect a GitHub repo (owner/repo) or search GitHub repositories by stars."""
    return await _state.intel.github(query_or_repo, limit=limit)


@mcp.tool()
async def hackernews_feed(mode: str = "top", query: str | None = None, limit: int = 15) -> dict[str, Any]:
    """Fetch top/new/best/ask Hacker News stories or search HN via Algolia."""
    return await _state.intel.hackernews(mode=mode, query=query, limit=limit)


@mcp.tool()
async def search_papers(query: str, limit: int = 10) -> dict[str, Any]:
    """Search OpenAlex, arXiv, Semantic Scholar, Crossref, and Europe PMC for research papers."""
    return await _state.papers.search(query=query, limit=limit)


@mcp.tool()
async def parse_paper(identifier: str, max_pages: int | None = None, auto_index: bool = True) -> dict[str, Any]:
    """Resolve an arXiv ID, DOI, or PDF URL and convert the PDF into Markdown + BibTeX."""
    res = await _state.papers.resolve_and_parse(identifier=identifier, max_pages=max_pages)
    if auto_index and res.get("markdown"):
        await _state.knowledge.upsert(
            source_type="paper",
            title=res.get("title") or identifier,
            url=res.get("pdf_url") or identifier,
            content=res["markdown"],
            metadata={"doi": res.get("doi"), "arxiv_id": res.get("arxiv_id")},
        )
    return res


@mcp.tool()
async def paper_citations(identifier: str, limit: int = 10) -> dict[str, Any]:
    """Fetch OpenAlex citation graph (citing papers and referenced papers) for a paper."""
    return await _state.papers.citations(identifier=identifier, limit=limit)


@mcp.tool()
async def youtube_transcript(url: str, lang: str = "en", include_chapters: bool = True) -> dict[str, Any]:
    """Fetch a YouTube video's transcript formatted as chaptered Markdown."""
    return await _state.youtube.transcript(
        url, languages=[lang, "en"], fmt="markdown", include_chapters=include_chapters
    )


@mcp.tool()
async def youtube_info(url: str) -> dict[str, Any]:
    """Fetch metadata for a YouTube video or playlist."""
    return await _state.youtube.info(url)


@mcp.tool()
async def youtube_comments(url: str, limit: int = 20) -> dict[str, Any]:
    """Fetch top comments for a YouTube video."""
    return await _state.youtube.comments(url, limit=limit)


@mcp.tool()
async def knowledge_search(query: str, source_type: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    """Search the local SQLite FTS5 knowledge base of previously scraped pages, papers, and videos."""
    return await _state.knowledge.query(query, source_type=source_type, limit=limit)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
