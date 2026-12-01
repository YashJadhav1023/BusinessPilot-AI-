"""Lead-queue tasks. Each task opens its own engine and sets tenant context per transaction."""

import asyncio
import uuid

from app.config import get_settings
from app.db.session import Database
from app.leads.importer import process_import
from app.worker.celery_app import celery_app


async def _run_import(tenant_id: str, job_id: str) -> str:
    settings = get_settings()
    db = Database(settings.DATABASE_URL, null_pool=True)
    try:
        return await process_import(
            db, uuid.UUID(tenant_id), uuid.UUID(job_id), settings.MAX_IMPORT_ROWS
        )
    finally:
        await db.dispose()


@celery_app.task(name="app.worker.tasks.leads.process_import_job", acks_late=True)
def process_import_job(tenant_id: str, job_id: str) -> str:
    return asyncio.run(_run_import(tenant_id, job_id))
