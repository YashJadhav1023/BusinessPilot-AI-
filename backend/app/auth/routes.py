"""/v1/auth and /v1/me.

Browser session model:
- The access token (15 min) is returned in the JSON body; the dashboard keeps it in memory only.
- The refresh token is an HttpOnly, SameSite=Strict cookie limited to /v1/auth.
- /v1/auth/refresh also requires the custom header "X-BP-CSRF: 1". A cross-site form
  cannot send custom headers, and a cross-site fetch with one needs a CORS preflight,
  which only the configured dashboard origins pass (OWASP custom-request-header defence).
  This works when app and api are on different hosts, unlike a double-submit cookie.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.auth import invites, service, throttle
from app.auth.identity import Identity
from app.auth.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from app.auth.schemas import (
    LoginIn,
    MembershipOut,
    MeOut,
    Password,
    RegisterIn,
    SwitchTenantIn,
    TokenOut,
)
from app.config import Settings
from app.db.models import Membership, Tenant, User
from app.db.session import Database
from app.deps import get_db, get_identity, get_settings_dep

router = APIRouter(tags=["auth"])

REFRESH_COOKIE = "bp_refresh"
CSRF_HEADER = "X-BP-CSRF"


def _issue(response: Response, settings: Settings, tokens: service.IssuedTokens) -> TokenOut:
    response.set_cookie(
        REFRESH_COOKIE,
        tokens.refresh_token,
        max_age=settings.REFRESH_TOKEN_TTL_SECONDS,
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite="strict",
        path="/v1/auth",
    )
    response.headers["Cache-Control"] = "no-store"
    return TokenOut(
        access_token=tokens.access_token,
        expires_in=settings.ACCESS_TOKEN_TTL_SECONDS,
        user_id=tokens.user_id,
        tenant_id=tokens.tenant_id,
    )


def _clear(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        REFRESH_COOKIE,
        path="/v1/auth",
        secure=settings.AUTH_COOKIE_SECURE,
        httponly=True,
        samesite="strict",
    )


@router.post("/v1/auth/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
async def register(
    data: RegisterIn,
    request: Request,
    response: Response,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> TokenOut:
    try:
        tokens = await service.register(
            db, settings, data, user_agent=request.headers.get("user-agent")
        )
    except service.Conflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _issue(response, settings, tokens)


@router.post("/v1/auth/login", response_model=TokenOut)
async def login(
    data: LoginIn,
    request: Request,
    response: Response,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> TokenOut:
    keys = throttle.keys_for(
        settings, str(data.email), request.client.host if request.client else None
    )
    wait = await throttle.count_attempt(db, keys)
    if wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many failed logins. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    try:
        tokens = await service.login(
            db, settings, data, user_agent=request.headers.get("user-agent")
        )
    except service.AuthError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None
    await throttle.reset(db, keys)
    return _issue(response, settings, tokens)


@router.post("/v1/auth/refresh", response_model=TokenOut)
async def refresh(
    request: Request,
    response: Response,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> TokenOut | JSONResponse:
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "CSRF check failed")
    raw = request.cookies.get(REFRESH_COOKIE)
    if not raw:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired")
    try:
        tokens = await service.refresh(
            db, settings, raw, user_agent=request.headers.get("user-agent")
        )
    except service.AuthError as exc:
        failed = JSONResponse({"detail": str(exc)}, status_code=status.HTTP_401_UNAUTHORIZED)
        _clear(failed, settings)
        return failed
    return _issue(response, settings, tokens)


@router.post("/v1/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    identity: Identity = Depends(get_identity),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    await service.logout(db, identity)
    _clear(response, settings)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/v1/auth/switch-tenant", response_model=TokenOut)
async def switch_tenant(
    data: SwitchTenantIn,
    request: Request,
    response: Response,
    identity: Identity = Depends(get_identity),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> TokenOut:
    try:
        tokens = await service.switch_tenant(
            db, settings, identity, data.tenant_id, user_agent=request.headers.get("user-agent")
        )
    except service.AuthError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from None
    return _issue(response, settings, tokens)


@router.get("/v1/me", response_model=MeOut)
async def me(identity: Identity = Depends(get_identity), db: Database = Depends(get_db)) -> MeOut:
    async with db.transaction(tenant_id=identity.tenant_id, user_id=identity.user_id) as session:
        user = await session.get(User, identity.user_id)
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
        rows = (
            await session.execute(
                select(Membership.tenant_id, Tenant.name, Membership.role)
                .join(Tenant, Tenant.id == Membership.tenant_id)
                .where(Membership.user_id == identity.user_id)
                .order_by(Membership.created_at)
            )
        ).all()
    return MeOut(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        active_tenant_id=identity.tenant_id,
        role=identity.role,
        memberships=[MembershipOut(tenant_id=t, tenant_name=n, role=r) for t, n, r in rows],
    )


class AcceptInviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    token: str = Field(min_length=10, max_length=200)
    display_name: str = Field(min_length=1, max_length=120)
    password: Password = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)


@router.post("/v1/auth/accept-invite", response_model=TokenOut)
async def accept_invite(
    data: AcceptInviteIn,
    request: Request,
    response: Response,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> TokenOut:
    try:
        tokens = await invites.accept_as_new_user(
            db,
            settings,
            data.token,
            data.display_name,
            data.password,
            user_agent=request.headers.get("user-agent"),
        )
    except invites.InviteError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return _issue(response, settings, tokens)


class AcceptSignedInIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    token: str = Field(min_length=10, max_length=200)


@router.post("/v1/members/invitations/accept", response_model=TokenOut)
async def accept_invite_signed_in(
    data: AcceptSignedInIn,
    request: Request,
    response: Response,
    identity: Identity = Depends(get_identity),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> TokenOut:
    try:
        tokens = await invites.accept_as_signed_in_user(
            db, settings, identity, data.token, user_agent=request.headers.get("user-agent")
        )
    except invites.InviteError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    except invites.NotYourInvite as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from None
    return _issue(response, settings, tokens)
