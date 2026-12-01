"""Activities, consent records and the suppression list."""

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record
from app.auth.identity import Identity
from app.crm.normalize import normalize_email, normalize_phone
from app.db.models import Activity, ConsentRecord, Customer, Lead, SuppressionEntry
from app.db.session import Database
from app.deps import get_db, require

router = APIRouter(tags=["crm"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _Owner(_In):
    lead_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_owner(self) -> "_Owner":
        if self.lead_id is None and self.customer_id is None:
            raise ValueError("lead_id or customer_id is required")
        return self


class ActivityCreate(_Owner):
    activity_type: Literal["note", "call", "email", "meeting", "whatsapp", "visit"]
    summary: str = Field(min_length=1, max_length=4000)
    occurred_at: datetime | None = None


class ActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    lead_id: uuid.UUID | None
    customer_id: uuid.UUID | None
    created_by: uuid.UUID | None
    activity_type: str
    summary: str
    occurred_at: datetime


class ConsentCreate(_Owner):
    channel: Literal["whatsapp", "email", "sms", "phone", "social_dm"]
    purpose: str = Field(min_length=2, max_length=200)
    status: Literal["granted", "withdrawn", "unknown"]
    evidence_source: str | None = Field(default=None, max_length=200)
    evidence_reference: str | None = Field(default=None, max_length=500)
    captured_at: datetime | None = None


class ConsentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    lead_id: uuid.UUID | None
    customer_id: uuid.UUID | None
    channel: str
    purpose: str
    status: str
    evidence_source: str | None
    evidence_reference: str | None
    captured_at: datetime | None
    withdrawn_at: datetime | None
    created_at: datetime


class SuppressionCreate(_In):
    channel: Literal["all", "whatsapp", "email", "sms", "phone"]
    value_type: Literal["phone", "email"]
    value: str = Field(min_length=3, max_length=254)
    reason: str | None = Field(default=None, max_length=500)


class SuppressionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    channel: str
    value_type: str
    value_normalized: str
    reason: str | None
    created_at: datetime


class Items[T](BaseModel):
    items: list[T]


async def _check_owner(session: AsyncSession, data: _Owner) -> None:
    # Both lookups are RLS-scoped: another tenant's id reads as "not found".
    if data.lead_id and await session.get(Lead, data.lead_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    if data.customer_id and await session.get(Customer, data.customer_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")


# ---------------------------------------------------------------- activities


@router.get("/v1/activities", response_model=Items[ActivityOut])
async def list_activities(
    lead_id: uuid.UUID | None = None,
    customer_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> Items[ActivityOut]:
    stmt = select(Activity)
    if lead_id:
        stmt = stmt.where(Activity.lead_id == lead_id)
    if customer_id:
        stmt = stmt.where(Activity.customer_id == customer_id)
    async with db.for_identity(identity) as session:
        rows = (
            await session.scalars(stmt.order_by(Activity.occurred_at.desc()).limit(limit))
        ).all()
    return Items[ActivityOut](items=[ActivityOut.model_validate(r) for r in rows])


@router.post("/v1/activities", response_model=ActivityOut, status_code=status.HTTP_201_CREATED)
async def create_activity(
    data: ActivityCreate,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
) -> Activity:
    async with db.for_identity(identity) as session:
        await _check_owner(session, data)
        values = data.model_dump(exclude_none=True)
        activity = Activity(tenant_id=identity.tenant_id, created_by=identity.user_id, **values)
        session.add(activity)
        await session.flush()
        await session.refresh(activity)
    return activity


# ---------------------------------------------------------------- consent


@router.get("/v1/consents", response_model=Items[ConsentOut])
async def list_consents(
    lead_id: uuid.UUID | None = None,
    customer_id: uuid.UUID | None = None,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> Items[ConsentOut]:
    stmt = select(ConsentRecord)
    if lead_id:
        stmt = stmt.where(ConsentRecord.lead_id == lead_id)
    if customer_id:
        stmt = stmt.where(ConsentRecord.customer_id == customer_id)
    async with db.for_identity(identity) as session:
        rows = (
            await session.scalars(stmt.order_by(ConsentRecord.created_at.desc()).limit(200))
        ).all()
    return Items[ConsentOut](items=[ConsentOut.model_validate(r) for r in rows])


@router.post("/v1/consents", response_model=ConsentOut, status_code=status.HTTP_201_CREATED)
async def create_consent(
    data: ConsentCreate,
    identity: Identity = Depends(require("consent:write")),
    db: Database = Depends(get_db),
) -> ConsentRecord:
    async with db.for_identity(identity) as session:
        await _check_owner(session, data)
        values = data.model_dump()
        if data.status == "granted" and values["captured_at"] is None:
            values["captured_at"] = datetime.now(UTC)
        if data.status == "withdrawn":
            values["withdrawn_at"] = datetime.now(UTC)
        consent = ConsentRecord(tenant_id=identity.tenant_id, **values)
        session.add(consent)
        await session.flush()
        await record(
            session,
            identity,
            "consent.create",
            resource_type="consent_record",
            resource_id=consent.id,
            metadata={"channel": data.channel, "status": data.status},
        )
        await session.refresh(consent)
    return consent


@router.post("/v1/consents/{consent_id}/withdraw", response_model=ConsentOut)
async def withdraw_consent(
    consent_id: uuid.UUID,
    identity: Identity = Depends(require("consent:write")),
    db: Database = Depends(get_db),
) -> ConsentRecord:
    async with db.for_identity(identity) as session:
        consent = await session.get(ConsentRecord, consent_id)
        if consent is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Consent record not found")
        if consent.withdrawn_at is None:
            consent.status = "withdrawn"
            consent.withdrawn_at = datetime.now(UTC)
            await record(
                session,
                identity,
                "consent.withdraw",
                resource_type="consent_record",
                resource_id=consent_id,
            )
        await session.flush()
    return consent


# ---------------------------------------------------------------- suppression list


@router.get("/v1/suppressions", response_model=Items[SuppressionOut])
async def list_suppressions(
    identity: Identity = Depends(require("crm:read")), db: Database = Depends(get_db)
) -> Items[SuppressionOut]:
    async with db.for_identity(identity) as session:
        rows = (
            await session.scalars(
                select(SuppressionEntry).order_by(SuppressionEntry.created_at.desc()).limit(1000)
            )
        ).all()
    return Items[SuppressionOut](items=[SuppressionOut.model_validate(r) for r in rows])


@router.post("/v1/suppressions", response_model=SuppressionOut, status_code=status.HTTP_201_CREATED)
async def create_suppression(
    data: SuppressionCreate,
    identity: Identity = Depends(require("suppression:write")),
    db: Database = Depends(get_db),
) -> SuppressionEntry:
    value = (
        normalize_phone(data.value) if data.value_type == "phone" else normalize_email(data.value)
    )
    if not value or (data.value_type == "email" and "@" not in value):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid phone or email")
    try:
        async with db.for_identity(identity) as session:
            entry = SuppressionEntry(
                tenant_id=identity.tenant_id,
                channel=data.channel,
                value_type=data.value_type,
                value_normalized=value,
                reason=data.reason,
                created_by=identity.user_id,
            )
            session.add(entry)
            await session.flush()
            if data.channel == "all":
                column = Lead.phone_normalized if data.value_type == "phone" else Lead.email
                await session.execute(
                    update(Lead).where(column == value).values(status="suppressed")
                )
            await record(
                session,
                identity,
                "suppression.create",
                resource_type="suppression_entry",
                resource_id=entry.id,
                metadata={"channel": data.channel, "value_type": data.value_type},
            )
            await session.refresh(entry)
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Already on the suppression list") from None
    return entry


@router.delete("/v1/suppressions/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_suppression(
    entry_id: uuid.UUID,
    identity: Identity = Depends(require("suppression:write")),
    db: Database = Depends(get_db),
) -> Response:
    async with db.for_identity(identity) as session:
        entry = await session.get(SuppressionEntry, entry_id)
        if entry is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Suppression entry not found")
        await session.delete(entry)
        await record(
            session,
            identity,
            "suppression.delete",
            resource_type="suppression_entry",
            resource_id=entry_id,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
