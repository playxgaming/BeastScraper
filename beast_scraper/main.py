"""FastAPI application entrypoint for BeastScraper."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError

from beast_scraper.config import Settings, get_settings
from beast_scraper.core.cache import AsyncSQLiteCache
from beast_scraper.core.jobs import JobManager
from beast_scraper.core.knowledge import KnowledgeStore
from beast_scraper.core.metrics import MetricsTracker
from beast_scraper.core.proxy_manager import ProxyManager
from beast_scraper.core.rate_limit import DomainRateLimiter
from beast_scraper.engines.intel_engine import IntelEngine
from beast_scraper.engines.papers_engine import PapersEngine
from beast_scraper.engines.price_engine import PriceResearchEngine
from beast_scraper.engines.search_engine import SearchEngine
from beast_scraper.engines.web_engine import (
    HAS_CURL_CFFI,
    HAS_PLAYWRIGHT,
    PlaywrightPool,
    WebScraperEngine,
)
from beast_scraper.engines.youtube_engine import YouTubeEngine
from beast_scraper.schemas import (
    BatchScrapeRequest,
    CrawlRequest,
    DeepResearchRequest,
    JobSubmitRequest,
    KnowledgeIndexRequest,
    PaperParseRequest,
    ProductExtractRequest,
    ProductRefreshRequest,
    ProxyAddRequest,
    ScrapeEngine,
    ScrapeFormat,
    ScrapeRequest,
)


STATIC_INDEX = Path(__file__).parent / "static" / "index.html"


class AppState:
    settings: Settings
    cache: AsyncSQLiteCache
    knowledge: KnowledgeStore
    jobs: JobManager
    metrics: MetricsTracker
    proxy_manager: ProxyManager
    rate_limiter: DomainRateLimiter
    browser_pool: PlaywrightPool
    web: WebScraperEngine
    papers: PapersEngine
    youtube: YouTubeEngine
    search: SearchEngine
    prices: PriceResearchEngine
    intel: IntelEngine


state = AppState()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    state.settings = settings
    state.metrics = MetricsTracker()

    state.cache = AsyncSQLiteCache(
        settings.cache_db_path,
        default_ttl=settings.cache_ttl_seconds,
        max_memory_items=settings.memory_cache_size,
    )
    await state.cache.init()

    state.knowledge = KnowledgeStore(settings.knowledge_db_path)
    await state.knowledge.init()

    state.jobs = JobManager(settings.jobs_db_path, max_concurrency=2)
    await state.jobs.init()

    state.proxy_manager = ProxyManager(
        proxies_raw=settings.proxies,
        proxy_template=settings.proxy_template,
        proxy_file=settings.proxy_file,
        premium_only=settings.proxies_premium_only,
    )
    state.rate_limiter = DomainRateLimiter(settings.rate_limit_per_domain_rpm)
    state.browser_pool = PlaywrightPool(
        headless=settings.playwright_headless,
        max_contexts=settings.max_browser_contexts,
    )
    state.web = WebScraperEngine(
        browser_pool=state.browser_pool,
        proxy_manager=state.proxy_manager,
        rate_limiter=state.rate_limiter,
        timeout_seconds=settings.request_timeout_seconds,
        allow_private_urls=settings.allow_private_urls,
        default_block_resources=settings.default_block_resources,
    )
    await state.web.init()

    state.papers = PapersEngine(pdf_max_mb=settings.pdf_max_mb)
    await state.papers.init()

    state.youtube = YouTubeEngine(proxy_manager=state.proxy_manager)
    state.search = SearchEngine(
        proxy_manager=state.proxy_manager,
        searxng_url=settings.searxng_url,
    )
    state.prices = PriceResearchEngine(
        db_path=settings.prices_db_path,
        web_engine=state.web,
        search_engine=state.search,
    )
    await state.prices.init()

    state.intel = IntelEngine(
        web_engine=state.web,
        search_engine=state.search,
        papers_engine=state.papers,
        youtube_engine=state.youtube,
        knowledge_store=state.knowledge,
        github_token=settings.github_token,
    )
    await state.intel.init()

    yield

    await state.jobs.close()
    await state.browser_pool.close()
    await state.intel.close()
    await state.prices.close()
    await state.web.close()
    await state.papers.close()
    await state.knowledge.close()
    await state.cache.close()


app = FastAPI(
    title="BeastScraper Local API",
    version="0.3.0",
    description="Self-hosted scraping & research API: Web, Sitemap Crawl, Search, Price Researcher & History, Deep Research, GitHub/HN/Wiki/Books, Research Papers + Citations, YouTube, FTS5 Knowledge Base, and Background Jobs.",
    lifespan=lifespan,
)

_cors_raw = get_settings().cors_origins.strip()
_cors_list = ["*"] if _cors_raw == "*" else [o.strip() for o in _cors_raw.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def verify_api_key(
    api_key: str | None = Query(None, description="API key (Scrapingdog-compatible query param)"),
    x_api_key: str | None = Header(None, alias="X-API-Key"),
) -> None:
    expected = state.settings.api_key.strip()
    if not expected:
        return
    provided = x_api_key or api_key
    if provided != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")


@app.get("/", include_in_schema=False)
async def home():
    if STATIC_INDEX.exists():
        return FileResponse(STATIC_INDEX)
    return JSONResponse({"name": "BeastScraper", "docs": "/docs"})


@app.get("/health")
async def health() -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "ok",
        "version": app.version,
        "capabilities": {
            "curl_cffi": HAS_CURL_CFFI,
            "playwright": HAS_PLAYWRIGHT,
            "searxng_configured": bool(state.settings.searxng_url),
            "proxies_configured": state.proxy_manager.has_proxies(),
            "fts5_knowledge": True,
            "price_history": True,
            "deep_research": True,
            "mcp_server": True,
        },
        "cache": await state.cache.stats(),
        "knowledge": await state.knowledge.stats(),
        "prices": await state.prices.stats(),
    }
    if not state.settings.api_key.strip():
        payload["proxies"] = state.proxy_manager.status()
    return payload


async def _maybe_index_scrape(res: dict[str, Any]) -> None:
    content = res.get("content")
    text = content if isinstance(content, str) else str(content)
    if text:
        await state.knowledge.upsert(
            source_type="web",
            title=res.get("title") or res.get("url") or "Untitled",
            url=res.get("final_url") or res.get("url") or "",
            content=text,
            metadata={"author": res.get("author"), "date": res.get("date")},
        )


async def _run_scrape(req: ScrapeRequest) -> dict[str, Any]:
    cache_params = req.model_dump(exclude={"bypass_cache", "proxy", "auto_index"})
    if not req.bypass_cache and not req.proxy:
        cached = await state.cache.get("scrape", cache_params)
        if cached is not None:
            cached["cached"] = True
            state.metrics.record(
                "/scrape", url=req.url, engine="cache", elapsed_ms=0, error=False
            )
            if req.auto_index:
                await _maybe_index_scrape(cached)
            return cached

    try:
        result = await state.web.scrape(req)
    except ValueError as exc:
        state.metrics.record("/scrape", url=req.url, error=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        state.metrics.record("/scrape", url=req.url, error=True)
        raise HTTPException(status_code=502, detail=f"Scrape failed: {exc}") from exc

    state.metrics.record(
        "/scrape",
        url=req.url,
        engine=result.get("engine"),
        elapsed_ms=result.get("elapsed_ms", 0),
    )
    if not req.proxy:
        await state.cache.set("scrape", cache_params, result)
    if req.auto_index:
        await _maybe_index_scrape(result)
    return result


@app.get("/scrape", dependencies=[Depends(verify_api_key)])
async def scrape_get(
    url: str = Query(..., description="Target webpage URL"),
    dynamic: bool = Query(False),
    engine: ScrapeEngine = Query("auto"),
    format: ScrapeFormat = Query("markdown"),
    wait: int = Query(0, ge=0, le=35000),
    wait_for: str | None = Query(None),
    css_selector: str | None = Query(None),
    country: str | None = Query(None),
    premium: bool = Query(False),
    proxy: str | None = Query(None),
    extract_links: bool = Query(False),
    extract_images: bool = Query(False),
    screenshot: bool = Query(False),
    block_resources: bool = Query(True),
    max_retries: int = Query(2, ge=0, le=5),
    auto_index: bool = Query(False),
    bypass_cache: bool = Query(False),
) -> dict[str, Any]:
    req = ScrapeRequest(
        url=url,
        dynamic=dynamic,
        engine=engine,
        format=format,
        wait=wait,
        wait_for=wait_for,
        css_selector=css_selector,
        country=country,
        premium=premium,
        proxy=proxy,
        extract_links=extract_links,
        extract_images=extract_images,
        screenshot=screenshot,
        block_resources=block_resources,
        max_retries=max_retries,
        auto_index=auto_index,
        bypass_cache=bypass_cache,
    )
    return await _run_scrape(req)


@app.post("/scrape", dependencies=[Depends(verify_api_key)])
async def scrape_post(req: ScrapeRequest) -> dict[str, Any]:
    return await _run_scrape(req)


@app.post("/scrape/batch", dependencies=[Depends(verify_api_key)])
async def scrape_batch_post(req: BatchScrapeRequest) -> dict[str, Any]:
    try:
        res = await state.web.scrape_batch(req)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Batch scrape failed: {exc}") from exc
    if req.auto_index:
        for item in res["results"]:
            if "error" not in item:
                await _maybe_index_scrape(item)
    state.metrics.record("/scrape/batch")
    return res


async def _run_crawl(req: CrawlRequest) -> dict[str, Any]:
    res = await state.web.crawl(req, hard_max_pages=state.settings.max_crawl_pages)
    if req.auto_index:
        for p in res.get("pages", []):
            if p.get("content") and not p.get("error"):
                await state.knowledge.upsert(
                    source_type="crawl",
                    title=p.get("title") or p.get("url") or req.url,
                    url=p.get("url") or req.url,
                    content=str(p["content"]),
                )
    return res


@app.post("/crawl", dependencies=[Depends(verify_api_key)])
async def crawl_post(req: CrawlRequest) -> dict[str, Any]:
    try:
        res = await _run_crawl(req)
        state.metrics.record("/crawl", url=req.url)
        return res
    except ValueError as exc:
        state.metrics.record("/crawl", url=req.url, error=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        state.metrics.record("/crawl", url=req.url, error=True)
        raise HTTPException(status_code=502, detail=f"Crawl failed: {exc}") from exc


@app.get("/sitemap", dependencies=[Depends(verify_api_key)])
async def sitemap_get(
    url: str = Query(..., description="Root domain or page URL"),
    limit: int = Query(50, ge=1, le=500),
) -> dict[str, Any]:
    try:
        urls = await state.web.discover_sitemap_urls(url, max_urls=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"url": url, "count": len(urls), "urls": urls}


@app.get("/google", dependencies=[Depends(verify_api_key)])
@app.get("/search", dependencies=[Depends(verify_api_key)])
async def search_get(
    query: str = Query(..., description="Search query string"),
    results: int = Query(10, ge=1, le=50),
    search_type: str = Query("web", pattern="^(web|news)$"),
    region: str = Query("wt-wt"),
    timelimit: str | None = Query(None, pattern="^(d|w|m|y)$"),
    country: str | None = Query(None),
    bypass_cache: bool = Query(False),
) -> dict[str, Any]:
    params = {
        "query": query,
        "results": results,
        "search_type": search_type,
        "region": region,
        "timelimit": timelimit,
        "country": country,
    }
    if not bypass_cache:
        cached = await state.cache.get("search", params)
        if cached is not None:
            cached["cached"] = True
            state.metrics.record("/search", engine="cache")
            return cached
    try:
        data = await state.search.search(
            query=query,
            max_results=results,
            search_type=search_type,
            region=region,
            timelimit=timelimit,
            country=country,
        )
    except Exception as exc:
        state.metrics.record("/search", error=True)
        raise HTTPException(status_code=502, detail=f"Search failed: {exc}") from exc

    state.metrics.record("/search", engine=data.get("provider"))
    data["cached"] = False
    await state.cache.set("search", params, data)
    return data


# --- Product Price Researcher & History ---

@app.get("/products/extract", dependencies=[Depends(verify_api_key)])
async def products_extract_get(
    url: str = Query(..., description="Product webpage URL"),
    dynamic: bool = Query(False),
    country: str | None = Query(None),
    track: bool = Query(True),
    target_price: float | None = Query(None, ge=0),
) -> dict[str, Any]:
    try:
        res = await state.prices.extract_and_track(
            url, dynamic=dynamic, country=country, track=track, target_price=target_price
        )
        state.metrics.record("/products/extract", url=url)
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Product extraction failed: {exc}") from exc


@app.post("/products/extract", dependencies=[Depends(verify_api_key)])
async def products_extract_post(req: ProductExtractRequest) -> dict[str, Any]:
    try:
        res = await state.prices.extract_and_track(
            req.url,
            dynamic=req.dynamic,
            country=req.country,
            track=req.track,
            target_price=req.target_price,
        )
        state.metrics.record("/products/extract", url=req.url)
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Product extraction failed: {exc}") from exc


@app.get("/products/research", dependencies=[Depends(verify_api_key)])
async def products_research(
    query: str = Query(..., description="Product name or model to compare across stores"),
    max_results: int = Query(10, ge=1, le=25),
    scrape_top: int = Query(5, ge=1, le=12),
    country: str | None = Query(None),
    track: bool = Query(True),
) -> dict[str, Any]:
    try:
        res = await state.prices.research_product(
            query=query,
            max_results=max_results,
            scrape_top=scrape_top,
            country=country,
            track=track,
        )
        state.metrics.record("/products/research")
        return res
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Product research failed: {exc}") from exc


@app.get("/products/history", dependencies=[Depends(verify_api_key)])
async def products_history(
    url_or_key: str = Query(..., description="Tracked product URL or 20-char product_key"),
    limit: int = Query(200, ge=1, le=1000),
) -> dict[str, Any]:
    history = await state.prices.get_history(url_or_key, limit=limit)
    if not history:
        raise HTTPException(status_code=404, detail="Product not found in price tracker.")
    return history


@app.get("/products/tracked", dependencies=[Depends(verify_api_key)])
async def products_tracked(limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    items = await state.prices.list_tracked(limit=limit)
    return {"count": len(items), "products": items}


@app.post("/products/refresh", dependencies=[Depends(verify_api_key)])
async def products_refresh(req: ProductRefreshRequest) -> dict[str, Any]:
    return await state.prices.refresh_tracked(
        url=req.url, limit=req.limit, dynamic=req.dynamic
    )


@app.delete("/products/tracked/{product_key}", dependencies=[Depends(verify_api_key)])
async def products_delete(product_key: str) -> dict[str, int]:
    return {"deleted": await state.prices.delete_tracked(product_key)}


# --- Deep Research & Free Public Intel APIs ---

@app.post("/research/deep", dependencies=[Depends(verify_api_key)])
async def deep_research_post(req: DeepResearchRequest) -> dict[str, Any]:
    try:
        res = await state.intel.deep_research(req)
        state.metrics.record("/research/deep")
        return res
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Deep research failed: {exc}") from exc


@app.get("/intel/github", dependencies=[Depends(verify_api_key)])
async def intel_github(
    q: str = Query(..., description="GitHub owner/repo, URL, or repository search query"),
    limit: int = Query(10, ge=1, le=30),
) -> dict[str, Any]:
    try:
        return await state.intel.github(q, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"GitHub lookup failed: {exc}") from exc


@app.get("/intel/hackernews", dependencies=[Depends(verify_api_key)])
async def intel_hackernews(
    mode: str = Query("top", pattern="^(top|new|best|ask|show)$"),
    query: str | None = Query(None),
    limit: int = Query(15, ge=1, le=30),
) -> dict[str, Any]:
    try:
        return await state.intel.hackernews(mode=mode, query=query, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Hacker News fetch failed: {exc}") from exc


@app.get("/intel/wiki", dependencies=[Depends(verify_api_key)])
async def intel_wiki(topic: str = Query(...)) -> dict[str, Any]:
    try:
        return await state.intel.wikipedia(topic)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Wikipedia lookup failed: {exc}") from exc


@app.get("/intel/books", dependencies=[Depends(verify_api_key)])
async def intel_books(query: str = Query(...), limit: int = Query(10, ge=1, le=30)) -> dict[str, Any]:
    try:
        return await state.intel.books(query, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Open Library search failed: {exc}") from exc


# --- Research Papers ---

@app.get("/papers/search", dependencies=[Depends(verify_api_key)])
async def papers_search(
    query: str = Query(..., description="Research topic, title, or author"),
    limit: int = Query(10, ge=1, le=25),
    bypass_cache: bool = Query(False),
) -> dict[str, Any]:
    params = {"query": query, "limit": limit}
    if not bypass_cache:
        cached = await state.cache.get("papers_search", params)
        if cached is not None:
            cached["cached"] = True
            state.metrics.record("/papers/search", engine="cache")
            return cached
    try:
        data = await state.papers.search(query=query, limit=limit)
    except Exception as exc:
        state.metrics.record("/papers/search", error=True)
        raise HTTPException(status_code=502, detail=f"Paper search failed: {exc}") from exc

    state.metrics.record("/papers/search", engine="papers_5src")
    data["cached"] = False
    await state.cache.set("papers_search", params, data)
    return data


@app.get("/papers/citations", dependencies=[Depends(verify_api_key)])
async def papers_citations(
    identifier: str = Query(..., description="DOI, arXiv ID, OpenAlex ID (W...), or title"),
    limit: int = Query(10, ge=1, le=25),
    bypass_cache: bool = Query(False),
) -> dict[str, Any]:
    params = {"identifier": identifier, "limit": limit}
    if not bypass_cache:
        cached = await state.cache.get("papers_citations", params)
        if cached is not None:
            cached["cached"] = True
            return cached
    try:
        data = await state.papers.citations(identifier=identifier, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Citation lookup failed: {exc}") from exc

    data["cached"] = False
    await state.cache.set("papers_citations", params, data)
    return data


async def _parse_paper(req: PaperParseRequest) -> dict[str, Any]:
    params = req.model_dump(exclude={"bypass_cache", "auto_index"})
    if not req.bypass_cache:
        cached = await state.cache.get("papers_parse", params)
        if cached is not None:
            cached["cached"] = True
            if req.auto_index and cached.get("markdown"):
                await state.knowledge.upsert(
                    source_type="paper",
                    title=cached.get("title") or req.identifier,
                    url=cached.get("pdf_url") or req.identifier,
                    content=cached["markdown"],
                    metadata={"doi": cached.get("doi"), "arxiv_id": cached.get("arxiv_id")},
                )
            return cached
    try:
        data = await state.papers.resolve_and_parse(
            identifier=req.identifier,
            page_chunks=req.page_chunks,
            max_pages=req.max_pages,
        )
    except ValueError as exc:
        state.metrics.record("/papers/parse", error=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        state.metrics.record("/papers/parse", error=True)
        raise HTTPException(status_code=502, detail=f"Paper parse failed: {exc}") from exc

    state.metrics.record("/papers/parse", engine="pymupdf4llm")
    data["cached"] = False
    await state.cache.set("papers_parse", params, data)
    if req.auto_index and data.get("markdown"):
        await state.knowledge.upsert(
            source_type="paper",
            title=data.get("title") or req.identifier,
            url=data.get("pdf_url") or req.identifier,
            content=data["markdown"],
            metadata={"doi": data.get("doi"), "arxiv_id": data.get("arxiv_id")},
        )
    return data


@app.get("/papers/parse", dependencies=[Depends(verify_api_key)])
async def papers_parse_get(
    identifier: str = Query(..., description="arXiv ID, DOI, or PDF URL"),
    page_chunks: bool = Query(False),
    max_pages: int | None = Query(None, ge=1, le=300),
    auto_index: bool = Query(False),
    bypass_cache: bool = Query(False),
) -> dict[str, Any]:
    return await _parse_paper(
        PaperParseRequest(
            identifier=identifier,
            page_chunks=page_chunks,
            max_pages=max_pages,
            auto_index=auto_index,
            bypass_cache=bypass_cache,
        )
    )


@app.post("/papers/parse", dependencies=[Depends(verify_api_key)])
async def papers_parse_post(req: PaperParseRequest) -> dict[str, Any]:
    return await _parse_paper(req)


# --- YouTube ---

@app.get("/youtube/info", dependencies=[Depends(verify_api_key)])
async def yt_info(
    url: str = Query(..., description="YouTube video/playlist URL or 11-char ID"),
    country: str | None = Query(None),
    bypass_cache: bool = Query(False),
) -> dict[str, Any]:
    params = {"url": url, "country": country}
    if not bypass_cache:
        cached = await state.cache.get("yt_info", params)
        if cached is not None:
            cached["cached"] = True
            return cached
    try:
        data = await state.youtube.info(url, country=country)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"YouTube info failed: {exc}") from exc
    data["cached"] = False
    await state.cache.set("yt_info", params, data)
    return data


@app.get("/youtube/transcript", dependencies=[Depends(verify_api_key)])
async def yt_transcript(
    url: str = Query(..., description="YouTube video URL or ID"),
    lang: str = Query("en", description="Comma-separated preferred languages, e.g. en,hi"),
    format: str = Query("json", pattern="^(json|text|markdown|srt)$"),
    include_chapters: bool = Query(False),
    auto_index: bool = Query(False),
    bypass_cache: bool = Query(False),
) -> dict[str, Any]:
    langs = [x.strip() for x in lang.split(",") if x.strip()] or ["en"]
    params = {"url": url, "langs": langs, "format": format, "include_chapters": include_chapters}
    if not bypass_cache:
        cached = await state.cache.get("yt_transcript", params)
        if cached is not None:
            cached["cached"] = True
            if auto_index and (cached.get("formatted") or cached.get("text")):
                await state.knowledge.upsert(
                    source_type="youtube",
                    title=cached.get("title") or f"YouTube {cached.get('video_id')}",
                    url=cached.get("url") or url,
                    content=cached.get("formatted") or cached["text"],
                )
            return cached
    try:
        data = await state.youtube.transcript(
            url, languages=langs, fmt=format, include_chapters=include_chapters
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Transcript fetch failed: {exc}") from exc
    data["cached"] = False
    await state.cache.set("yt_transcript", params, data)
    if auto_index and (data.get("formatted") or data.get("text")):
        await state.knowledge.upsert(
            source_type="youtube",
            title=data.get("title") or f"YouTube {data.get('video_id')}",
            url=data.get("url") or url,
            content=data.get("formatted") or data["text"],
        )
    return data


@app.get("/youtube/search", dependencies=[Depends(verify_api_key)])
async def yt_search(
    query: str = Query(...),
    limit: int = Query(10, ge=1, le=25),
    country: str | None = Query(None),
    bypass_cache: bool = Query(False),
) -> dict[str, Any]:
    params = {"query": query, "limit": limit, "country": country}
    if not bypass_cache:
        cached = await state.cache.get("yt_search", params)
        if cached is not None:
            cached["cached"] = True
            return cached
    try:
        data = await state.youtube.search(query=query, limit=limit, country=country)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"YouTube search failed: {exc}") from exc
    data["cached"] = False
    await state.cache.set("yt_search", params, data)
    return data


@app.get("/youtube/comments", dependencies=[Depends(verify_api_key)])
async def yt_comments(
    url: str = Query(..., description="YouTube video URL or ID"),
    limit: int = Query(25, ge=1, le=100),
    country: str | None = Query(None),
    bypass_cache: bool = Query(False),
) -> dict[str, Any]:
    params = {"url": url, "limit": limit, "country": country}
    if not bypass_cache:
        cached = await state.cache.get("yt_comments", params)
        if cached is not None:
            cached["cached"] = True
            return cached
    try:
        data = await state.youtube.comments(url, limit=limit, country=country)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"YouTube comments failed: {exc}") from exc
    data["cached"] = False
    await state.cache.set("yt_comments", params, data)
    return data


@app.get("/youtube/channel", dependencies=[Depends(verify_api_key)])
async def yt_channel_feed(
    channel: str = Query(..., description="Channel UC... ID, @handle, or channel URL"),
    limit: int = Query(15, ge=1, le=15),
    bypass_cache: bool = Query(False),
) -> dict[str, Any]:
    params = {"channel": channel, "limit": limit}
    if not bypass_cache:
        cached = await state.cache.get("yt_channel", params)
        if cached is not None:
            cached["cached"] = True
            return cached
    try:
        data = await state.youtube.channel_feed(channel, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"YouTube channel feed failed: {exc}") from exc
    data["cached"] = False
    await state.cache.set("yt_channel", params, data)
    return data


# --- Background Jobs ---

@app.post("/jobs", dependencies=[Depends(verify_api_key)])
async def submit_job(req: JobSubmitRequest) -> dict[str, Any]:
    try:
        if req.job_type == "crawl":
            crawl_req = CrawlRequest(**req.params)
            runner = lambda: _run_crawl(crawl_req)
        elif req.job_type == "paper_parse":
            paper_req = PaperParseRequest(**req.params)
            runner = lambda: _parse_paper(paper_req)
        elif req.job_type == "deep_research":
            dr_req = DeepResearchRequest(**req.params)
            runner = lambda: state.intel.deep_research(dr_req)
        else:
            batch_req = BatchScrapeRequest(**req.params)
            runner = lambda: state.web.scrape_batch(batch_req)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
    return await state.jobs.submit(req.job_type, req.params, runner, webhook_url=req.webhook_url)


@app.get("/jobs", dependencies=[Depends(verify_api_key)])
async def list_jobs(limit: int = Query(25, ge=1, le=100)) -> dict[str, Any]:
    return {"jobs": await state.jobs.list_recent(limit=limit)}


@app.get("/jobs/{job_id}", dependencies=[Depends(verify_api_key)])
async def get_job(job_id: str) -> dict[str, Any]:
    job = await state.jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


# --- Local FTS5 Knowledge Base ---

@app.post("/knowledge/index", dependencies=[Depends(verify_api_key)])
async def knowledge_index(req: KnowledgeIndexRequest) -> dict[str, str]:
    doc_id = await state.knowledge.upsert(
        source_type=req.source_type,
        title=req.title,
        url=req.url,
        content=req.content,
        metadata=req.metadata,
    )
    return {"doc_id": doc_id, "status": "indexed"}


@app.get("/knowledge/query", dependencies=[Depends(verify_api_key)])
async def knowledge_query(
    q: str = Query(..., description="Full-text BM25 search query"),
    source_type: str | None = Query(None),
    limit: int = Query(10, ge=1, le=50),
) -> dict[str, Any]:
    hits = await state.knowledge.query(q, source_type=source_type, limit=limit)
    return {"query": q, "count": len(hits), "results": hits}


@app.get("/knowledge/docs/{doc_id}", dependencies=[Depends(verify_api_key)])
async def knowledge_get_doc(doc_id: str) -> dict[str, Any]:
    doc = await state.knowledge.get_doc(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    return doc


@app.get("/knowledge/stats", dependencies=[Depends(verify_api_key)])
async def knowledge_stats() -> dict[str, Any]:
    return await state.knowledge.stats()


@app.delete("/knowledge", dependencies=[Depends(verify_api_key)])
async def knowledge_clear() -> dict[str, int]:
    return {"deleted": await state.knowledge.clear()}


# --- Admin: Proxies, Cache & Metrics ---

@app.get("/admin/proxies", dependencies=[Depends(verify_api_key)])
async def get_proxies() -> dict[str, Any]:
    return state.proxy_manager.status()


@app.post("/admin/proxies", dependencies=[Depends(verify_api_key)])
async def add_proxies(req: ProxyAddRequest) -> dict[str, Any]:
    try:
        added = state.proxy_manager.add_many(req.proxies, replace=req.replace)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"added": added, "status": state.proxy_manager.status()}


@app.post("/admin/proxies/test", dependencies=[Depends(verify_api_key)])
async def test_proxies() -> dict[str, Any]:
    results = await state.proxy_manager.test_all()
    return {"tested": len(results), "results": results}


@app.get("/admin/metrics", dependencies=[Depends(verify_api_key)])
async def get_metrics() -> dict[str, Any]:
    return {
        "requests": state.metrics.snapshot(),
        "cache": await state.cache.stats(),
        "knowledge": await state.knowledge.stats(),
        "prices": await state.prices.stats(),
    }


@app.delete("/admin/cache", dependencies=[Depends(verify_api_key)])
async def clear_cache(namespace: str | None = Query(None)) -> dict[str, int]:
    deleted = await state.cache.clear(namespace=namespace)
    return {"deleted": deleted}


def run() -> None:
    settings = get_settings()
    uvicorn.run("beast_scraper.main:app", host=settings.host, port=settings.port, reload=False)


if __name__ == "__main__":
    run()
