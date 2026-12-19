# Deploying DataHarvest Backend on Render(Alternate)

This repository includes a [render.yaml](../render.yaml) Blueprint that provisions:
- **PostgreSQL** (`dataharvest-db`)
- **Redis / Key Value** (`dataharvest-redis`)
- **FastAPI Web Service** (`dataharvest-api`) with automatic `alembic upgrade head` on startup and `/api/v1/health` health checks
- **Celery Worker** (`dataharvest-worker`) for background crawl execution

## Option A — Blueprint Deploy (Recommended)

1. Go to [https://dashboard.render.com/blueprints](https://dashboard.render.com/blueprints) and click **New Blueprint Instance**.
2. Select **`ehtesham-ahmed-iot/DataHarvest-platform`**.
3. Render reads `render.yaml` and creates the database, Redis, API service, and worker.
   - *(Note: If you want a free-only deploy without a paid `starter` background worker, remove the `dataharvest-worker` block from `render.yaml` — manual `Run Inline` crawls in the UI still run inside `dataharvest-api`.)*
4. Wait for `dataharvest-api` to show **Live** (e.g. `https://dataharvest-api.onrender.com`).

## Option B — Manual Docker Web Service (Free Tier)

1. Create a free **PostgreSQL** database on Render and copy its **Internal Database URL**.
2. Create a **Web Service** from `ehtesham-ahmed-iot/DataHarvest-platform` with **Language: Docker**.
3. Set Environment Variables:
   - `DATABASE_URL`: your Render PostgreSQL URL (`postgres://...` is automatically converted to `postgresql+psycopg://...`)
   - `REDIS_URL`: optional Render Key Value URL (if omitted, login rate limiting and domain throttling fall back to in-memory mode)
   - `SECRET_KEY`: any random 32+ character string
   - `API_KEY_HASH_SALT`: any random string
   - `ADMIN_USERNAME`: `admin`
   - `ADMIN_PASSWORD`: your chosen operator password

## Connect Your Vercel Frontend

1. Open your deployed Vercel URL (`https://*.vercel.app`).
2. In the sidebar **Operator Sign In** card:
   - **Username**: `admin`
   - **Password**: your configured `ADMIN_PASSWORD` (default `admin123`)
   - **API URL**: `https://dataharvest-api.onrender.com`
3. Click **Log in**.
