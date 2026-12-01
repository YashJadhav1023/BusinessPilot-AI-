"""Customers and their contacts."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record
from app.auth.identity import Identity
from app.common.csv_safe import to_csv
from app.common.pagination import MAX_LIMIT, page, paginate
from app.common.patch import PatchModel
from app.common.search import contains_pattern
from app.crm.normalize import normalize_email, normalize_phone
from app.db.models import Contact, Customer
from app.db.session import Database
from app.deps import get_db, require

router = APIRouter(prefix="/v1/customers", tags=["customers"])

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
    "notes",
    "source",
]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CustomerCreate(_In):
    company_name: str = Field(min_length=2, max_length=160)
    contact_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    city: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=80)
    pin_code: str | None = Field(default=None, pattern=PIN)
    business_type: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)
    source: str | None = Field(default=None, max_length=80)


class CustomerPatch(PatchModel):
    not_nullable = ("company_name",)
    company_name: str | None = Field(default=None, min_length=2, max_length=160)
    contact_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    city: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=80)
    pin_code: str | None = Field(default=None, pattern=PIN)
    business_type: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    company_name: str
    contact_name: str | None
    phone: str | None
    email: str | None
    city: str | None
    state: str | None
    pin_code: str | None
    business_type: str | None
    notes: str | None
    source: str | None
    created_at: datetime
    updated_at: datetime


class CustomerPage(BaseModel):
    items: list[CustomerOut]
    next_cursor: str | None


class ContactCreate(_In):
    name: str = Field(min_length=1, max_length=120)
    role_title: str | None = Field(default=None, max_length=80)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    is_primary: bool = False
    notes: str | None = Field(default=None, max_length=2000)


class ContactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    customer_id: uuid.UUID
    name: str
    role_title: str | None
    phone: str | None
    email: str | None
    is_primary: bool
    notes: str | None
    created_at: datetime


class ContactList(BaseModel):
    items: list[ContactOut]


def build_customer(tenant_id: uuid.UUID, data: CustomerCreate) -> Customer:
    values = data.model_dump()
    values["email"] = normalize_email(values["email"])
    return Customer(tenant_id=tenant_id, phone_normalized=normalize_phone(data.phone), **values)


async def _get(session: AsyncSession, customer_id: uuid.UUID) -> Customer:
    customer = await session.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")
    return customer


def _filtered(q: str | None, city: str | None, business_type: str | None) -> Select[Customer]:
    stmt = select(Customer)
    if q:
        like = contains_pattern(q)
        stmt = stmt.where(
            or_(
                *(
                    col.ilike(like, escape="\\")
                    for col in (
                        Customer.company_name,
                        Customer.contact_name,
                        Customer.email,
                        Customer.phone,
                    )
                )
            )
        )
    if city:
        stmt = stmt.where(func.lower(Customer.city) == city.strip().lower())
    if business_type:
        stmt = stmt.where(func.lower(Customer.business_type) == business_type.strip().lower())
    return stmt


@router.get("", response_model=CustomerPage)
async def list_customers(
    q: str | None = Query(default=None, max_length=160),
    city: str | None = Query(default=None, max_length=80),
    business_type: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=20, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> CustomerPage:
    stmt = paginate(_filtered(q, city, business_type), Customer, cursor, limit)
    async with db.for_identity(identity) as session:
        rows = list((await session.scalars(stmt)).all())
    items, nxt = page(rows, limit)
    return CustomerPage(items=[CustomerOut.model_validate(r) for r in items], next_cursor=nxt)


@router.get("/export")
async def export_customers(
    identity: Identity = Depends(require("crm:export")),
    db: Database = Depends(get_db),
) -> Response:
    async with db.for_identity(identity) as session:
        rows = (await session.scalars(select(Customer).order_by(Customer.created_at))).all()
        await record(session, identity, "customer.export", metadata={"rows": len(rows)})
    body = to_csv(EXPORT_COLUMNS, ([getattr(r, c) for c in EXPORT_COLUMNS] for r in rows))
    return Response(
        body,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="customers.csv"'},
    )


@router.post("", response_model=CustomerOut, status_code=status.HTTP_201_CREATED)
async def create_customer(
    data: CustomerCreate,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
) -> Customer:
    async with db.for_identity(identity) as session:
        customer = build_customer(identity.tenant_id, data)
        session.add(customer)
        await session.flush()
        await record(
            session, identity, "customer.create", resource_type="customer", resource_id=customer.id
        )
        await session.refresh(customer)
    return customer


@router.get("/{customer_id}", response_model=CustomerOut)
async def get_customer(
    customer_id: uuid.UUID,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> Customer:
    async with db.for_identity(identity) as session:
        return await _get(session, customer_id)


@router.patch("/{customer_id}", response_model=CustomerOut)
async def patch_customer(
    customer_id: uuid.UUID,
    data: CustomerPatch,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
) -> Customer:
    async with db.for_identity(identity) as session:
        customer = await _get(session, customer_id)
        changes = data.model_dump(exclude_unset=True)
        for key, value in changes.items():
            setattr(customer, key, normalize_email(value) if key == "email" else value)
        if "phone" in changes:
            customer.phone_normalized = normalize_phone(changes["phone"])
        await session.flush()
        await record(
            session,
            identity,
            "customer.update",
            resource_type="customer",
            resource_id=customer_id,
            metadata={"fields": sorted(changes)},
        )
        await session.refresh(customer)
    return customer


@router.get("/{customer_id}/contacts", response_model=ContactList)
async def list_contacts(
    customer_id: uuid.UUID,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> ContactList:
    async with db.for_identity(identity) as session:
        await _get(session, customer_id)
        rows = (
            await session.scalars(
                select(Contact)
                .where(Contact.customer_id == customer_id)
                .order_by(Contact.is_primary.desc(), Contact.name)
            )
        ).all()
    return ContactList(items=[ContactOut.model_validate(r) for r in rows])


@router.post(
    "/{customer_id}/contacts", response_model=ContactOut, status_code=status.HTTP_201_CREATED
)
async def create_contact(
    customer_id: uuid.UUID,
    data: ContactCreate,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
) -> Contact:
    async with db.for_identity(identity) as session:
        await _get(session, customer_id)
        values = data.model_dump()
        values["email"] = normalize_email(values["email"])
        contact = Contact(
            tenant_id=identity.tenant_id,
            customer_id=customer_id,
            phone_normalized=normalize_phone(data.phone),
            **values,
        )
        session.add(contact)
        await session.flush()
        await record(
            session, identity, "contact.create", resource_type="contact", resource_id=contact.id
        )
        await session.refresh(contact)
    return contact
