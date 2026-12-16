# DataHarvest Architecture

## System Overview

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

## Core Components

1. **Scheduler & Worker (`app/workers/`)**
   - `dispatch_scheduled_crawls` runs every 60 seconds via Celery Beat, selects `CrawlSource` rows where `next_run_at <= now()`, creates a `CrawlRun(status="queued")`, and dispatches `run_crawl_job`.
   - `check_proxy_health_task` runs every 300 seconds to probe active proxies and update latency/health status.

2. **Crawler Engine (`app/crawler/`)**
   - `RobotsComplianceChecker`: Caches `/robots.txt` per origin (1-hour TTL) and enforces `Crawl-delay` and disallow rules.
   - `DomainThrottler`: Enforces per-domain spacing (`max(source.throttle_seconds, robots_crawl_delay)`).
   - `PlaywrightBrowserPool`: Manages headless Chromium contexts under an `asyncio.Semaphore`, optionally aborts image/media/font requests to reduce bandwidth, and records response payload bytes.
   - `HtmlExtractor`: Evaluates fallback CSS selector chains (`selector::attr(name)` or text) and computes a deterministic `dom_fingerprint` from the first 5 matched item containers to detect layout shifts.

3. **Data Quality & Change Detection (`app/quality/`)**
   - `enrich_raw_item`: Validates fields with Pydantic v2 (`RawScrapedItem`), normalizes US/EU price strings into `Decimal` + ISO currency code, strips tracking parameters (`utm_*`, `fbclid`, `gclid`, `ref`), and computes `item_key` and `content_hash`.
   - `deduplicate_items`: Flags exact `item_key`/`content_hash` duplicates and near-duplicate titles (`SequenceMatcher >= 0.92` with matching price).
   - `detect_anomalies`: Flags non-positive prices, historical price shifts `>= 50%`, and statistical outliers above `Q3 + 3 * IQR` (for runs with `>= 5` priced items).
   - `detect_run_changes`: Diffs the current run against the previous completed run for the same source, emitting `new`, `removed`, `price_changed`, `content_changed`, and `layout_drift` events.

4. **Data Model (`app/db/models.py`)**
   - `crawl_sources`: Target URLs, engine (`static` | `playwright`), selector config, schedule, throttle, and `last_dom_fingerprint`.
   - `crawl_runs`: Execution telemetry (`status`, `duration_ms`, `pages_crawled`, `bytes_downloaded`, `items_extracted`, `items_valid`, `items_deduplicated`, `anomalies_detected`, `changes_detected`, `layout_drift_detected`).
   - `crawled_items`: Normalized items with validation, duplicate, and anomaly flags.
   - `change_events`: Historical diff log across runs.
   - `proxy_endpoints` & `api_keys` & `users`: Infrastructure health and access control.
