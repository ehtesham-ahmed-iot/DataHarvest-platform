from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "dataharvest",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "dispatch-scheduled-crawls": {
            "task": "app.workers.tasks.dispatch_scheduled_crawls",
            "schedule": 60.0,
        },
        "check-proxy-health": {
            "task": "app.workers.tasks.check_proxy_health_task",
            "schedule": 300.0,
        },
    },
)
