FROM python:3.11-slim-bookworm

WORKDIR /app

COPY pyproject.toml LICENSE README.md ./
COPY beast_scraper ./beast_scraper

# Playwright's bundled Node needs libatomic before --with-deps can run.
RUN apt-get update && \
    apt-get install -y --no-install-recommends libatomic1 && \
    pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir . && \
    playwright install --with-deps chromium && \
    rm -rf /var/lib/apt/lists/*

ENV HOST=0.0.0.0
ENV PORT=8000
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

EXPOSE 8000

CMD ["sh", "-c", "uvicorn beast_scraper.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
