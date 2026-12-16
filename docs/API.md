# DataHarvest REST API Documentation

Interactive OpenAPI documentation is available at `/docs` (Swagger UI) and `/redoc` when the server is running.

## Authentication

All `/api/v1/*` endpoints (except `/api/v1/health` and `/api/v1/auth/token`) require either:
- **Bearer JWT**: `Authorization: Bearer <token>` (obtained from `POST /api/v1/auth/token`)
- **API Key**: `X-API-Key: dh_...` (generated via `POST /api/v1/api-keys`)

### Obtain JWT
```http
POST /api/v1/auth/token
Content-Type: application/json

{"username": "admin", "password": "admin123"}
```

## Endpoints

### Crawl Sources
- `GET /api/v1/sources` — List all configured crawl sources.
- `POST /api/v1/sources` — Create a new crawl source (`engine`: `"static"` or `"playwright"`).
- `GET /api/v1/sources/{source_id}` — Fetch source configuration.
- `PATCH /api/v1/sources/{source_id}` — Update selectors, schedule, throttle, or active flag.
- `DELETE /api/v1/sources/{source_id}` — Delete source and cascade runs/items.
- `POST /api/v1/sources/{source_id}/run?inline=false` — Queue a Celery crawl job (`inline=true` executes synchronously and returns the completed `CrawlRun`).

### Enriched Items & Exports
- `GET /api/v1/items` — Paginated item query.
  - Query parameters: `source_id`, `run_id`, `min_price`, `max_price`, `currency`, `is_anomaly`, `include_duplicates` (default `false`), `search`, `sort_by` (`extracted_at` | `price_amount` | `title`), `sort_dir` (`asc` | `desc`), `page` (default `1`), `page_size` (1–200, default `25`).
- `GET /api/v1/exports/items?format=csv|json` — Streaming download (`text/csv` or `application/json`) supporting the same filter parameters as `GET /api/v1/items`.

### Change Detection
- `GET /api/v1/changes` — Paginated change events (`source_id`, `run_id`, `change_type`, `since`, `page`, `page_size`).
  - `change_type` values: `new`, `removed`, `price_changed`, `content_changed`, `layout_drift`.

### Monitoring & Proxies
- `GET /api/v1/monitoring/overview` — Aggregated metrics (active sources, run success rate %, valid items, anomalies, total bandwidth MB, healthy proxies).
- `GET /api/v1/monitoring/runs` — Paginated run history (`source_id`, `status`, `page`, `page_size`).
- `GET /api/v1/proxies` / `POST /api/v1/proxies` / `POST /api/v1/proxies/{id}/check` / `DELETE /api/v1/proxies/{id}` — Manage and health-check proxy endpoints.
- `GET /api/v1/api-keys` / `POST /api/v1/api-keys` / `DELETE /api/v1/api-keys/{id}` — Manage API keys.
