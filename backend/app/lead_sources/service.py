"""Connect marketplace accounts and pull their leads into the CRM.

Flow per sync: decrypt the tenant's key -> call the marketplace in a time window ->
create_lead() for each record (dedupe by source + UNIQUE_QUERY_ID, phone, email, name+city;
suppression list applied) -> record a workflow_runs row and the new window end.
Every step runs inside the tenant's own RLS context.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import structlog
from sqlalchemy import select

from app.config import Settings
from app.db.models import Integration, WorkflowRun
from app.db.session import Database
from app.lead_sources import indiamart, tradeindia
from app.lead_sources.base import FetchResult, ProviderError
from app.leads.service import create_lead
from app.security.crypto import decrypt, encrypt

log = structlog.get_logger(__name__)

PROVIDERS = ("indiamart", "tradeindia")
SCHEDULER_SERVICE = "lead_sync"


class TooSoon(Exception):
    pass


@dataclass
class SyncSummary:
    status: str  # succeeded | rate_limited | failed | skipped
    fetched: int = 0
    created: int = 0
    duplicates: int = 0
    skipped: int = 0
    message: str | None = None


def encrypt_credentials(
    settings: Settings, tenant_id: uuid.UUID, provider: str, credentials: dict[str, str]
) -> bytes:
    return encrypt(
        settings.TOKEN_ENCRYPTION_KEY,
        json.dumps(credentials),
        tenant_id=tenant_id,
        provider=provider,
    )


def _credentials(settings: Settings, integration: Integration) -> dict[str, str]:
    if integration.access_token_ciphertext is None:
        raise ProviderError("auth", "No credentials stored; reconnect this source")
    data: dict[str, str] = json.loads(
        decrypt(
            settings.TOKEN_ENCRYPTION_KEY,
            integration.access_token_ciphertext,
            tenant_id=integration.tenant_id,
            provider=integration.provider,
        )
    )
    return data


async def _fetch(
    settings: Settings, http: httpx.AsyncClient, integration: Integration, now: datetime
) -> tuple[FetchResult, datetime]:
    creds = _credentials(settings, integration)
    last = integration.metadata_.get("last_end_time")
    last_end = datetime.fromisoformat(last) if last else None
    if integration.provider == "indiamart":
        start, end = indiamart.window(last_end, now)
        result = await indiamart.fetch(
            http, settings.INDIAMART_API_URL, creds["crm_key"], start, end
        )
    else:
        start, end = tradeindia.window(last_end, now)
        result = await tradeindia.fetch(http, settings.TRADEINDIA_API_URL, creds, start, end)
    return result, end


async def sync_integration(
    db: Database,
    settings: Settings,
    tenant_id: uuid.UUID,
    integration_id: uuid.UUID,
    http: httpx.AsyncClient,
    *,
    force: bool = False,
) -> SyncSummary:
    """Pull new leads for one integration. tenant_id must come from verified identity or
    from the scheduler's own listing; RLS hides other tenants' rows either way."""
    now = datetime.now(UTC)
    async with db.transaction(tenant_id=tenant_id) as session:
        integration = await session.get(Integration, integration_id, with_for_update=True)
        if (
            integration is None
            or integration.status != "connected"
            or integration.provider not in PROVIDERS
        ):
            return SyncSummary("skipped", message="Integration not found or not a lead source")
        min_gap = timedelta(seconds=settings.LEAD_SYNC_INTERVAL_SECONDS)
        if integration.last_synced_at and now - integration.last_synced_at < min_gap:
            if force:
                raise TooSoon("Synced less than 5 minutes ago; try again shortly")
            return SyncSummary("skipped", message="Synced recently")
        run = WorkflowRun(
            tenant_id=tenant_id,
            workflow_type=f"lead_sync.{integration.provider}",
            status="running",
            started_at=now,
            input_summary={"integration_id": str(integration_id)},
        )
        session.add(run)
        try:
            result, window_end = await _fetch(settings, http, integration, now)
        except ProviderError as exc:
            run.status, run.finished_at = "failed", datetime.now(UTC)
            run.error_code, run.error_message = exc.kind, exc.message
            integration.last_error = exc.message
            if exc.kind == "auth":
                integration.status = "error"
            if exc.kind != "rate_limited":
                integration.last_synced_at = now
            return SyncSummary(
                "rate_limited" if exc.kind == "rate_limited" else "failed", message=exc.message
            )
        created = duplicates = 0
        for fields in result.leads:
            _, dedupe = await create_lead(session, tenant_id, fields)
            if dedupe.is_duplicate:
                duplicates += 1
            else:
                created += 1
        summary = SyncSummary("succeeded", len(result.leads), created, duplicates, result.skipped)
        run.status, run.finished_at = "succeeded", datetime.now(UTC)
        run.result_summary = {
            "fetched": summary.fetched,
            "created": created,
            "duplicates": duplicates,
            "skipped": result.skipped,
        }
        integration.last_synced_at = now
        integration.last_error = None
        integration.metadata_ = {**integration.metadata_, "last_end_time": window_end.isoformat()}
        log.info(
            "lead_sync_done",
            tenant_id=str(tenant_id),
            provider=integration.provider,
            created=created,
            duplicates=duplicates,
        )
        return summary


async def list_connected(db: Database) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Scheduler-only cross-tenant read: (tenant_id, integration_id) of connected sources.
    Uses the narrow integrations_scheduler_list policy; reads no credentials."""
    async with db.transaction(service=SCHEDULER_SERVICE) as session:
        rows = (
            await session.execute(
                select(Integration.tenant_id, Integration.id).where(
                    Integration.status == "connected", Integration.provider.in_(PROVIDERS)
                )
            )
        ).all()
    return [(t, i) for t, i in rows]


async def sync_all(
    db: Database, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> dict[str, Any]:
    totals = {"integrations": 0, "created": 0, "failed": 0}
    async with httpx.AsyncClient(timeout=20, transport=transport) as http:
        for tenant_id, integration_id in await list_connected(db):
            totals["integrations"] += 1
            try:
                summary = await sync_integration(db, settings, tenant_id, integration_id, http)
            except Exception:
                log.exception("lead_sync_error", tenant_id=str(tenant_id))
                totals["failed"] += 1
                continue
            totals["created"] += summary.created
            if summary.status == "failed":
                totals["failed"] += 1
    return totals
