"""/v1/members: list staff, invite, change role, remove.

Rules: the owner role is never granted, changed or removed here; only the owner can
grant or take away admin. Removing a member ends their access on the next request,
because every request re-checks the membership.
"""

import uuid
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, EmailStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.audit import record
from app.auth import invites
from app.auth.identity import Identity
from app.config import Settings
from app.db.models import Invitation, Membership, User
from app.db.session import Database
from app.deps import get_db, get_settings_dep, require

router = APIRouter(prefix="/v1/members", tags=["members"])

InviteRole = Literal["admin", "manager", "sales", "marketing", "viewer"]


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    email: EmailStr
    role: InviteRole


class RoleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: InviteRole


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    role: str
    joined_at: datetime


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class InvitationCreated(InvitationOut):
    invite_url: str  # shown once; contains the one-time token


class Items[T](BaseModel):
    items: list[T]


def _inv(i: Invitation) -> InvitationOut:
    return InvitationOut(
        id=i.id,
        email=i.email,
        role=i.role,
        expires_at=i.expires_at,
        accepted_at=i.accepted_at,
        revoked_at=i.revoked_at,
        created_at=i.created_at,
    )


@router.get("", response_model=Items[MemberOut])
async def list_members(
    identity: Identity = Depends(require("crm:read")), db: Database = Depends(get_db)
) -> Items[MemberOut]:
    async with db.for_identity(identity) as session:
        rows = (
            await session.execute(
                select(Membership, User)
                .join(User, User.id == Membership.user_id)
                .where(Membership.tenant_id == identity.tenant_id)
                .order_by(Membership.created_at)
            )
        ).all()
    return Items[MemberOut](
        items=[
            MemberOut(
                user_id=u.id,
                email=u.email,
                display_name=u.display_name,
                role=m.role,
                joined_at=m.created_at,
            )
            for m, u in rows
        ]
    )


@router.get("/invitations", response_model=Items[InvitationOut])
async def list_invitations(
    identity: Identity = Depends(require("tenant:manage")), db: Database = Depends(get_db)
) -> Items[InvitationOut]:
    async with db.for_identity(identity) as session:
        rows = (
            await session.scalars(
                select(Invitation).order_by(Invitation.created_at.desc()).limit(100)
            )
        ).all()
    return Items[InvitationOut](items=[_inv(i) for i in rows])


@router.post("/invitations", response_model=InvitationCreated, status_code=status.HTTP_201_CREATED)
async def invite(
    data: InviteIn,
    identity: Identity = Depends(require("tenant:manage")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> InvitationCreated:
    try:
        inv, raw = await invites.create_invitation(
            db, settings, identity, str(data.email).lower(), data.role
        )
    except invites.InviteError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "An open invitation for this email already exists"
        ) from None
    url = f"{settings.APP_PUBLIC_URL.rstrip('/')}/accept-invite?{urlencode({'token': raw})}"
    return InvitationCreated(**_inv(inv).model_dump(), invite_url=url)


@router.delete("/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(
    invitation_id: uuid.UUID,
    identity: Identity = Depends(require("tenant:manage")),
    db: Database = Depends(get_db),
) -> Response:
    async with db.for_identity(identity) as session:
        inv = await session.get(Invitation, invitation_id)
        if inv is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
        if inv.accepted_at is None and inv.revoked_at is None:
            inv.revoked_at = datetime.now(UTC)
            await record(
                session,
                identity,
                "member.invite_revoke",
                resource_type="invitation",
                resource_id=invitation_id,
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _target(session, identity: Identity, user_id: uuid.UUID) -> Membership:  # type: ignore[no-untyped-def]
    m: Membership | None = await session.scalar(
        select(Membership).where(
            Membership.tenant_id == identity.tenant_id, Membership.user_id == user_id
        )
    )
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    if m.role == "owner":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The owner cannot be changed here")
    if m.role == "admin" and identity.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can change an admin")
    return m


@router.patch("/{user_id}", response_model=MemberOut)
async def change_role(
    user_id: uuid.UUID,
    data: RoleIn,
    identity: Identity = Depends(require("tenant:manage")),
    db: Database = Depends(get_db),
) -> MemberOut:
    if data.role == "admin" and identity.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can grant admin")
    async with db.for_identity(identity) as session:
        m = await _target(session, identity, user_id)
        old = m.role
        m.role = data.role
        user = await session.get(User, user_id)
        await record(
            session,
            identity,
            "member.role_change",
            resource_type="user",
            resource_id=user_id,
            metadata={"from": old, "to": data.role},
        )
    assert user is not None  # noqa: S101 - the membership FK guarantees the user exists
    return MemberOut(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=data.role,
        joined_at=m.created_at,
    )


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    user_id: uuid.UUID,
    identity: Identity = Depends(require("tenant:manage")),
    db: Database = Depends(get_db),
) -> Response:
    async with db.for_identity(identity) as session:
        m = await _target(session, identity, user_id)
        await session.delete(m)
        await record(session, identity, "member.remove", resource_type="user", resource_id=user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
