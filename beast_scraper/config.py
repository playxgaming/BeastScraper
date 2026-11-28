"""Application settings loaded from environment variables or .env."""

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration for the BeastScraper API server."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8000
    api_key: str = ""
    cors_origins: str = "*"

    cache_db_path: Path = Path("data/cache.db")
    knowledge_db_path: Path = Path("data/knowledge.db")
    jobs_db_path: Path = Path("data/jobs.db")
    prices_db_path: Path = Path("data/prices.db")
    cache_ttl_seconds: int = 3600
    memory_cache_size: int = 256
    rate_limit_per_domain_rpm: int = 30

    playwright_headless: bool = True
    max_browser_contexts: int = 4
    request_timeout_seconds: int = 30
    default_max_retries: int = 2
    default_block_resources: bool = True
    max_crawl_pages: int = 25
    pdf_max_mb: int = 30

    searxng_url: str = ""
    github_token: str = ""

    proxies: str = ""
    proxy_template: str = ""
    proxy_file: str = ""
    proxies_premium_only: bool = False

    allow_private_urls: bool = False


@lru_cache
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
