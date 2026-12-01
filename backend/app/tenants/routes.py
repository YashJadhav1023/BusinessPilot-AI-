"""/v1/tenants and /v1/business/profile."""

import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from app.audit import record
from app.auth.identity import Identity
from app.auth.service import create_workspace
from app.common.patch import PatchModel
from app.db.models import BusinessProfile, Membership, Tenant
from app.db.session import Database
from app.deps import get_db, get_identity, require

router = APIRouter(tags=["tenants"])

_PIN = re.compile(r"^[0-9]{6}$")


class TenantOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    status: str
    timezone: str
    currency: str
    role: str


class TenantCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=2, max_length=160)
    industry: str = Field(default="other", min_length=2, max_length=80)


class TenantPatch(PatchModel):
    not_nullable = ("name", "timezone")
    name: str | None = Field(default=None, min_length=2, max_length=160)
    timezone: str | None = Field(default=None, min_length=3, max_length=64)


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    legal_name: str | None = Field(default=None, max_length=200)
    display_name: str = Field(min_length=2, max_length=160)
    industry: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=4000)
    website_url: str | None = Field(default=None, max_length=300)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=254)
    address: dict[str, Any] = Field(default_factory=dict)
    serviceable_pin_codes: list[str] = Field(default_factory=list, max_length=5000)
    serviceable_regions: list[str] = Field(default_factory=list, max_length=200)
    business_rules: dict[str, Any] = Field(default_factory=dict)

    @field_validator("serviceable_pin_codes")
    @classmethod
    def _pins(cls, value: list[str]) -> list[str]:
        bad = [p for p in value if not _PIN.match(p)]
        if bad:
            raise ValueError(f"PIN codes must be 6 digits: {bad[:5]}")
        return sorted(set(value))


class ProfileOut(ProfileIn):
    model_config = ConfigDict(from_attributes=True)
    tenant_id: uuid.UUID


def _tenant_out(t: Tenant, role: str) -> TenantOut:
    return TenantOut(
        id=t.id,
        name=t.name,
        slug=t.slug,
        status=t.status,
        timezone=t.timezone,
        currency=t.currency,
        role=role,
    )


@router.get("/v1/tenants", response_model=list[TenantOut])
async def list_tenants(
    identity: Identity = Depends(get_identity), db: Database = Depends(get_db)
) -> list[TenantOut]:
    async with db.transaction(user_id=identity.user_id) as session:
        rows = (
            await session.execute(
                select(Tenant, Membership.role)
                .join(Membership, Membership.tenant_id == Tenant.id)
                .where(Membership.user_id == identity.user_id)
                .order_by(Membership.created_at)
            )
        ).all()
    return [_tenant_out(t, r) for t, r in rows]


@router.post("/v1/tenants", response_model=TenantOut, status_code=status.HTTP_201_CREATED)
async def create_tenant(
    data: TenantCreate, identity: Identity = Depends(get_identity), db: Database = Depends(get_db)
) -> TenantOut:
    tenant_id = uuid.uuid4()
    async with db.transaction(tenant_id=tenant_id, user_id=identity.user_id) as session:
        tenant = await create_workspace(
            session,
            tenant_id=tenant_id,
            owner_id=identity.user_id,
            name=data.name,
            industry=data.industry,
        )
        await record(
            session,
            Identity(identity.user_id, tenant_id, identity.session_id, "owner"),
            "tenant.create",
            resource_type="tenant",
            resource_id=tenant_id,
        )
    return _tenant_out(tenant, "owner")


@router.get("/v1/tenants/{tenant_id}", response_model=TenantOut)
async def get_tenant(
    tenant_id: uuid.UUID,
    identity: Identity = Depends(get_identity),
    db: Database = Depends(get_db),
) -> TenantOut:
    async with db.transaction(user_id=identity.user_id) as session:
        row = (
            await session.execute(
                select(Tenant, Membership.role)
                .join(Membership, Membership.tenant_id == Tenant.id)
                .where(Tenant.id == tenant_id, Membership.user_id == identity.user_id)
            )
        ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
    return _tenant_out(row[0], row[1])


@router.patch("/v1/tenants/{tenant_id}", response_model=TenantOut)
async def patch_tenant(
    tenant_id: uuid.UUID,
    data: TenantPatch,
    identity: Identity = Depends(require("tenant:manage")),
    db: Database = Depends(get_db),
) -> TenantOut:
    # Only the active workspace from the token can be changed; switch first for another one.
    if tenant_id != identity.tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
    async with db.transaction(tenant_id=identity.tenant_id, user_id=identity.user_id) as session:
        tenant = await session.get(Tenant, tenant_id)
        if tenant is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
        changes = data.model_dump(exclude_unset=True)
        for key, value in changes.items():
            setattr(tenant, key, value)
        await record(
            session,
            identity,
            "tenant.update",
            resource_type="tenant",
            resource_id=tenant_id,
            metadata={"fields": sorted(changes)},
        )
        await session.flush()
        await session.refresh(tenant)
    return _tenant_out(tenant, identity.role)


@router.get("/v1/business/profile", response_model=ProfileOut)
async def get_profile(
    identity: Identity = Depends(require("crm:read")), db: Database = Depends(get_db)
) -> BusinessProfile:
    async with db.transaction(tenant_id=identity.tenant_id, user_id=identity.user_id) as session:
        profile = await session.get(BusinessProfile, identity.tenant_id)
    if profile is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Business profile not found")
    return profile


@router.put("/v1/business/profile", response_model=ProfileOut)
async def put_profile(
    data: ProfileIn,
    identity: Identity = Depends(require("business:write")),
    db: Database = Depends(get_db),
) -> BusinessProfile:
    async with db.transaction(tenant_id=identity.tenant_id, user_id=identity.user_id) as session:
        profile = await session.get(BusinessProfile, identity.tenant_id)
        if profile is None:
            profile = BusinessProfile(tenant_id=identity.tenant_id, **data.model_dump())
            session.add(profile)
        else:
            for key, value in data.model_dump().items():
                setattr(profile, key, value)
        await record(
            session,
            identity,
            "business_profile.update",
            resource_type="business_profile",
            resource_id=identity.tenant_id,
        )
        await session.flush()
        await session.refresh(profile)
    return profile
