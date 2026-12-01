"""Staff invitations: create (owner/admin), accept (one-time token).

Two ways to accept:
- New email: the public /v1/auth/accept-invite creates the account with a new password.
- Email that already has an account: the person signs in first and calls
  /v1/members/invitations/accept. The public endpoint never checks an existing account's
  password, so an invitation cannot be used to guess passwords (review finding 1).

Email delivery comes with Milestone 4; until then the owner copies the invitation link,
which is shown once. Only an HMAC of the token is stored.
"""

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record
from app.auth.identity import Identity
from app.auth.passwords import hash_password
from app.auth.service import IssuedTokens, _new_session
from app.auth.tokens import hash_refresh_token
from app.config import Settings
from app.db.models import Invitation, Membership, User
from app.db.session import Database
from app.db.tenant_context import apply_context

SIGN_IN_FIRST = (
    "This email already has a BusinessPilot account. Sign in with it, then open "
    "the invitation link again to join."
)


class InviteError(Exception):
    pass


class NotYourInvite(Exception):
    pass


def new_invite_token() -> str:
    return "bpi_" + secrets.token_urlsafe(32)


def hash_invite_token(settings: Settings, raw: str) -> str:
    # Same HMAC construction as refresh tokens, with a different prefix space ("bpi_").
    return hash_refresh_token(settings, raw)


async def create_invitation(
    db: Database, settings: Settings, identity: Identity, email: str, role: str
) -> tuple[Invitation, str]:
    if role == "admin" and identity.role != "owner":
        raise InviteError("Only the owner can invite an admin")
    raw = new_invite_token()
    async with db.for_identity(identity) as session:
        already = await session.scalar(
            select(Membership.id)
            .join(User, User.id == Membership.user_id)
            .where(Membership.tenant_id == identity.tenant_id, User.email == email)
        )
        if already:
            raise InviteError("This person is already a member")
        invite = Invitation(
            tenant_id=identity.tenant_id,
            email=email,
            role=role,
            token_hash=hash_invite_token(settings, raw),
            invited_by=identity.user_id,
            expires_at=datetime.now(UTC) + timedelta(hours=settings.INVITE_TTL_HOURS),
        )
        session.add(invite)
        await session.flush()
        await record(
            session,
            identity,
            "member.invite",
            resource_type="invitation",
            resource_id=invite.id,
            metadata={"role": role},
        )
        await session.refresh(invite)
    return invite, raw


async def _open_invite(session: AsyncSession, token_hash: str) -> Invitation:
    """Find and lock a usable invitation by its token hash."""
    found = await session.scalar(
        select(Invitation.tenant_id).where(Invitation.token_hash == token_hash)
    )
    invite = None
    if found is not None:
        # Row lock needs the UPDATE policy, i.e. the invitation's own tenant context.
        await apply_context(session, tenant_id=found, invite_token_hash=token_hash)
        invite = await session.scalar(
            select(Invitation).where(Invitation.token_hash == token_hash).with_for_update()
        )
    if (
        invite is None
        or invite.accepted_at
        or invite.revoked_at
        or invite.expires_at <= datetime.now(UTC)
    ):
        raise InviteError("This invitation link is not valid any more")
    return invite


async def _join(
    session: AsyncSession,
    settings: Settings,
    invite: Invitation,
    user_id: uuid.UUID,
    token_hash: str,
    user_agent: str | None,
) -> IssuedTokens:
    await apply_context(
        session, tenant_id=invite.tenant_id, user_id=user_id, invite_token_hash=token_hash
    )
    session.add(Membership(tenant_id=invite.tenant_id, user_id=user_id, role=invite.role))
    invite.accepted_at = datetime.now(UTC)
    await session.flush()
    tokens = await _new_session(
        session, settings, user_id=user_id, tenant_id=invite.tenant_id, user_agent=user_agent
    )
    await record(
        session,
        Identity(user_id, invite.tenant_id, uuid.UUID(int=0), invite.role),
        "member.join",
        resource_type="invitation",
        resource_id=invite.id,
    )
    return tokens


async def accept_as_new_user(
    db: Database,
    settings: Settings,
    raw_token: str,
    display_name: str,
    password: str,
    *,
    user_agent: str | None,
) -> IssuedTokens:
    token_hash = hash_invite_token(settings, raw_token)
    async with db.transaction(invite_token_hash=token_hash) as session:
        invite = await _open_invite(session, token_hash)
        await apply_context(
            session,
            tenant_id=invite.tenant_id,
            invite_token_hash=token_hash,
            lookup_email=invite.email,
        )
        if await session.scalar(select(User.id).where(User.email == invite.email)):
            raise InviteError(SIGN_IN_FIRST)
        user_id = uuid.uuid4()
        await apply_context(
            session, tenant_id=invite.tenant_id, user_id=user_id, invite_token_hash=token_hash
        )
        session.add(
            User(
                id=user_id,
                email=invite.email,
                password_hash=hash_password(password),
                display_name=display_name,
            )
        )
        await session.flush()
        return await _join(session, settings, invite, user_id, token_hash, user_agent)


async def accept_as_signed_in_user(
    db: Database,
    settings: Settings,
    identity: Identity,
    raw_token: str,
    *,
    user_agent: str | None,
) -> IssuedTokens:
    """The caller is already authenticated; the invite must be for the caller's own email."""
    token_hash = hash_invite_token(settings, raw_token)
    async with db.transaction(invite_token_hash=token_hash, user_id=identity.user_id) as session:
        me = await session.get(User, identity.user_id)
        invite = await _open_invite(session, token_hash)
        if me is None or me.email.lower() != invite.email.lower():
            raise NotYourInvite("This invitation is for a different email address")
        return await _join(session, settings, invite, identity.user_id, token_hash, user_agent)
