"""FastAPI dependencies: settings, database and the authenticated identity."""

from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from app.auth.identity import Identity
from app.auth.tokens import InvalidToken, decode_access_token
from app.config import Settings
from app.db.models import Membership, User, UserSession
from app.db.session import Database

_bearer = HTTPBearer(auto_error=False)

_UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


async def get_identity(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    settings: Settings = Depends(get_settings_dep),
    db: Database = Depends(get_db),
) -> Identity:
    """Verify the bearer token, then check the session, user and membership are still live.

    The tenant comes only from the signed token and is confirmed against a
    membership row. Request bodies and paths never choose the tenant.
    """
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _UNAUTHORIZED
    try:
        claims = decode_access_token(settings, credentials.credentials)
    except InvalidToken:
        raise _UNAUTHORIZED from None

    async with db.transaction(tenant_id=claims.tenant_id, user_id=claims.user_id) as session:
        sess = await session.get(UserSession, claims.session_id)
        if (
            sess is None
            or sess.user_id != claims.user_id
            or sess.revoked_at is not None
            or sess.expires_at <= datetime.now(UTC)
        ):
            raise _UNAUTHORIZED
        user = await session.get(User, claims.user_id)
        if user is None or user.status != "active":
            raise _UNAUTHORIZED
        role = await session.scalar(
            select(Membership.role).where(
                Membership.tenant_id == claims.tenant_id, Membership.user_id == claims.user_id
            )
        )
    if role is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No membership in this workspace")
    return Identity(
        user_id=claims.user_id,
        tenant_id=claims.tenant_id,
        session_id=claims.session_id,
        role=role,
    )


def require(permission: str) -> Callable[..., Coroutine[Any, Any, Identity]]:
    async def _check(identity: Identity = Depends(get_identity)) -> Identity:
        if not identity.can(permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role for this action")
        return identity

    return _check
