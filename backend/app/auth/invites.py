"""Staff invitations: create (owner/admin), accept (public, with the one-time token).

Email delivery comes with Milestone 4; until then the owner copies the invitation link,
which is shown once. Only an HMAC of the token is stored.
"""

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.audit import record
from app.auth.identity import Identity
from app.auth.passwords import hash_password, verify_password
from app.auth.service import AuthError, IssuedTokens, _new_session
from app.auth.tokens import hash_refresh_token
from app.config import Settings
from app.db.models import Invitation, Membership, User
from app.db.session import Database
from app.db.tenant_context import apply_context


class InviteError(Exception):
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


async def accept_invitation(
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
        now = datetime.now(UTC)
        if invite is None or invite.accepted_at or invite.revoked_at or invite.expires_at <= now:
            raise InviteError("This invitation link is not valid any more")
        await apply_context(
            session,
            tenant_id=invite.tenant_id,
            invite_token_hash=token_hash,
            lookup_email=invite.email,
        )
        user = await session.scalar(select(User).where(User.email == invite.email))
        if user is not None:
            # Joining with an existing account requires that account's password.
            if user.status != "active" or not verify_password(user.password_hash, password):
                raise AuthError("Wrong password for the existing account")
            user_id = user.id
        else:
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
        await apply_context(
            session, tenant_id=invite.tenant_id, user_id=user_id, invite_token_hash=token_hash
        )
        session.add(Membership(tenant_id=invite.tenant_id, user_id=user_id, role=invite.role))
        invite.accepted_at = now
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
