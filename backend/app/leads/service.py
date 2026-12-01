"""Lead creation with deduplication and suppression checks.

Shared by the REST route and the CSV import worker so both apply the same rules.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.crm.normalize import company_key, normalize_email, normalize_phone
from app.db.models import Customer, Lead, SuppressionEntry

LEAD_STATUSES = (
    "new",
    "qualified",
    "contacted",
    "interested",
    "quoted",
    "won",
    "lost",
    "suppressed",
)


@dataclass
class LeadFields:
    company_name: str
    source: str
    contact_name: str | None = None
    phone: str | None = None
    email: str | None = None
    city: str | None = None
    state: str | None = None
    pin_code: str | None = None
    business_type: str | None = None
    notes: str | None = None
    source_reference: str | None = None


@dataclass
class Dedupe:
    is_duplicate: bool
    matched_on: str | None
    existing_lead_id: uuid.UUID | None


async def find_duplicate(session: AsyncSession, f: LeadFields) -> tuple[Lead | None, str | None]:
    """Return the first existing lead in this tenant (RLS-scoped) that matches."""
    phone = normalize_phone(f.phone)
    email = normalize_email(f.email)
    if f.source_reference:
        hit = await session.scalar(
            select(Lead)
            .where(Lead.source == f.source, Lead.source_reference == f.source_reference)
            .limit(1)
        )
        if hit:
            return hit, "source_reference"
    if phone:
        hit = await session.scalar(select(Lead).where(Lead.phone_normalized == phone).limit(1))
        if hit:
            return hit, "phone"
    if email:
        hit = await session.scalar(select(Lead).where(Lead.email == email).limit(1))
        if hit:
            return hit, "email"
    if f.city:
        hit = await session.scalar(
            select(Lead).where(Lead.company_key == company_key(f.company_name, f.city)).limit(1)
        )
        if hit:
            return hit, "company_city"
    return None, None


async def is_suppressed(
    session: AsyncSession, *, phone: str | None, email: str | None, channel: str = "all"
) -> bool:
    conditions = []
    if phone:
        conditions.append(
            (SuppressionEntry.value_type == "phone") & (SuppressionEntry.value_normalized == phone)
        )
    if email:
        conditions.append(
            (SuppressionEntry.value_type == "email") & (SuppressionEntry.value_normalized == email)
        )
    if not conditions:
        return False
    channels = ["all"] if channel == "all" else ["all", channel]
    hit = await session.scalar(
        select(SuppressionEntry.id)
        .where(SuppressionEntry.channel.in_(channels), or_(*conditions))
        .limit(1)
    )
    return hit is not None


async def create_lead(
    session: AsyncSession, tenant_id: uuid.UUID, f: LeadFields
) -> tuple[Lead, Dedupe]:
    existing, matched_on = await find_duplicate(session, f)
    if existing is not None:
        return existing, Dedupe(True, matched_on, existing.id)
    phone = normalize_phone(f.phone)
    email = normalize_email(f.email)
    suppressed = await is_suppressed(session, phone=phone, email=email)
    lead = Lead(
        tenant_id=tenant_id,
        company_name=f.company_name,
        company_key=company_key(f.company_name, f.city),
        contact_name=f.contact_name,
        phone=f.phone,
        phone_normalized=phone,
        email=email,
        city=f.city,
        state=f.state,
        pin_code=f.pin_code,
        business_type=f.business_type,
        source=f.source,
        source_reference=f.source_reference,
        notes=f.notes,
        status="suppressed" if suppressed else "new",
    )
    try:
        # Savepoint: a parallel request may insert the same source_reference between the
        # duplicate check above and this insert. Then answer with that row, not a 500.
        async with session.begin_nested():
            session.add(lead)
            await session.flush()
    except IntegrityError:
        existing, matched_on = await find_duplicate(session, f)
        if existing is None:
            raise
        return existing, Dedupe(True, matched_on, existing.id)
    return lead, Dedupe(False, None, None)


async def find_duplicate_customer(
    session: AsyncSession,
    *,
    company_name: str,
    phone: str | None,
    email: str | None,
    city: str | None,
) -> tuple[Customer | None, str | None]:
    phone_n, email_n = normalize_phone(phone), normalize_email(email)
    if phone_n:
        hit = await session.scalar(
            select(Customer).where(Customer.phone_normalized == phone_n).limit(1)
        )
        if hit:
            return hit, "phone"
    if email_n:
        hit = await session.scalar(select(Customer).where(Customer.email == email_n).limit(1))
        if hit:
            return hit, "email"
    if city:
        hit = await session.scalar(
            select(Customer)
            .where(
                func.lower(Customer.company_name) == company_name.strip().lower(),
                func.lower(Customer.city) == city.strip().lower(),
            )
            .limit(1)
        )
        if hit:
            return hit, "company_city"
    return None, None
