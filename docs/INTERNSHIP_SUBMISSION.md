# DataHarvest — Internship Submission Guide

## Working Demonstration Instructions

1. Start all services:
   ```bash
   docker compose up --build
   ```
2. Open `http://localhost:8000/` and sign in via the sidebar (`admin` / `admin123` from `.env.example`).
3. **Website Analysis & Extraction**:
   - Open **Web Scraper**, paste `https://books.toscrape.com/`, and click **Analyze Website**.
   - Inspect the detected `static` engine, `robots.txt` status, detected fields, and 10 preview records.
   - Enter a crawler name, select fields, and click **Save & Run Now**.
4. **Live Monitoring & Results**:
   - Watch **Live Crawl Monitor** update pages, extracted/valid counts, and execution logs in real time.
   - Click **View Dataset** to inspect normalized prices, currencies, availability, and export filtered CSV/JSON files.
5. **Dynamic JS Crawling**:
   - Analyze `https://quotes.toscrape.com/js/` in **Web Scraper** to verify automatic `playwright` detection and headless Chromium extraction.
6. **API & Swagger**:
   - Open `http://localhost:8000/docs` to test JWT / `X-API-Key` endpoints directly.

## Known Limitations

- **Anti-Bot / CAPTCHA / Authenticated Sites**: By design, DataHarvest respects `robots.txt`, HTTP `401`/`403`/`429`, and anti-bot challenges (e.g., Cloudflare Turnstile, reCAPTCHA) without attempting to bypass them.
- **Single-Node Docker Default**: The default `docker-compose.yml` runs one `worker` container with concurrency 2; horizontal scaling requires adding worker replicas sharing the same PostgreSQL and Redis instances.
- **Fuzzy Deduplication Complexity**: `SequenceMatcher` pairwise comparison is O(n^2) within a single run's item list; for runs exceeding tens of thousands of items, blocking by token/prefix or MinHash/LSH would be needed.
- **Default Development Credentials**: `.env.example` provides `admin` / `admin123` for local evaluation; production deployments must override `SECRET_KEY`, `API_KEY_HASH_SALT`, and `ADMIN_PASSWORD`.

## 10-Minute Presentation Outline

1. **Problem Statement (1.5 min)**: Why ad-hoc scrapers break when layouts shift, produce unvalidated duplicate data, and lack historical auditability.
2. **System Architecture (2 min)**: FastAPI + PostgreSQL + Redis + Celery Beat/Worker + Playwright Chromium pool + `robots.txt` & SSRF controls.
3. **Key Engineering Features (2.5 min)**:
   - Automatic URL analyzer (static vs JS detection, JSON-LD, repeated CSS pattern discovery).
   - Distributed Redis per-domain throttling, exponential backoff, `Retry-After`, and safe cancellation.
   - Pydantic v2 enrichment, raw vs cleaned transparency, fuzzy deduplication, and IQR/historical anomaly detection.
   - Run-to-run change detection with false-removal protection on partial/failed runs.
4. **Live Demo (2.5 min)**: Analyze `books.toscrape.com` & `quotes.toscrape.com/js/`, monitor live crawl, inspect Change Detection & Data Quality, export CSV.
5. **Test Results, Challenges & Future Work (1.5 min)**: Automated pytest results, throughput benchmark, SSRF/CSV-injection hardening, and future MinHash/webhook alerting.

## Individual Reflection Template

> Complete the sections below in your own words based on your experience working on DataHarvest:

- **What I built and owned**: _[Describe the modules, endpoints, or UI workflows you focused on]_
- **Technical challenge I solved**: _[Describe a real bug or design trade-off, e.g., Playwright Debian dependency mapping, preventing false removals on partial crawls, or SSRF protection]_
- **What I learned about production Python systems**: _[Reflect on Celery/Redis async task orchestration, Alembic migrations, Pydantic validation, and security hardening]_
- **What I would improve next**: _[Describe next steps such as webhook alerts on price/layout changes or S3 export targets]_
