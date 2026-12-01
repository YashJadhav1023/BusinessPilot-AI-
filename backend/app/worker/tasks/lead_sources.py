"""Periodic marketplace lead sync (Celery beat -> leads queue)."""

import asyncio

from app.config import get_settings
from app.db.session import Database
from app.lead_sources.service import sync_all
from app.worker.celery_app import celery_app


async def _run() -> dict[str, int]:
    settings = get_settings()
    db = Database(settings.DATABASE_URL, null_pool=True)
    try:
        return await sync_all(db, settings)
    finally:
        await db.dispose()


@celery_app.task(name="app.worker.tasks.lead_sources.sync_all_sources")
def sync_all_sources() -> dict[str, int]:
    return asyncio.run(_run())
