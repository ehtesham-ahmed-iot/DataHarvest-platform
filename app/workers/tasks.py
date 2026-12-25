from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.db.models import CrawlRun, CrawlSource
from app.db.session import SessionLocal
from app.services.crawl_runner import execute_crawl_run
from app.services.proxy_health import check_all_proxies
from app.workers.celery_app import celery_app
from app.workers.orchestrator import compute_next_run_at


def compute_schedule_minutes(preset: str, custom_minutes: int) -> int:
    mapping = {
        "manual": 0,
        "hourly": 60,
        "daily": 1440,
        "weekly": 10080,
        "cron": 0,
    }
    return mapping.get(preset, max(0, custom_minutes))


@celery_app.task(
    name="app.workers.tasks.run_crawl_job",
    autoretry_for=(OperationalError, ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=120,
    retry_jitter=True,
    max_retries=3,
)
def run_crawl_job(source_id: int, run_id: int | None = None) -> dict[str, int | str]:
    with SessionLocal() as db:
        run = execute_crawl_run(db, source_id=source_id, run_id=run_id)
        return {"run_id": run.id, "status": run.status, "items_valid": run.items_valid}


@celery_app.task(name="app.workers.tasks.dispatch_scheduled_crawls")
def dispatch_scheduled_crawls() -> int:
    now = datetime.now(timezone.utc)
    dispatched = 0
    with SessionLocal() as db:
        due_sources = list(
            db.scalars(
                select(CrawlSource).where(
                    CrawlSource.is_active.is_(True),
                    CrawlSource.is_paused.is_(False),
                    (CrawlSource.schedule_minutes > 0) | (CrawlSource.cron_expression.is_not(None)),
                    (CrawlSource.next_run_at.is_(None)) | (CrawlSource.next_run_at <= now),
                )
            ).all()
        )
        for source in due_sources:
            if not source.allow_concurrent_runs:
                active_run = db.scalar(
                    select(CrawlRun).where(
                        CrawlRun.source_id == source.id,
                        CrawlRun.status.in_(["queued", "running"]),
                    )
                )
                if active_run is not None:
                    continue

            run = CrawlRun(source_id=source.id, status="queued")
            db.add(run)
            source.next_run_at = compute_next_run_at(
                schedule_preset=source.schedule_preset,
                schedule_minutes=source.schedule_minutes,
                cron_expression=source.cron_expression,
                base_time=now,
            )
            db.commit()
            db.refresh(run)
            run_crawl_job.delay(source.id, run.id)
            dispatched += 1
    return dispatched


@celery_app.task(
    name="app.workers.tasks.check_proxy_health_task",
    autoretry_for=(OperationalError, ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=60,
    max_retries=2,
)
def check_proxy_health_task() -> int:
    with SessionLocal() as db:
        return check_all_proxies(db)
