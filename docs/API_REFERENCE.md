# BeastScraper API Reference (v0.3.0)

Base URL: `http://127.0.0.1:8000`
Interactive OpenAPI / Swagger UI: `http://127.0.0.1:8000/docs`

---

## Authentication

If `API_KEY` in `.env` is empty, all endpoints are open for local use.
If `API_KEY` is set, pass it via either:
- Header: `X-API-Key: <your-key>`
- Query param (Scrapingdog-compatible): `?api_key=<your-key>`

---

## 1. Web Scraping & Crawling

### `GET /scrape` & `POST /scrape`
Scrape any URL using Tier 1 pooled TLS-impersonated HTTP (`curl_cffi`/`httpx`) or Tier 2 bounded Playwright Chromium.

Key parameters (`GET` query or `POST` JSON):
| Parameter | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `url` | `str` | required | Target HTTP(S) URL |
| `dynamic` | `bool` | `false` | Force Playwright headless Chromium rendering |
| `engine` | `str` | `"auto"` | `auto`, `http`, `playwright`, `crawl4ai`, `scrapling` |
| `format` | `str` | `"markdown"` | `markdown`, `html`, `text`, `json` |
| `wait` | `int` | `0` | Extra wait time in ms (0–35000) |
| `wait_for` | `str` | `null` | CSS selector to wait for in Playwright |
| `css_selector` | `str` | `null` | Scope extraction to matching CSS selector |
| `country` | `str` | `null` | ISO country code for proxy geo-routing |
| `premium` | `bool` | `false` | Prefer proxy pool (`PROXIES_PREMIUM_ONLY=true`) |
| `block_resources` | `bool` | `true` | Block images/fonts/media in Playwright (`screenshot=false`) |
| `actions` | `list` | `[]` | (`POST` only) `click`, `fill`, `scroll`, `wait_ms`, `wait_for`, `press` |
| `screenshot` | `bool` | `false` | Return `screenshot_base64` full-page PNG |
| `auto_index` | `bool` | `false` | Save extracted text to local FTS5 Knowledge Base |
| `bypass_cache` | `bool` | `false` | Skip two-tier LRU + SQLite cache |

### `POST /scrape/batch`
Concurrently scrape up to 50 URLs (`{"urls": [...], "concurrency": 5, "format": "markdown"}`).

### `POST /crawl`
BFS site crawler seeded from `robots.txt` + `sitemap.xml` (`sitemap_discovery: true`).

### `GET /sitemap`
Discover URLs from `robots.txt` and `sitemap.xml` / `<sitemapindex>` (`?url=...&limit=50`).

---

## 2. Product Price Researcher & Price History

### `GET /products/extract` & `POST /products/extract`
Extract structured product metadata (**Schema.org JSON-LD**, `AggregateOffer`, **OpenGraph**, **Microdata**, DOM price fallback) and optionally record a timestamped price snapshot in SQLite (`data/prices.db`).

```bash
curl -X POST "http://127.0.0.1:8000/products/extract" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://store.example.com/item","track":true,"target_price":299.99}'
```

### `GET /products/research`
Search across multiple stores for a product query, concurrently scrape top matches, compare prices sorted ascending, and track snapshots.
- Query params: `query`, `max_results=10`, `scrape_top=5`, `country`, `track=true`.

### `GET /products/history`
Return full chronological price snapshots + `latest_price`, `lowest_price`, `highest_price`, `average_price`, `price_change_pct`, `is_all_time_low`, and `target_hit`.
- Query params: `url_or_key`, `limit=200`.

### `GET /products/tracked`
List all tracked products ordered by most recently updated.

### `POST /products/refresh`
Re-scrape a specific tracked `url` or top `limit` tracked products to record fresh snapshots.

### `DELETE /products/tracked/{product_key}`
Delete a product and its price snapshots.

---

## 3. Deep Research & Free Public Intel APIs

### `POST /research/deep`
Run a multi-source research briefing combining **Web Search + Scraped Pages + Academic Papers + YouTube Transcripts** in parallel, returning structured JSON + compiled `report_markdown`.

### `GET /intel/github`
Inspect a repository (`?q=fastapi/fastapi` or GitHub URL) including stars, forks, license, topics, and latest releases, or search repositories by stars (`?q=web+scraper&limit=10`).

### `GET /intel/hackernews`
Fetch stories from Hacker News (`?mode=top|new|best|ask|show&limit=15`) or search HN via Algolia (`?query=rust+llm&limit=15`).

### `GET /intel/wiki`
Fetch Wikipedia summary (`?topic=Retrieval-augmented+generation`).

### `GET /intel/books`
Search Open Library books (`?query=designing+data+intensive+applications&limit=10`).

---

## 4. Web Search (`/search`, `/google`)

Queries local **SearXNG** (`SEARXNG_URL`) if configured, falling back automatically to **`ddgs`**.
- Query params: `query`, `results=10`, `search_type=web|news`, `region=wt-wt`, `timelimit=d|w|m|y`.

---

## 5. Research Papers (`/papers/*`)

- `GET /papers/search?query=...&limit=10` — Federated concurrent search across **OpenAlex**, **arXiv**, **Semantic Scholar**, **Crossref**, and **Europe PMC**, deduplicated by DOI/arXiv ID/title with BibTeX.
- `GET /papers/citations?identifier=...&limit=10` — OpenAlex citation graph (`cited_by` + `references`).
- `GET /papers/parse` / `POST /papers/parse` — Resolves arXiv ID, DOI, or PDF URL and converts PDF to clean Markdown via `pymupdf4llm` (`page_chunks`, `max_pages`, `auto_index`).

---

## 6. YouTube (`/youtube/*`)

- `GET /youtube/info?url=...` — Video or playlist metadata (`yt-dlp`, `skip_download=True`).
- `GET /youtube/transcript?url=...&lang=en&format=markdown&include_chapters=true` — Captions (`youtube-transcript-api` v1+) grouped by chapters.
- `GET /youtube/comments?url=...&limit=25` — Top comments via `yt-dlp`.
- `GET /youtube/channel?channel=@handle_or_UC_id&limit=15` — Zero-rate-limit official YouTube Atom RSS feed.
- `GET /youtube/search?query=...&limit=10` — YouTube search via `yt-dlp`.

---

## 7. Local FTS5 Knowledge Base (`/knowledge/*`)

- `POST /knowledge/index` — Upsert a document into SQLite FTS5.
- `GET /knowledge/query?q=...&source_type=...&limit=10` — BM25 full-text search with snippet highlights.
- `GET /knowledge/docs/{doc_id}` — Fetch full stored document.
- `GET /knowledge/stats` / `DELETE /knowledge` — Stats and purge.

---

## 8. Background Jobs & Admin

- `POST /jobs`, `GET /jobs`, `GET /jobs/{job_id}` — Async queue for `crawl`, `paper_parse`, `batch_scrape`, and `deep_research` with optional `webhook_url`.
- `GET /admin/proxies`, `POST /admin/proxies`, `POST /admin/proxies/test` — Manage and live-probe HTTP/SOCKS5 proxies.
- `GET /admin/metrics` — Endpoint, engine, domain latency/error, cache, knowledge, and price-tracker stats.
- `DELETE /admin/cache` — Purge response cache.
