"""Google OAuth (Authorization Code + PKCE) and Calendar API calls.

Tokens are stored as one AES-GCM blob per tenant (security.crypto, bound to tenant and
provider) and never leave the server. Requested scopes are the least needed:
calendar.events (create/cancel our events) and calendar.freebusy (busy blocks only).
"""

import base64
import hashlib
import hmac
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import structlog
from sqlalchemy import select, update

from app.auth.identity import ROLE_PERMISSIONS, Identity
from app.auth.tokens import hash_refresh_token
from app.config import Settings
from app.db.models import Integration, Meeting, Membership, OAuthState
from app.db.session import Database
from app.db.tenant_context import apply_context
from app.security.crypto import decrypt, encrypt

log = structlog.get_logger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - endpoint, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/calendar/v3"
PROVIDER = "google"
STATE_TTL = timedelta(minutes=10)


class GoogleError(Exception):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind  # not_configured | not_connected | auth | temporary | rejected
        self.message = message


def configured(settings: Settings) -> bool:
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


# ---------------------------------------------------------------- connect


async def start_connect(db: Database, settings: Settings, identity: Identity) -> tuple[str, str]:
    """Returns (authorization URL, browser binding value for an HttpOnly cookie)."""
    if not configured(settings):
        raise GoogleError("not_configured", "Google is not set up on this server")
    state = secrets.token_urlsafe(32)
    binding = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    async with db.for_identity(identity) as session:
        session.add(
            OAuthState(
                state_hash=hash_refresh_token(settings, state),
                tenant_id=identity.tenant_id,
                user_id=identity.user_id,
                provider=PROVIDER,
                code_verifier_ciphertext=encrypt(
                    settings.TOKEN_ENCRYPTION_KEY,
                    verifier,
                    tenant_id=identity.tenant_id,
                    provider="oauth_state",
                ),
                browser_binding_hash=hash_refresh_token(settings, binding),
                expires_at=datetime.now(UTC) + STATE_TTL,
            )
        )
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": settings.GOOGLE_CALENDAR_SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTH_URL}?{urlencode(params)}", binding


async def finish_connect(
    db: Database,
    settings: Settings,
    state: str,
    code: str,
    binding: str,
    http: httpx.AsyncClient,
) -> uuid.UUID:
    """Check the browser binding, consume the state (single use, unexpired), check the
    starter may still manage integrations, then exchange the code and store tokens."""
    state_hash = hash_refresh_token(settings, state)
    async with db.transaction(oauth_state_hash=state_hash) as session:
        row = await session.scalar(select(OAuthState).where(OAuthState.state_hash == state_hash))
        if row is None:
            raise GoogleError("rejected", "Unknown or expired connection request")
        if not binding or not hmac.compare_digest(
            row.browser_binding_hash, hash_refresh_token(settings, binding)
        ):
            raise GoogleError(
                "rejected", "Finish connecting in the same browser where you clicked Connect"
            )
        tenant_id, user_id, blob = row.tenant_id, row.user_id, row.code_verifier_ciphertext
        await apply_context(
            session, tenant_id=tenant_id, user_id=user_id, oauth_state_hash=state_hash
        )
        role = await session.scalar(
            select(Membership.role).where(
                Membership.tenant_id == tenant_id, Membership.user_id == user_id
            )
        )
        if role not in ROLE_PERMISSIONS["integrations:manage"]:
            raise GoogleError("rejected", "You can no longer manage this workspace")
        consumed = await session.execute(
            update(OAuthState)
            .where(
                OAuthState.state_hash == state_hash,
                OAuthState.used_at.is_(None),
                OAuthState.expires_at > datetime.now(UTC),
            )
            .values(used_at=datetime.now(UTC))
        )
        if consumed.rowcount != 1:  # type: ignore[attr-defined]
            raise GoogleError("rejected", "This connection link was already used or expired")
    verifier = decrypt(
        settings.TOKEN_ENCRYPTION_KEY, blob, tenant_id=tenant_id, provider="oauth_state"
    )
    tokens = await _token_call(
        http,
        settings,
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        },
    )
    if not tokens.get("refresh_token"):
        raise GoogleError("auth", "Google did not grant offline access; please try again")
    await _store(
        db,
        settings,
        tenant_id,
        {
            "refresh_token": tokens["refresh_token"],
            "access_token": tokens["access_token"],
            "expires_at": _expiry(tokens),
        },
        user_id=user_id,
    )
    return tenant_id


def _expiry(tokens: dict[str, Any]) -> str:
    seconds = int(tokens.get("expires_in") or 3600)
    return (datetime.now(UTC) + timedelta(seconds=seconds - 60)).isoformat()


async def _token_call(
    http: httpx.AsyncClient, settings: Settings, data: dict[str, str]
) -> dict[str, Any]:
    body = data | {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
    }
    try:
        r = await http.post(TOKEN_URL, data=body)
    except httpx.HTTPError:
        raise GoogleError("temporary", "Could not reach Google") from None
    if r.status_code >= 500:
        raise GoogleError("temporary", f"Google returned HTTP {r.status_code}")
    if r.status_code >= 400:
        raise GoogleError("auth", "Google refused the sign-in; reconnect Google")
    result: dict[str, Any] = r.json()
    return result


async def _store(
    db: Database,
    settings: Settings,
    tenant_id: uuid.UUID,
    creds: dict[str, str],
    *,
    user_id: uuid.UUID | None = None,
) -> None:
    blob = encrypt(
        settings.TOKEN_ENCRYPTION_KEY, json.dumps(creds), tenant_id=tenant_id, provider=PROVIDER
    )
    async with db.transaction(tenant_id=tenant_id, user_id=user_id) as session:
        row = await session.scalar(
            select(Integration).where(
                Integration.provider == PROVIDER, Integration.external_account_id == "default"
            )
        )
        if row is None:
            row = Integration(
                tenant_id=tenant_id, provider=PROVIDER, display_name="Google Calendar"
            )
            session.add(row)
        row.access_token_ciphertext = blob
        row.status = "connected"
        row.last_error = None
        row.scopes = settings.GOOGLE_CALENDAR_SCOPES.split()


async def _load(db: Database, settings: Settings, tenant_id: uuid.UUID) -> dict[str, str] | None:
    async with db.transaction(tenant_id=tenant_id) as session:
        row = await session.scalar(
            select(Integration).where(
                Integration.provider == PROVIDER, Integration.status == "connected"
            )
        )
        if row is None or row.access_token_ciphertext is None:
            return None
        blob = row.access_token_ciphertext
    data: dict[str, str] = json.loads(
        decrypt(settings.TOKEN_ENCRYPTION_KEY, blob, tenant_id=tenant_id, provider=PROVIDER)
    )
    return data


async def access_token(
    db: Database, settings: Settings, tenant_id: uuid.UUID, http: httpx.AsyncClient
) -> str | None:
    """A valid access token, refreshed when expired; None when Google is not connected."""
    creds = await _load(db, settings, tenant_id)
    if creds is None:
        return None
    if datetime.fromisoformat(creds["expires_at"]) > datetime.now(UTC):
        return creds["access_token"]
    try:
        fresh = await _token_call(
            http, settings, {"grant_type": "refresh_token", "refresh_token": creds["refresh_token"]}
        )
    except GoogleError as exc:
        if exc.kind == "auth":
            async with db.transaction(tenant_id=tenant_id) as session:
                await session.execute(
                    update(Integration)
                    .where(Integration.provider == PROVIDER)
                    .values(status="error", last_error=exc.message)
                )
        raise
    creds |= {"access_token": fresh["access_token"], "expires_at": _expiry(fresh)}
    if fresh.get("refresh_token"):
        creds["refresh_token"] = fresh["refresh_token"]
    await _store(db, settings, tenant_id, creds)
    return creds["access_token"]


async def revoke(
    db: Database, settings: Settings, tenant_id: uuid.UUID, http: httpx.AsyncClient
) -> None:
    """Best effort: tell Google to drop the grant before we delete our copy."""
    creds = await _load(db, settings, tenant_id)
    if creds:
        try:
            await http.post(REVOKE_URL, params={"token": creds["refresh_token"]})
        except httpx.HTTPError:
            log.warning("google_revoke_failed", tenant_id=str(tenant_id))


async def force_expire_for_tests(db: Database, settings: Settings, tenant_id: uuid.UUID) -> None:
    creds = await _load(db, settings, tenant_id)
    assert creds is not None  # noqa: S101 - test helper
    creds["expires_at"] = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    await _store(db, settings, tenant_id, creds)


# ---------------------------------------------------------------- calendar calls


def _check(r: httpx.Response, ok: tuple[int, ...] = (200,)) -> None:
    if r.status_code in ok:
        return
    if r.status_code in (401, 403):
        raise GoogleError("auth", "Google refused access to the calendar; reconnect Google")
    if r.status_code == 429 or r.status_code >= 500:
        raise GoogleError("temporary", f"Google returned HTTP {r.status_code}")
    raise GoogleError("rejected", f"Google returned HTTP {r.status_code}")


async def busy_blocks(
    http: httpx.AsyncClient, token: str, start: datetime, end: datetime, tz: str
) -> list[dict[str, str]]:
    try:
        r = await http.post(
            f"{API}/freeBusy",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "timeZone": tz,
                "items": [{"id": "primary"}],
            },
        )
    except httpx.HTTPError:
        raise GoogleError("temporary", "Could not reach Google") from None
    _check(r)
    busy = (r.json().get("calendars", {}).get("primary", {}).get("busy")) or []
    return [{"start": b["start"], "end": b["end"]} for b in busy]


def event_id_for(meeting_id: uuid.UUID) -> str:
    # Google event ids allow base32hex characters (0-9, a-v); hex is a subset. The id is
    # fixed per meeting, so a retried insert gets 409 instead of a duplicate event.
    return "bp" + meeting_id.hex


@dataclass
class EventResult:
    event_id: str
    created: bool


async def insert_event(http: httpx.AsyncClient, token: str, m: Meeting) -> EventResult:
    event_id = event_id_for(m.id)
    body = {
        "id": event_id,
        "summary": m.title,
        "location": m.location_or_link or "",
        "description": "Created by BusinessPilot after the customer confirmed.",
        "start": {"dateTime": m.starts_at.isoformat(), "timeZone": m.timezone},
        "end": {"dateTime": m.ends_at.isoformat(), "timeZone": m.timezone},
        "reminders": {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": 60}, {"method": "popup", "minutes": 1440}],
        },
    }
    try:
        r = await http.post(
            f"{API}/calendars/primary/events",
            headers={"Authorization": f"Bearer {token}"},
            json=body,
        )
    except httpx.HTTPError:
        raise GoogleError("temporary", "Could not reach Google") from None
    if r.status_code == 409:
        return EventResult(event_id, created=False)  # already there from an earlier try
    _check(r)
    return EventResult(event_id, created=True)


async def delete_event(http: httpx.AsyncClient, token: str, event_id: str) -> None:
    try:
        r = await http.delete(
            f"{API}/calendars/primary/events/{event_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
    except httpx.HTTPError:
        raise GoogleError("temporary", "Could not reach Google") from None
    _check(r, ok=(200, 204, 404, 410))
