"""CSV import of leads or customers. Runs in a Celery worker under the job's tenant context."""

import csv
import io
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from pydantic import BaseModel, ConfigDict, EmailStr, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.crm.normalize import normalize_email, normalize_phone
from app.db.models import Customer, ImportJob
from app.db.session import Database
from app.leads.service import LeadFields, create_lead, find_duplicate_customer

log = structlog.get_logger(__name__)

COLUMNS = (
    "company_name",
    "contact_name",
    "phone",
    "email",
    "city",
    "state",
    "pin_code",
    "business_type",
    "notes",
    "source_reference",
)
MAX_STORED_ERRORS = 200


class ImportRow(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    company_name: str = Field(min_length=2, max_length=160)
    contact_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    city: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=80)
    pin_code: str | None = Field(default=None, pattern=r"^[0-9]{6}$")
    business_type: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)
    source_reference: str | None = Field(default=None, max_length=200)


class ImportFileError(ValueError):
    pass


def _header(name: str) -> str:
    return name.strip().lower().replace(" ", "_")


def parse_csv(payload: bytes, max_rows: int) -> list[dict[str, Any]]:
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImportFileError("File must be UTF-8 encoded CSV") from None
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ImportFileError("CSV has no header row")
    headers = [_header(h) for h in reader.fieldnames]
    if "company_name" not in headers:
        raise ImportFileError("CSV must have a company_name column")
    reader.fieldnames = headers
    rows: list[dict[str, Any]] = []
    for raw in reader:
        if len(rows) >= max_rows:
            raise ImportFileError(f"CSV has more than {max_rows} rows")
        rows.append({k: (v or None) for k, v in raw.items() if k in COLUMNS})
    return rows


def _first_error(exc: ValidationError) -> str:
    err = exc.errors()[0]
    field = ".".join(str(p) for p in err["loc"]) or "row"
    return f"{field}: {err['msg']}"


async def _import_rows(session: AsyncSession, job: ImportJob, rows: list[dict[str, Any]]) -> None:
    errors: list[dict[str, Any]] = []
    created = duplicates = 0
    for index, raw in enumerate(rows, start=2):  # row 1 is the header
        try:
            row = ImportRow.model_validate(raw)
        except ValidationError as exc:
            errors.append({"row": index, "message": _first_error(exc)})
            continue
        if job.kind == "leads":
            _, dedupe = await create_lead(
                session, job.tenant_id, LeadFields(source=job.source, **row.model_dump(mode="json"))
            )
            if dedupe.is_duplicate:
                duplicates += 1
            else:
                created += 1
        else:
            existing, _ = await find_duplicate_customer(
                session,
                company_name=row.company_name,
                phone=row.phone,
                email=str(row.email) if row.email else None,
                city=row.city,
            )
            if existing is not None:
                duplicates += 1
                continue
            values = row.model_dump(mode="json", exclude={"source_reference"})
            values["email"] = normalize_email(values["email"])
            session.add(
                Customer(
                    tenant_id=job.tenant_id,
                    source=job.source,
                    phone_normalized=normalize_phone(row.phone),
                    **values,
                )
            )
            await session.flush()
            created += 1
    job.total_rows = len(rows)
    job.created_count = created
    job.duplicate_count = duplicates
    job.error_count = len(errors)
    job.errors = errors[:MAX_STORED_ERRORS]


async def process_import(
    db: Database, tenant_id: uuid.UUID, job_id: uuid.UUID, max_rows: int
) -> str:
    """Process one queued job. tenant_id must come from the job's creator, never from input
    the worker cannot trust. RLS makes another tenant's job invisible ('not_found')."""
    try:
        async with db.transaction(tenant_id=tenant_id) as session:
            job = await session.get(ImportJob, job_id, with_for_update=True)
            if job is None:
                return "not_found"
            if job.status != "queued":
                return job.status
            job.status = "running"
            job.started_at = datetime.now(UTC)
            await _import_rows(session, job, parse_csv(job.payload or b"", max_rows))
            job.status = "succeeded"
            job.payload = None  # keep the uploaded file only as long as needed
            job.finished_at = datetime.now(UTC)
            return "succeeded"
    except ImportFileError as exc:
        message = str(exc)
    except Exception:
        log.exception("import_failed", tenant_id=str(tenant_id), job_id=str(job_id))
        message = "Import failed because of an internal error"
    async with db.transaction(tenant_id=tenant_id) as session:
        job = await session.get(ImportJob, job_id)
        if job is not None:
            job.status = "failed"
            job.payload = None
            job.errors = [{"row": None, "message": message}]
            job.error_count = 1
            job.finished_at = datetime.now(UTC)
    return "failed"
