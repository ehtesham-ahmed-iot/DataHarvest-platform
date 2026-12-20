# DataHarvest Architecture & Data Model

## 1. System Architecture Diagram

```mermaid
flowchart LR
    Beat["Celery Beat\n(Scheduler)"] -->|Enqueues due sources| Redis[("Redis\nBroker & Throttle")]
    Web["FastAPI Web & Portal\n(REST API + 12-Page SaaS UI)"] -->|Analyze / Manual Run / Cancel| Redis
    Redis --> Worker["Celery Worker"]

    Worker --> Engine["Crawl Engine\n(Retries + Retry-After + Cancel)"]
    Engine -->|Static HTML| Httpx["httpx + BeautifulSoup4"]
    Engine -->|JS-Rendered| Pool["Playwright Chromium Pool\n(Bounded Semaphore + SSRF Filter)"]
    Engine -->|robots.txt + Distributed Lock| Compliance["Compliance & Redis Throttler"]
    Engine -->|Healthy Egress| Proxies["Proxy Pool"]

    Engine --> Quality["Quality Pipeline\n(Pydantic + Dedup + Anomaly)"]
    Quality --> Diff["Change Detector\n(Price, Content, Avail, Layout Drift)"]
    Diff --> PG[("PostgreSQL\nRuns, Items, Changes, Logs")]

    Web -->|Queries & CSV/JSON Exports| PG
```

## 2. Database Relationship Diagram

```mermaid
erDiagram
    USERS {
        int id PK
        string username UK
        string password_hash
        bool is_active
        datetime created_at
    }
    API_KEYS {
        int id PK
        string name
        string key_prefix
        string key_hash UK
        bool is_active
        datetime last_used_at
    }
    PROXY_ENDPOINTS {
        int id PK
        string label
        string url UK
        bool is_active
        bool is_healthy
        float avg_latency_ms
        int success_count
        int failure_count
    }
    CRAWL_SOURCES {
        int id PK
        string name UK
        string base_url
        string engine
        string extraction_mode
        string item_selector
        json field_selectors
        string schedule_preset
        int schedule_minutes
        bool is_paused
        bool layout_broken
        string last_dom_fingerprint
        datetime next_run_at
    }
    CRAWL_RUNS {
        int id PK
        int source_id FK
        int proxy_id FK
        string status
        string current_url
        bool cancel_requested
        int pages_crawled
        int items_extracted
        int items_valid
        int items_deduplicated
        int anomalies_detected
        int changes_detected
        int error_count
        bigint bytes_downloaded
        json execution_logs
    }
    CRAWLED_ITEMS {
        int id PK
        int run_id FK
        int source_id FK
        string item_key
        string content_hash
        string title
        string url
        decimal price_amount
        string currency
        string availability
        json raw_data
        bool is_valid
        bool is_duplicate
        bool is_anomaly
    }
    CHANGE_EVENTS {
        int id PK
        int source_id FK
        int run_id FK
        int previous_run_id FK
        string item_key
        string source_url
        string change_type
        string old_value
        string new_value
        decimal price_delta
        float price_pct_change
    }

    CRAWL_SOURCES ||--o{ CRAWL_RUNS : schedules
    PROXY_ENDPOINTS ||--o{ CRAWL_RUNS : routes
    CRAWL_RUNS ||--o{ CRAWLED_ITEMS : produces
    CRAWL_SOURCES ||--o{ CRAWLED_ITEMS : owns
    CRAWL_RUNS ||--o{ CHANGE_EVENTS : detects
    CRAWL_SOURCES ||--o{ CHANGE_EVENTS : tracks
```

## 3. Data Extraction Workflow Diagram

```mermaid
flowchart TD
    A["Submit Target URL"] --> B["SSRF & DNS Validation"]
    B --> C["robots.txt Compliance Check"]
    C -->|Disallowed| D["Report Restriction / Blocked"]
    C -->|Allowed| E["Fetch via httpx (Static) or Playwright (JS)"]
    E --> F["Extract JSON-LD, Meta & Repeated CSS Patterns"]
    F --> G["Preview & Select Fields"]
    G --> H["Save Reusable CrawlSource"]
    H --> I["Celery Worker / Inline Execution"]
    I --> J["Pydantic Validation & Raw/Clean Enrichment"]
    J --> K["Exact + Fuzzy Deduplication"]
    K --> L["Historical & IQR Anomaly Detection"]
    L --> M["Snapshot Diffing (New, Removed, Price, Content, Avail, Layout)"]
    M --> N["PostgreSQL Storage + Live Monitor + CSV/JSON Exports"]
```

## 4. Deployment Architecture (Vercel + Railway / Docker Compose / Render)

- **Frontend (Vercel)**: Serves the static 12-page Operations Console (`app/web/templates/dashboard.html`, `app/web/static/*`) via `vercel.json` and connects to the backend API over HTTPS.
- **Backend & Database (Railway)**: Runs the FastAPI + Playwright Docker container (`Dockerfile`) with managed PostgreSQL (`https://dataharvest-api-production.up.railway.app`).
- **Local / Alternative Deployments**:
  - **Docker Compose (`docker-compose.yml`)**: Full 5-service stack (`web`, `worker`, `beat`, `postgres`, `redis`).
  - **Render (`render.yaml`)**: Alternative Blueprint configuration for PostgreSQL, Redis, and FastAPI Docker Web Service.
