# BeastScraper Expansion Roadmap (Legitimate Public APIs & Platform Upgrades)

All items below rely on **official free/open APIs, local models, or authorized scraping**—never CAPTCHA/anti-bot bypasses.

---

## 1. High-Value Free Public APIs to Add Next

1. **SEC EDGAR Financial Filings (`/intel/sec`)**
   - Official SEC JSON APIs (`data.sec.gov/submissions/`, `api.sec.gov/xbrl/companyfacts/`).
   - Zero API key required (requires a descriptive `User-Agent` header and <=10 req/s rate limit).
   - Pulls 10-K, 10-Q, 8-K filings, revenue/EPS XBRL facts, and Form 4 insider filings.

2. **Wikidata SPARQL Knowledge Graph (`/intel/wikidata`)**
   - Official `query.wikidata.org/sparql` endpoint for structured entity facts (companies, founders, headquarters, identifiers, timelines).

3. **RSS / Atom & Podcast Feed Aggregator (`/feeds/*`)**
   - Monitor blogs, release changelogs, arXiv category feeds, and Substacks cleanly in SQLite without scraping HTML.

4. **Package Registry Intelligence (`/intel/packages`)**
   - Query PyPI JSON (`pypi.org/pypi/<pkg>/json`), npm registry (`registry.npmjs.org/<pkg>`), and Crates.io for download/version/dependency audits.

5. **OpenStreetMap / Nominatim + Overpass (`/intel/geo`)**
   - Free geocoding and POI/business lookup without paid Maps APIs.

---

## 2. AI & Extraction Upgrades

1. **Schema-Driven Structured Extraction (`POST /extract`)**
   - Pass any URL + JSON Schema (`{"company": "str", "pricing_tiers": "list[str]"}`) and extract typed JSON using a **free local Ollama model** (or Gemini/OpenAI if configured).

2. **Complex Academic PDF Parser (`parser=docling`)**
   - Add **Docling** as an optional heavy parser alongside `pymupdf4llm` for dense two-column scientific tables and LaTeX equations.

3. **YouTube `faster-whisper` Fallback**
   - If a video has no captions available in `youtube-transcript-api`, fall back to local `faster-whisper` audio transcription.

4. **Semantic Vector Search (`sqlite-vec` / Qdrant)**
   - Complement existing SQLite FTS5 BM25 search with local dense embeddings so `/knowledge/query` supports hybrid keyword + semantic retrieval.

---

## 3. Automation, Scheduling & UI Enhancements

1. **Scheduled Watchers & Price-Drop Webhooks (`/watch`)**
   - Built-in APScheduler/cron loop that refreshes tracked products (`/products/refresh`) or monitored URLs on an interval and sends Discord/Telegram/Slack webhooks when `target_hit == true` or page diffs occur.

2. **Visual Studio UI Improvements**
   - Rendered Markdown viewer (with safe client-side sanitization), saved request presets/history in `localStorage`, and an interactive Playwright action-sequence builder (`click` / `scroll` / `wait_for`).

3. **Multi-Format Exports**
   - One-click export of deep-research briefings and paper collections to Obsidian Markdown bundles, BibTeX `.bib` files, and CSV price-history sheets.
