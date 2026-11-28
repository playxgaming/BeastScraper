# Showcase assets

- `hero-banner.png`: generated with the built-in image generation tool. Prompt: a wide dark-mode developer banner for BeastScraper v0.3.0 by Sarvesh Sehra; navy engineering grid, lime/cyan document-to-data motif, precise typography; exact text “BeastScraper”, “The web. Structured.”, “Scrape • Crawl • Research • Connect”, “v0.3.0 / Sarvesh Sehra”; no invented metrics, awards or features.
- `architecture-diagram.svg` / `.png`: editable code-derived diagram of the current engines and entry points. MCP calls engines directly; REST additionally supplies the cache and background-job API.
- `studio-preview.png`: real dark-mode screenshot of the existing Studio against an isolated local API with empty databases. Health/counters are local telemetry, not production performance results.

Recreate the diagram PNG and Studio screenshot with `python scripts/render_showcase.py --base http://127.0.0.1:8000` after starting the API and installing Playwright Chromium. The hero is intentionally separate from that deterministic script.

Copyright (c) 2026 Sarvesh Sehra. Repository LICENSE applies.
