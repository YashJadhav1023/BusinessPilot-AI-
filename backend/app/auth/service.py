"""Registration, login, refresh-token rotation, logout and workspace switching."""

import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record
from app.auth.identity import Identity
from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.auth.schemas import LoginIn, RegisterIn
from app.auth.tokens import create_access_token, hash_refresh_token, new_refresh_token
from app.config import Settings
from app.db.models import BusinessProfile, Membership, Tenant, User, UserSession
from app.db.session import Database
from app.db.tenant_context import apply_context

# A rotated refresh token still works for this long, so two tabs (or a retried request)
# refreshing with the same cookie do not look like token theft. After it, reuse of a
# rotated token revokes the whole session family.
REFRESH_REUSE_GRACE_SECONDS = 30


class AuthError(Exception):
    """Generic authentication failure. The message is safe to show."""


class Conflict(Exception):
    pass


@dataclass
class IssuedTokens:
    access_token: str
    refresh_token: str
    user_id: uuid.UUID
    tenant_id: uuid.UUID


def make_slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "workspace"
    return f"{base}-{secrets.token_hex(3)}"


async def _new_session(
    session: AsyncSession,
    settings: Settings,
    *,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    family_id: uuid.UUID | None = None,
    user_agent: str | None = None,
) -> IssuedTokens:
    raw = new_refresh_token()
    row = UserSession(
        id=uuid.uuid4(),
        user_id=user_id,
        tenant_id=tenant_id,
        family_id=family_id or uuid.uuid4(),
        token_hash=hash_refresh_token(settings, raw),
        expires_at=datetime.now(UTC) + timedelta(seconds=settings.REFRESH_TOKEN_TTL_SECONDS),
        user_agent=(user_agent or "")[:300] or None,
    )
    session.add(row)
    await session.flush()
    access = create_access_token(settings, user_id=user_id, tenant_id=tenant_id, session_id=row.id)
    return IssuedTokens(access, raw, user_id, tenant_id)


async def create_workspace(
    session: AsyncSession, *, tenant_id: uuid.UUID, owner_id: uuid.UUID, name: str, industry: str
) -> Tenant:
    """Insert tenant + owner membership + business profile. Context must already be
    tenant_id/owner_id (RLS WITH CHECK requires it)."""
    tenant = Tenant(id=tenant_id, name=name, slug=make_slug(name))
    session.add(tenant)
    await session.flush()
    session.add(Membership(tenant_id=tenant_id, user_id=owner_id, role="owner"))
    session.add(BusinessProfile(tenant_id=tenant_id, display_name=name, industry=industry))
    await session.flush()
    return tenant


async def register(
    db: Database, settings: Settings, data: RegisterIn, *, user_agent: str | None
) -> IssuedTokens:
    user_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    password_hash = hash_password(data.password)
    try:
        async with db.transaction(tenant_id=tenant_id, user_id=user_id) as session:
            session.add(
                User(
                    id=user_id,
                    email=str(data.email),
                    password_hash=password_hash,
                    display_name=data.display_name,
                )
            )
            await session.flush()
            await create_workspace(
                session,
                tenant_id=tenant_id,
                owner_id=user_id,
                name=data.business_name,
                industry=data.industry,
            )
            tokens = await _new_session(
                session, settings, user_id=user_id, tenant_id=tenant_id, user_agent=user_agent
            )
            await record(
                session,
                Identity(user_id, tenant_id, uuid.UUID(int=0), "owner"),
                "auth.register",
                resource_type="tenant",
                resource_id=tenant_id,
            )
    except IntegrityError as exc:
        raise Conflict("An account with this email already exists") from exc
    return tokens


async def login(
    db: Database, settings: Settings, data: LoginIn, *, user_agent: str | None
) -> IssuedTokens:
    email = str(data.email)
    async with db.transaction(lookup_email=email) as session:
        user = await session.scalar(select(User).where(User.email == email))
        if not verify_password(user.password_hash if user else None, data.password):
            raise AuthError("Invalid email or password")
        if user is None or user.status != "active":
            raise AuthError("Invalid email or password")
        await apply_context(session, user_id=user.id)
        memberships = (
            await session.scalars(
                select(Membership)
                .where(Membership.user_id == user.id)
                .order_by(Membership.created_at)
            )
        ).all()
        if not memberships:
            raise AuthError("This account has no workspace")
        chosen = memberships[0]
        if data.tenant_id is not None:
            match = [m for m in memberships if m.tenant_id == data.tenant_id]
            if not match:
                raise AuthError("Invalid email or password")
            chosen = match[0]
        await apply_context(session, user_id=user.id, tenant_id=chosen.tenant_id)
        if user.password_hash and needs_rehash(user.password_hash):
            user.password_hash = hash_password(data.password)
        tokens = await _new_session(
            session, settings, user_id=user.id, tenant_id=chosen.tenant_id, user_agent=user_agent
        )
        await record(
            session,
            Identity(user.id, chosen.tenant_id, uuid.UUID(int=0), chosen.role),
            "auth.login",
        )
    return tokens


async def refresh(
    db: Database, settings: Settings, raw_refresh: str, *, user_agent: str | None
) -> IssuedTokens:
    token_hash = hash_refresh_token(settings, raw_refresh)
    reuse_detected = False
    tokens: IssuedTokens | None = None
    async with db.transaction(refresh_token_hash=token_hash) as session:
        row = await session.scalar(
            select(UserSession).where(UserSession.token_hash == token_hash).with_for_update()
        )
        if row is None:
            raise AuthError("Session expired")
        await apply_context(session, user_id=row.user_id, tenant_id=row.tenant_id)
        now = datetime.now(UTC)
        in_grace = (
            row.revoked_at is None
            and row.rotated_at is not None
            and now - row.rotated_at <= timedelta(seconds=REFRESH_REUSE_GRACE_SECONDS)
            and row.expires_at > now
        )
        if (row.rotated_at is not None and not in_grace) or row.revoked_at is not None:
            # A rotated token was presented again: treat as theft, end the whole family.
            await session.execute(
                update(UserSession)
                .where(UserSession.family_id == row.family_id, UserSession.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            reuse_detected = True
        elif row.expires_at <= now:
            raise AuthError("Session expired")
        else:
            user = await session.get(User, row.user_id)
            role = await session.scalar(
                select(Membership.role).where(
                    Membership.user_id == row.user_id, Membership.tenant_id == row.tenant_id
                )
            )
            if user is None or user.status != "active" or role is None:
                raise AuthError("Session expired")
            if row.rotated_at is None:
                row.rotated_at = now
            tokens = await _new_session(
                session,
                settings,
                user_id=row.user_id,
                tenant_id=row.tenant_id,
                family_id=row.family_id,
                user_agent=user_agent,
            )
    # Commit the family revocation before refusing.
    if reuse_detected or tokens is None:
        raise AuthError("Session expired")
    return tokens


async def logout(db: Database, identity: Identity) -> None:
    async with db.transaction(tenant_id=identity.tenant_id, user_id=identity.user_id) as session:
        row = await session.get(UserSession, identity.session_id)
        if row is not None:
            await session.execute(
                update(UserSession)
                .where(UserSession.family_id == row.family_id, UserSession.revoked_at.is_(None))
                .values(revoked_at=datetime.now(UTC))
            )
        await record(session, identity, "auth.logout")


async def switch_tenant(
    db: Database,
    settings: Settings,
    identity: Identity,
    tenant_id: uuid.UUID,
    *,
    user_agent: str | None,
) -> IssuedTokens:
    async with db.transaction(user_id=identity.user_id) as session:
        role = await session.scalar(
            select(Membership.role).where(
                Membership.user_id == identity.user_id, Membership.tenant_id == tenant_id
            )
        )
        if role is None:
            raise AuthError("No membership in that workspace")
        current = await session.get(UserSession, identity.session_id)
        if current is not None:
            await session.execute(
                update(UserSession)
                .where(UserSession.family_id == current.family_id, UserSession.revoked_at.is_(None))
                .values(revoked_at=datetime.now(UTC))
            )
        await apply_context(session, user_id=identity.user_id, tenant_id=tenant_id)
        tokens = await _new_session(
            session, settings, user_id=identity.user_id, tenant_id=tenant_id, user_agent=user_agent
        )
        await record(
            session,
            Identity(identity.user_id, tenant_id, uuid.UUID(int=0), role),
            "auth.switch_tenant",
        )
    return tokens
