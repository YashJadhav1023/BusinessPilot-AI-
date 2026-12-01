"""/v1/leads: leads, pipeline counts, CSV import and export."""

import uuid
from datetime import UTC, datetime
from typing import Literal

import structlog
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import Select, func, or_, select

from app.audit import record
from app.auth.identity import Identity
from app.common.csv_safe import to_csv
from app.common.pagination import MAX_LIMIT, page, paginate
from app.common.patch import PatchModel
from app.common.search import contains_pattern
from app.config import Settings
from app.crm.normalize import company_key, normalize_email, normalize_phone
from app.db.models import Customer, ImportJob, Lead
from app.db.session import Database
from app.deps import get_db, get_settings_dep, require
from app.leads.service import LEAD_STATUSES, LeadFields, create_lead

router = APIRouter(prefix="/v1/leads", tags=["leads"])
log = structlog.get_logger(__name__)

LeadStatus = Literal[
    "new", "qualified", "contacted", "interested", "quoted", "won", "lost", "suppressed"
]
PIN = r"^[0-9]{6}$"
EXPORT_COLUMNS = [
    "company_name",
    "contact_name",
    "phone",
    "email",
    "city",
    "state",
    "pin_code",
    "business_type",
    "source",
    "source_reference",
    "status",
    "score",
    "notes",
]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LeadCreate(_In):
    company_name: str = Field(min_length=2, max_length=160)
    source: str = Field(min_length=1, max_length=80)
    contact_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    city: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=80)
    pin_code: str | None = Field(default=None, pattern=PIN)
    business_type: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)
    source_reference: str | None = Field(default=None, max_length=200)


class LeadPatch(PatchModel):
    not_nullable = ("company_name", "status")
    company_name: str | None = Field(default=None, min_length=2, max_length=160)
    contact_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    city: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=80)
    pin_code: str | None = Field(default=None, pattern=PIN)
    business_type: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)
    status: LeadStatus | None = None
    customer_id: uuid.UUID | None = None


class LeadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    customer_id: uuid.UUID | None
    company_name: str
    contact_name: str | None
    phone: str | None
    email: str | None
    city: str | None
    state: str | None
    pin_code: str | None
    business_type: str | None
    source: str
    source_reference: str | None
    status: str
    score: int | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class DedupeOut(BaseModel):
    is_duplicate: bool
    matched_on: str | None
    existing_lead_id: uuid.UUID | None


class LeadCreated(BaseModel):
    lead: LeadOut
    dedupe: DedupeOut


class LeadPage(BaseModel):
    items: list[LeadOut]
    next_cursor: str | None


class Pipeline(BaseModel):
    counts: dict[str, int]


class ImportJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    kind: str
    source: str
    filename: str | None
    status: str
    total_rows: int
    created_count: int
    duplicate_count: int
    error_count: int
    errors: list[dict[str, object]]
    created_at: datetime
    finished_at: datetime | None


def _filtered(
    status_: str | None, q: str | None, city: str | None, source: str | None
) -> Select[Lead]:
    stmt = select(Lead)
    if status_:
        stmt = stmt.where(Lead.status == status_)
    if q:
        like = contains_pattern(q)
        stmt = stmt.where(
            or_(
                *(
                    c.ilike(like, escape="\\")
                    for c in (Lead.company_name, Lead.contact_name, Lead.email, Lead.phone)
                )
            )
        )
    if city:
        stmt = stmt.where(func.lower(Lead.city) == city.strip().lower())
    if source:
        stmt = stmt.where(Lead.source == source)
    return stmt


@router.get("", response_model=LeadPage)
async def list_leads(
    status_: LeadStatus | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=160),
    city: str | None = Query(default=None, max_length=80),
    source: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=20, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> LeadPage:
    stmt = paginate(_filtered(status_, q, city, source), Lead, cursor, limit)
    async with db.for_identity(identity) as session:
        rows = list((await session.scalars(stmt)).all())
    items, nxt = page(rows, limit)
    return LeadPage(items=[LeadOut.model_validate(r) for r in items], next_cursor=nxt)


@router.get("/pipeline", response_model=Pipeline)
async def pipeline(
    identity: Identity = Depends(require("crm:read")), db: Database = Depends(get_db)
) -> Pipeline:
    async with db.for_identity(identity) as session:
        rows = (
            await session.execute(select(Lead.status, func.count()).group_by(Lead.status))
        ).all()
    counts = dict.fromkeys(LEAD_STATUSES, 0)
    counts.update({s: int(n) for s, n in rows})
    return Pipeline(counts=counts)


@router.get("/export")
async def export_leads(
    status_: LeadStatus | None = Query(default=None, alias="status"),
    identity: Identity = Depends(require("crm:export")),
    db: Database = Depends(get_db),
) -> Response:
    stmt = _filtered(status_, None, None, None).order_by(Lead.created_at)
    async with db.for_identity(identity) as session:
        rows = (await session.scalars(stmt)).all()
        await record(
            session, identity, "lead.export", metadata={"rows": len(rows), "status": status_}
        )
    body = to_csv(EXPORT_COLUMNS, ([getattr(r, c) for c in EXPORT_COLUMNS] for r in rows))
    return Response(
        body,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="leads.csv"'},
    )


@router.post("", response_model=LeadCreated, status_code=status.HTTP_201_CREATED)
async def create(
    data: LeadCreate,
    response: Response,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
) -> LeadCreated:
    async with db.for_identity(identity) as session:
        lead, dedupe = await create_lead(
            session, identity.tenant_id, LeadFields(**data.model_dump(mode="json"))
        )
        if dedupe.is_duplicate:
            response.status_code = status.HTTP_200_OK
        else:
            await record(
                session, identity, "lead.create", resource_type="lead", resource_id=lead.id
            )
            await session.refresh(lead)
    return LeadCreated(lead=LeadOut.model_validate(lead), dedupe=DedupeOut(**dedupe.__dict__))


@router.get("/{lead_id}", response_model=LeadOut)
async def get_lead(
    lead_id: uuid.UUID,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> Lead:
    async with db.for_identity(identity) as session:
        lead = await session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    return lead


@router.patch("/{lead_id}", response_model=LeadOut)
async def patch_lead(
    lead_id: uuid.UUID,
    data: LeadPatch,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
) -> Lead:
    async with db.for_identity(identity) as session:
        lead = await session.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
        changes = data.model_dump(exclude_unset=True)
        if changes.get("customer_id") is not None:
            # RLS hides other tenants' customers; the composite FK also refuses them.
            if await session.get(Customer, changes["customer_id"]) is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")
        old_status = lead.status
        for key, value in changes.items():
            setattr(lead, key, normalize_email(value) if key == "email" else value)
        if "phone" in changes:
            lead.phone_normalized = normalize_phone(changes["phone"])
        if "company_name" in changes or "city" in changes:
            lead.company_key = company_key(lead.company_name, lead.city)
        await session.flush()
        meta: dict[str, object] = {"fields": sorted(changes)}
        if "status" in changes and changes["status"] != old_status:
            meta["status_from"], meta["status_to"] = old_status, changes["status"]
        await record(
            session,
            identity,
            "lead.update",
            resource_type="lead",
            resource_id=lead_id,
            metadata=meta,
        )
        await session.refresh(lead)
    return lead


# ---------------------------------------------------------------- CSV import


@router.post("/imports", response_model=ImportJobOut, status_code=status.HTTP_202_ACCEPTED)
async def create_import(
    file: UploadFile = File(...),
    kind: Literal["leads", "customers"] = Form("leads"),
    source: str = Form(min_length=1, max_length=80),
    identity: Identity = Depends(require("crm:import")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> ImportJob:
    payload = await file.read(settings.MAX_IMPORT_BYTES + 1)
    if len(payload) > settings.MAX_IMPORT_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "CSV file is too large")
    if not payload:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "CSV file is empty")
    async with db.for_identity(identity) as session:
        job = ImportJob(
            tenant_id=identity.tenant_id,
            kind=kind,
            source=source.strip(),
            filename=(file.filename or "")[:200] or None,
            payload=payload,
            created_by=identity.user_id,
        )
        session.add(job)
        await session.flush()
        await record(
            session,
            identity,
            "lead_import.create",
            resource_type="import_job",
            resource_id=job.id,
            metadata={"kind": kind, "bytes": len(payload)},
        )
    # Enqueue after commit. The tenant id comes from the verified identity.
    from app.worker.tasks.leads import process_import_job

    try:
        await run_in_threadpool(
            process_import_job.apply_async,
            args=[str(identity.tenant_id), str(job.id)],
            queue="leads",
        )
    except Exception:
        # Broker down: fail the job and drop the stored file instead of leaving it queued.
        log.exception("import_enqueue_failed", job_id=str(job.id))
        async with db.for_identity(identity) as session:
            stuck = await session.get(ImportJob, job.id)
            if stuck is not None and stuck.status == "queued":
                stuck.status = "failed"
                stuck.payload = None
                stuck.error_count = 1
                stuck.errors = [{"row": None, "message": "Import queue unavailable, try again"}]
                stuck.finished_at = datetime.now(UTC)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Import queue unavailable, try again shortly"
        ) from None
    async with db.for_identity(identity) as session:
        fresh = await session.get(ImportJob, job.id)
    return fresh or job


@router.get("/imports/{job_id}", response_model=ImportJobOut)
async def get_import(
    job_id: uuid.UUID,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> ImportJob:
    async with db.for_identity(identity) as session:
        job = await session.get(ImportJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import job not found")
    return job
