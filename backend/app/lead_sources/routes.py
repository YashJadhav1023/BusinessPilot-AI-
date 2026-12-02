"""/v1/integrations: connect IndiaMART / TradeIndia and sync their leads.

Credentials are write-only: they are encrypted on arrival and never returned.
"""

import uuid
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.audit import record
from app.auth.identity import Identity
from app.config import Settings
from app.db.models import Integration, WorkflowRun
from app.db.session import Database
from app.deps import get_db, get_settings_dep, require
from app.lead_sources import service
from app.security.crypto import CryptoError

router = APIRouter(prefix="/v1/integrations", tags=["integrations"])

PROVIDER_INFO = {
    "indiamart": {
        "label": "IndiaMART",
        "support": "official Lead Manager Pull API",
        "needs": "Paid IndiaMART seller account with the IM Leads API add-on",
    },
    "tradeindia": {
        "label": "TradeIndia",
        "support": "limited: verify with a real account",
        "needs": "TradeIndia seller account (My Inquiry API)",
    },
    "google": {
        "label": "Google Calendar",
        "support": "official Google OAuth (calendar.events, calendar.freebusy)",
        "needs": "Google account; server needs a Google OAuth client",
    },
}


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class IndiaMartConnect(_In):
    crm_key: str = Field(min_length=10, max_length=200)


class TradeIndiaConnect(_In):
    user_id: str = Field(min_length=1, max_length=50)
    profile_id: str = Field(min_length=1, max_length=50)
    api_key: str = Field(min_length=8, max_length=200)


class IntegrationOut(BaseModel):
    id: uuid.UUID
    provider: str
    label: str
    support: str
    status: str
    last_synced_at: datetime | None
    last_error: str | None
    created_at: datetime


class SyncOut(BaseModel):
    status: str
    fetched: int
    created: int
    duplicates: int
    skipped: int
    message: str | None


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    workflow_type: str
    status: str
    result_summary: dict[str, Any]
    error_code: str | None
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None


class Items[T](BaseModel):
    items: list[T]


def _out(i: Integration) -> IntegrationOut:
    info = PROVIDER_INFO[i.provider]
    return IntegrationOut(
        id=i.id,
        provider=i.provider,
        label=info["label"],
        support=info["support"],
        status=i.status,
        last_synced_at=i.last_synced_at,
        last_error=i.last_error,
        created_at=i.created_at,
    )


async def _connect(
    db: Database, settings: Settings, identity: Identity, provider: str, credentials: dict[str, str]
) -> Integration:
    try:
        blob = service.encrypt_credentials(settings, identity.tenant_id, provider, credentials)
    except CryptoError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Credential encryption is not configured on the server",
        ) from None
    async with db.for_identity(identity) as session:
        integration = await session.scalar(
            select(Integration).where(
                Integration.provider == provider, Integration.external_account_id == "default"
            )
        )
        if integration is None:
            integration = Integration(tenant_id=identity.tenant_id, provider=provider)
            session.add(integration)
        integration.access_token_ciphertext = blob
        integration.status = "connected"
        integration.last_error = None
        integration.display_name = PROVIDER_INFO[provider]["label"]
        await session.flush()
        await record(
            session,
            identity,
            "integration.connect",
            resource_type="integration",
            resource_id=integration.id,
            metadata={"provider": provider},
        )
        await session.refresh(integration)
    return integration


@router.get("", response_model=Items[IntegrationOut])
async def list_integrations(
    identity: Identity = Depends(require("crm:read")), db: Database = Depends(get_db)
) -> Items[IntegrationOut]:
    async with db.for_identity(identity) as session:
        rows = (await session.scalars(select(Integration).order_by(Integration.created_at))).all()
    return Items[IntegrationOut](items=[_out(r) for r in rows])


@router.post("/indiamart", response_model=IntegrationOut, status_code=status.HTTP_201_CREATED)
async def connect_indiamart(
    data: IndiaMartConnect,
    identity: Identity = Depends(require("integrations:manage")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> IntegrationOut:
    return _out(await _connect(db, settings, identity, "indiamart", {"crm_key": data.crm_key}))


@router.post("/tradeindia", response_model=IntegrationOut, status_code=status.HTTP_201_CREATED)
async def connect_tradeindia(
    data: TradeIndiaConnect,
    identity: Identity = Depends(require("integrations:manage")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> IntegrationOut:
    return _out(await _connect(db, settings, identity, "tradeindia", data.model_dump()))


@router.delete("/{integration_id}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(
    integration_id: uuid.UUID,
    request: Request,
    identity: Identity = Depends(require("integrations:manage")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    async with db.for_identity(identity) as session:
        found = await session.get(Integration, integration_id)
        provider = found.provider if found else None
    if provider == "google":
        from app.calendar import google_client

        transport = getattr(request.app.state, "google_transport", None)
        async with httpx.AsyncClient(timeout=10, transport=transport) as http:
            await google_client.revoke(db, settings, identity.tenant_id, http)
    async with db.for_identity(identity) as session:
        integration = await session.get(Integration, integration_id)
        if integration is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Integration not found")
        integration.status = "revoked"
        integration.access_token_ciphertext = None
        integration.refresh_token_ciphertext = None
        await record(
            session,
            identity,
            "integration.disconnect",
            resource_type="integration",
            resource_id=integration_id,
            metadata={"provider": integration.provider},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{integration_id}/sync", response_model=SyncOut)
async def sync_now(
    integration_id: uuid.UUID,
    request: Request,
    identity: Identity = Depends(require("crm:import")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> SyncOut:
    async with db.for_identity(identity) as session:
        if await session.get(Integration, integration_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Integration not found")
    transport = getattr(request.app.state, "lead_source_transport", None)
    async with httpx.AsyncClient(timeout=20, transport=transport) as http:
        try:
            summary = await service.sync_integration(
                db, settings, identity.tenant_id, integration_id, http, force=True
            )
        except service.TooSoon as exc:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc)) from None
    async with db.for_identity(identity) as session:
        await record(
            session,
            identity,
            "integration.sync",
            resource_type="integration",
            resource_id=integration_id,
            metadata={"status": summary.status, "created": summary.created},
        )
    return SyncOut(**summary.__dict__)


@router.get("/{integration_id}/runs", response_model=Items[RunOut])
async def list_runs(
    integration_id: uuid.UUID,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> Items[RunOut]:
    async with db.for_identity(identity) as session:
        if await session.get(Integration, integration_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Integration not found")
        rows = (
            await session.scalars(
                select(WorkflowRun)
                .where(WorkflowRun.input_summary["integration_id"].astext == str(integration_id))
                .order_by(WorkflowRun.created_at.desc())
                .limit(20)
            )
        ).all()
    return Items[RunOut](items=[RunOut.model_validate(r) for r in rows])
