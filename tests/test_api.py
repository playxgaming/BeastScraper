"""FastAPI and MCP endpoint tests using TestClient with mocked network calls."""

import time
from fastapi.testclient import TestClient

from beast_scraper.main import app, state


def test_health_and_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("CACHE_DB_PATH", str(tmp_path / "api_cache.db"))
    monkeypatch.setenv("KNOWLEDGE_DB_PATH", str(tmp_path / "api_kb.db"))
    monkeypatch.setenv("JOBS_DB_PATH", str(tmp_path / "api_jobs.db"))
    monkeypatch.setenv("PRICES_DB_PATH", str(tmp_path / "api_prices.db"))
    monkeypatch.setenv("API_KEY", "")
    from beast_scraper.config import get_settings

    get_settings.cache_clear()

    with TestClient(app) as client:
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"
        assert r.json()["capabilities"]["price_history"] is True
        assert r.json()["capabilities"]["deep_research"] is True

        # Mocked web scrape returning a Schema.org Product HTML page when format=="html"
        sample_product_html_1 = """
        <html><head><script type="application/ld+json">
        {"@type":"Product","name":"Test Headphones","offers":{"@type":"Offer","price":"200.00","priceCurrency":"USD","availability":"InStock"}}
        </script></head><body></body></html>
        """
        sample_product_html_2 = """
        <html><head><script type="application/ld+json">
        {"@type":"Product","name":"Test Headphones","offers":{"@type":"Offer","price":"150.00","priceCurrency":"USD","availability":"InStock"}}
        </script></head><body></body></html>
        """
        html_queue = [sample_product_html_1, sample_product_html_2]

        async def fake_scrape(req):
            if req.format == "html":
                content = html_queue.pop(0) if html_queue else sample_product_html_2
            else:
                content = "# Mock Markdown about FastAPI scraping"
            return {
                "url": req.url,
                "final_url": req.url,
                "status_code": 200,
                "engine": "mock",
                "cached": False,
                "proxy_used": None,
                "title": "Mock Title",
                "author": None,
                "date": None,
                "description": None,
                "format": req.format,
                "content": content,
                "links": None,
                "images": None,
                "screenshot_base64": None,
                "elapsed_ms": 5,
            }

        monkeypatch.setattr(state.web, "scrape", fake_scrape)

        # Scrape with auto_index=true -> populates FTS5 knowledge base
        r1 = client.get("/scrape", params={"url": "https://example.com", "auto_index": "true"})
        assert r1.status_code == 200
        assert r1.json()["cached"] is False

        # Second call hits two-tier cache
        r2 = client.get("/scrape", params={"url": "https://example.com"})
        assert r2.status_code == 200
        assert r2.json()["cached"] is True

        # FTS5 knowledge query finds the auto-indexed doc
        kb = client.get("/knowledge/query", params={"q": "FastAPI scraping"})
        assert kb.status_code == 200
        assert kb.json()["count"] == 1

        # Product extract & price history tracking (2 snapshots: 200 -> 150)
        p1 = client.post(
            "/products/extract",
            json={"url": "https://shop.example.com/headphones", "target_price": 160.0},
        )
        assert p1.status_code == 200
        assert p1.json()["price"] == 200.0
        assert p1.json()["tracking"]["target_hit"] is False

        p2 = client.post(
            "/products/extract",
            json={"url": "https://shop.example.com/headphones"},
        )
        assert p2.status_code == 200
        assert p2.json()["price"] == 150.0
        assert p2.json()["tracking"]["target_hit"] is True
        assert p2.json()["tracking"]["is_all_time_low"] is True

        hist = client.get(
            "/products/history", params={"url_or_key": "https://shop.example.com/headphones"}
        )
        assert hist.status_code == 200
        hdata = hist.json()
        assert hdata["lowest_price"] == 150.0
        assert hdata["highest_price"] == 200.0
        assert hdata["average_price"] == 175.0
        assert hdata["price_change_pct"] == -25.0
        assert len(hdata["snapshots"]) == 2

        tracked = client.get("/products/tracked")
        assert tracked.status_code == 200
        assert tracked.json()["count"] == 1

        # Batch scrape
        batch = client.post(
            "/scrape/batch",
            json={"urls": ["https://example.com/a", "https://example.com/b"], "concurrency": 2},
        )
        assert batch.status_code == 200
        assert batch.json()["succeeded"] == 2

        # Background job submission & completion
        job_sub = client.post(
            "/jobs",
            json={"job_type": "batch_scrape", "params": {"urls": ["https://example.com/j"]}},
        )
        assert job_sub.status_code == 200
        job_id = job_sub.json()["job_id"]
        for _ in range(20):
            jr = client.get(f"/jobs/{job_id}").json()
            if jr["status"] == "completed":
                break
            time.sleep(0.05)
        assert jr["status"] == "completed"
        assert jr["result"]["succeeded"] == 1

        # Admin proxy registration
        p = client.post("/admin/proxies", json={"proxies": ["us|http://u:p@1.2.3.4:8000"]})
        assert p.status_code == 200
        assert p.json()["added"] == 1

        # Mocked search (/google alias) & product research
        async def fake_search(**kwargs):
            return {
                "query": kwargs["query"],
                "provider": "mock",
                "count": 1,
                "organic_results": [
                    {"position": 1, "title": "Headphones Store", "link": "https://shop.example.com/headphones", "snippet": "Buy"}
                ],
            }

        monkeypatch.setattr(state.search, "search", fake_search)
        sr = client.get("/google", params={"query": "python"})
        assert sr.status_code == 200
        assert sr.json()["organic_results"][0]["title"] == "Headphones Store"

        pr_res = client.get("/products/research", params={"query": "Test Headphones", "scrape_top": 1})
        assert pr_res.status_code == 200
        assert pr_res.json()["summary"]["min_price"] == 150.0

        # Mocked papers search & citations
        async def fake_papers(query, limit):
            return {"query": query, "count": 1, "papers": [{"title": "Paper 1", "year": 2024, "url": "https://arxiv.org/abs/1"}]}

        async def fake_citations(identifier, limit):
            return {"paper": {"title": "Paper 1"}, "cited_by_count": 1, "cited_by": [], "references_count": 0, "references": []}

        monkeypatch.setattr(state.papers, "search", fake_papers)
        monkeypatch.setattr(state.papers, "citations", fake_citations)
        assert client.get("/papers/search", params={"query": "rag"}).status_code == 200
        assert client.get("/papers/citations", params={"identifier": "1706.03762"}).json()["cited_by_count"] == 1

        # Mocked YouTube & Deep Research
        async def fake_yt_search(query, limit=10, country=None):
            return {"query": query, "count": 1, "videos": [{"id": "dQw4w9WgXcQ", "title": "Vid", "channel": "Ch", "url": "https://youtube.com/watch?v=dQw4w9WgXcQ"}]}

        async def fake_transcript(url, languages=None, fmt="json", include_chapters=False):
            return {"video_id": "dQw4w9WgXcQ", "text": "hello transcript", "formatted": "- `[00:00]` hello"}

        monkeypatch.setattr(state.youtube, "search", fake_yt_search)
        monkeypatch.setattr(state.youtube, "transcript", fake_transcript)
        dr = client.post("/research/deep", json={"topic": "FastAPI scraping", "scrape_top": 1, "paper_limit": 1, "youtube_limit": 1})
        assert dr.status_code == 200
        assert "# Deep Research Briefing: FastAPI scraping" in dr.json()["report_markdown"]

        # Mocked Intel endpoints
        async def fake_gh(q, limit=10):
            return {"mode": "repo", "full_name": q, "stars": 999}

        monkeypatch.setattr(state.intel, "github", fake_gh)
        assert client.get("/intel/github", params={"q": "fastapi/fastapi"}).json()["stars"] == 999

        # Metrics endpoint
        m = client.get("/admin/metrics")
        assert m.status_code == 200
        assert m.json()["prices"]["tracked_products"] == 1


def test_api_key_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("CACHE_DB_PATH", str(tmp_path / "auth_cache.db"))
    monkeypatch.setenv("KNOWLEDGE_DB_PATH", str(tmp_path / "auth_kb.db"))
    monkeypatch.setenv("JOBS_DB_PATH", str(tmp_path / "auth_jobs.db"))
    monkeypatch.setenv("PRICES_DB_PATH", str(tmp_path / "auth_prices.db"))
    monkeypatch.setenv("API_KEY", "secret-123")
    from beast_scraper.config import get_settings

    get_settings.cache_clear()

    with TestClient(app) as client:
        # /health should omit detailed proxy list when API_KEY is set
        health_res = client.get("/health")
        assert health_res.status_code == 200
        assert "proxies" not in health_res.json()

        assert client.get("/search", params={"query": "test"}).status_code == 401
        assert client.get("/search", params={"query": "test", "api_key": "wrong"}).status_code == 401

        bad_job = client.post(
            "/jobs",
            json={"job_type": "crawl", "params": {}},
            headers={"X-API-Key": "secret-123"},
        )
        assert bad_job.status_code == 422

        async def fake_search(**kwargs):
            return {"query": kwargs["query"], "provider": "mock", "count": 0, "organic_results": []}

        monkeypatch.setattr(state.search, "search", fake_search)
        assert client.get("/search", params={"query": "test", "api_key": "secret-123"}).status_code == 200
        assert (
            client.get("/search", params={"query": "test"}, headers={"X-API-Key": "secret-123"}).status_code
            == 200
        )


def test_mcp_server_loads():
    from beast_scraper.mcp_server import mcp

    assert mcp.name == "BeastScraper"
