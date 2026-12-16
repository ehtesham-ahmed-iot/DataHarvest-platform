from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db.models import CrawlRun, CrawlSource
from app.db.session import SessionLocal
from app.services.crawl_runner import execute_crawl_run
from app.services.proxy_health import check_all_proxies
from app.workers.celery_app import celery_app


@celery_app.task(name="app.workers.tasks.run_crawl_job")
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
                    CrawlSource.schedule_minutes > 0,
                    (CrawlSource.next_run_at.is_(None)) | (CrawlSource.next_run_at <= now),
                )
            ).all()
        )
        for source in due_sources:
            run = CrawlRun(source_id=source.id, status="queued")
            db.add(run)
            source.next_run_at = now + timedelta(minutes=source.schedule_minutes)
            db.commit()
            db.refresh(run)
            run_crawl_job.delay(source.id, run.id)
            dispatched += 1
    return dispatched


@celery_app.task(name="app.workers.tasks.check_proxy_health_task")
def check_proxy_health_task() -> int:
    with SessionLocal() as db:
        return check_all_proxies(db)
