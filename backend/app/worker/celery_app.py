"""Celery application. Queue names follow blueprint section 13.3."""

from celery import Celery
from kombu import Queue

from app.config import get_settings

QUEUES = ("default", "leads", "ai", "social", "comments", "calendar", "messaging", "media")

settings = get_settings()

celery_app = Celery(
    "businesspilot",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND or None,
    include=["app.worker.tasks.leads", "app.worker.tasks.lead_sources"],
)
celery_app.conf.update(
    task_default_queue="default",
    task_queues=[Queue(name) for name in QUEUES],
    task_routes={
        "app.worker.tasks.leads.*": {"queue": "leads"},
        "app.worker.tasks.lead_sources.*": {"queue": "leads"},
    },
    # One beat process (compose `scheduler`) triggers the marketplace sync.
    beat_schedule={
        "sync-marketplace-leads": {
            "task": "app.worker.tasks.lead_sources.sync_all_sources",
            "schedule": float(settings.LEAD_SYNC_INTERVAL_SECONDS),
            "options": {"expires": settings.LEAD_SYNC_INTERVAL_SECONDS - 10},
        }
    },
    task_always_eager=settings.CELERY_TASK_ALWAYS_EAGER,
    task_eager_propagates=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Kolkata",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
)

# `celery -A app.worker.celery_app` looks for `app` or `celery` in this module.
app = celery_app
