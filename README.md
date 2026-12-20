# DataHarvest

Configurable web data extraction, change detection, quality enrichment, and API delivery platform built with Python, FastAPI, Celery, Playwright, BeautifulSoup, and PostgreSQL.

## Architecture

```mermaid
flowchart LR
    Beat["Celery Beat\n(Scheduler)"] -->|Enqueues due sources| Redis[("Redis\nBroker & Results")]
    Web["FastAPI Web & Portal\n(REST API + Ops UI)"] -->|Manual Run / API| Redis
    Redis --> Worker["Celery Worker"]

    Worker --> Engine["Crawl Engine"]
    Engine -->|Static HTML| Httpx["httpx + BeautifulSoup4"]
    Engine -->|JS-Rendered| Pool["Playwright Chromium Pool\n(Bounded Semaphore)"]
    Engine -->|Checks /robots.txt\n& Domain Throttle| Compliance["Compliance & Throttler"]
    Engine -->|Healthy Egress| Proxies["Proxy Pool"]

    Engine --> Quality["Quality Pipeline\n(Pydantic + Dedup + Anomaly)"]
    Quality --> Diff["Change Detector\n(Price, Content, Layout Drift)"]
    Diff --> PG[("PostgreSQL\nRuns, Items, Changes")]

    Web -->|Queries & Exports| PG
```

Detailed documentation:
- [Architecture, ER Diagram & Workflow](docs/ARCHITECTURE.md)
- [REST API Reference](docs/API.md) (plus interactive Swagger UI at `/docs` when running)
- [Internship Submission Guide, Demo, Limitations & Presentation Outline](docs/INTERNSHIP_SUBMISSION.md)

## Key Capabilities

- **Configurable Crawl Sources**: Define target URLs, `static` (`httpx` + `BeautifulSoup`) or `playwright` (headless Chromium browser pool) engines, fallback CSS selector chains, pagination selectors, schedules, and per-domain request throttling.
- **Compliance & Anti-Ban Controls**: Built-in `robots.txt` parsing/caching with `Crawl-delay` enforcement, per-domain rate limiting, headless browser context pooling, and proxy pool rotation with active health checks.
- **Change Detection**: Compares successive crawl runs per source to detect `new` listings, `removed` listings, `price_changed` (delta and percentage), `content_changed` (with `SequenceMatcher` similarity), and `layout_drift` (DOM container structural fingerprint).
- **Validation, Enrichment & Deduplication**: Pydantic v2 validation, currency/price normalization (US & EU formats), URL canonicalization, exact & fuzzy deduplication, and historical/IQR price anomaly detection.
- **Secured REST API & Exports**: JWT Bearer and `X-API-Key` authentication, paginated and filterable item/change endpoints, and streaming CSV/JSON exports.
- **Operations Console**: Web portal at `/` displaying run histories, success rates, bandwidth usage, proxy health, change events, and dataset exports.

## Quick Start (Docker Compose)

1. Optionally copy `.env.example` to `.env` to customize credentials and thresholds.
2. Build and start all services (`postgres`, `redis`, `web`, `worker`, `beat`):

```bash
docker compose up --build
```

3. Open `http://localhost:8000` and sign in with the default operator credentials from `.env.example` (`ehtesham` / `admin123`).

## Live Deployment & Operator Access

- **Backend API (Railway)**: `https://dataharvest-api-production.up.railway.app`
- **Operator Username**: `ehtesham`
- **Operator Password**: `admin123`

## Test Results & Pipeline Benchmark

Executed inside the `capstonproject2-web` container (`Python 3.11.18`):

- **Automated Test Suite** (`docker compose run --rm --no-deps web pytest -v`):
  - **21 passed, 0 failed in 1.55s**
  - Covers HTML fallback selector extraction & pagination, US/EU price parsing, URL canonicalization, exact + fuzzy deduplication, historical price anomaly detection, run-to-run change & layout drift detection, false-removal prevention on partial crawls, SSRF blocking, login rate limiting, proxy credential masking, CSV formula injection protection, JWT + API key authentication, paginated filtering, and CSV export.

- **Pipeline Throughput Benchmark** (500 HTML product cards extracted, enriched, deduplicated, and diffed):
  - `HtmlExtractor.extract` (500 nodes, 3 fields): `178.28 ms`
  - `enrich_raw_item` (Pydantic v2 + normalization + SHA-256): `11.07 ms`
  - `deduplicate_items` (hash/key + fuzzy `SequenceMatcher`): `587.81 ms`
  - `detect_run_changes` (500 vs 495 items): `0.11 ms`
  - **Total end-to-end processing**: `777.28 ms` (~643 items/sec)

## Local Development

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
pytest -v
```
