"""/v1/meetings, /v1/calendar/availability and the Google connect flow.

A meeting goes to Google Calendar only after a staff member records the customer's
confirmation (who confirmed, how, when). An AI or API caller cannot skip that step by
claiming the customer agreed (blueprint 8.4).
"""

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select

from app.audit import record
from app.auth.identity import Identity
from app.calendar import google_client as g
from app.common.patch import PatchModel
from app.config import Settings
from app.db.models import Customer, Lead, Meeting
from app.db.session import Database
from app.deps import get_db, get_settings_dep, require

router = APIRouter(tags=["calendar"])

BIND_COOKIE = "bp_oauth_bind"
CALLBACK_PATH = "/v1/integrations/google/callback"

MAX_RANGE = timedelta(days=31)


def _tz(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Unknown timezone") from None
    return value


class MeetingIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    customer_id: uuid.UUID | None = None
    lead_id: uuid.UUID | None = None
    title: str = Field(min_length=3, max_length=160)
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    timezone: str = "Asia/Kolkata"
    location_or_link: str | None = Field(default=None, max_length=500)

    _check_tz = field_validator("timezone")(_tz)

    @model_validator(mode="after")
    def _checks(self) -> "MeetingIn":
        if (self.customer_id is None) == (self.lead_id is None):
            raise ValueError("Give exactly one of customer_id or lead_id")
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        if self.ends_at - self.starts_at > timedelta(hours=12):
            raise ValueError("A meeting can be at most 12 hours long")
        return self


class MeetingPatch(PatchModel):
    not_nullable = ("title", "starts_at", "ends_at", "timezone")
    title: str | None = Field(default=None, min_length=3, max_length=160)
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    timezone: str | None = None
    location_or_link: str | None = Field(default=None, max_length=500)


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    evidence_channel: Literal["call", "whatsapp", "email", "in_person", "other"]
    evidence_note: str | None = Field(default=None, max_length=500)


class MeetingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    customer_id: uuid.UUID | None
    lead_id: uuid.UUID | None
    title: str
    starts_at: datetime
    ends_at: datetime
    timezone: str
    location_or_link: str | None
    status: str
    confirmation_reference: str | None
    confirmation_channel: str | None
    confirmed_at: datetime | None
    sync_status: str
    sync_error: str | None
    created_at: datetime


class Items[T](BaseModel):
    items: list[T]


def _http(request: Request) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=20, transport=getattr(request.app.state, "google_transport", None)
    )


async def _get(db: Database, identity: Identity, meeting_id: uuid.UUID) -> Meeting:
    async with db.for_identity(identity) as session:
        m = await session.get(Meeting, meeting_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Meeting not found")
    return m


# ---------------------------------------------------------------- Google connect


@router.post("/v1/integrations/google/connect")
async def google_connect(
    response: Response,
    identity: Identity = Depends(require("integrations:manage")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    try:
        url, binding = await g.start_connect(db, settings, identity)
    except g.GoogleError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, exc.message) from None
    # Ties the callback to this browser. Lax so it rides along on Google's top-level redirect.
    response.set_cookie(
        BIND_COOKIE,
        binding,
        max_age=int(g.STATE_TTL.total_seconds()),
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite="lax",
        path=CALLBACK_PATH,
    )
    async with db.for_identity(identity) as session:
        await record(
            session, identity, "integration.connect_start", metadata={"provider": "google"}
        )
    return {"authorization_url": url}


@router.get("/v1/integrations/google/callback", include_in_schema=False)
async def google_callback(
    request: Request,
    state: str = Query(default="", max_length=200),
    code: str = Query(default="", max_length=2000),
    error: str | None = Query(default=None, max_length=200),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> RedirectResponse:
    back = f"{settings.APP_PUBLIC_URL.rstrip('/')}/calendar"
    binding = request.cookies.get(BIND_COOKIE, "")

    def fail(message: str) -> RedirectResponse:
        # Keep the binding cookie: a forged callback must not break the real one in progress.
        return RedirectResponse(f"{back}?{urlencode({'error': message})}", status_code=302)

    if error or not state or not code:
        return fail("Google sign-in was cancelled")
    try:
        async with _http(request) as http:
            await g.finish_connect(db, settings, state, code, binding, http)
    except g.GoogleError as exc:
        return fail(exc.message)
    done = RedirectResponse(f"{back}?connected=google", status_code=302)
    done.delete_cookie(
        BIND_COOKIE,
        path=CALLBACK_PATH,
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite="lax",
    )
    return done


# ---------------------------------------------------------------- availability


@router.get("/v1/calendar/availability")
async def availability(
    request: Request,
    start: AwareDatetime,
    end: AwareDatetime,
    timezone: str = "Asia/Kolkata",
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, object]:
    if end <= start or end - start > MAX_RANGE:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "end must be after start, and at most 31 days later",
        )
    try:
        _tz(timezone)
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown timezone") from None
    async with _http(request) as http:
        try:
            token = await g.access_token(db, settings, identity.tenant_id, http)
            if token is None:
                raise HTTPException(status.HTTP_409_CONFLICT, "Connect Google Calendar first")
            busy = await g.busy_blocks(http, token, start, end, timezone)
        except g.GoogleError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, exc.message) from None
    return {"start": start, "end": end, "timezone": timezone, "busy": busy}


# ---------------------------------------------------------------- meetings


async def _sync(
    request: Request, db: Database, settings: Settings, identity: Identity, meeting_id: uuid.UUID
) -> Meeting:
    m = await _get(db, identity, meeting_id)
    if m.status != "confirmed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only confirmed meetings go to the calendar")
    sync_status, sync_error, event_id = m.sync_status, None, m.google_event_id
    if sync_status != "synced":
        async with _http(request) as http:
            try:
                token = await g.access_token(db, settings, identity.tenant_id, http)
                if token is None:
                    sync_status = "not_connected"
                else:
                    result = await g.insert_event(http, token, m)
                    sync_status, event_id = "synced", result.event_id
            except g.GoogleError as exc:
                sync_status, sync_error = "failed", exc.message
    async with db.for_identity(identity) as session:
        row = await session.get(Meeting, meeting_id, with_for_update=True)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Meeting not found")
        cancelled_meanwhile = row.status != "confirmed"
        if not cancelled_meanwhile:
            row.sync_status, row.sync_error, row.google_event_id = sync_status, sync_error, event_id
    if cancelled_meanwhile and sync_status in ("synced", "failed"):
        # A cancel landed while we were talking to Google: remove what we may have created
        # (review finding 2). The event id is fixed per meeting.
        removed, err = "cancelled", None
        async with _http(request) as http:
            try:
                token = await g.access_token(db, settings, identity.tenant_id, http)
                if token:
                    await g.delete_event(http, token, event_id or g.event_id_for(meeting_id))
            except g.GoogleError as exc:
                removed, err = "cancel_failed", exc.message
        async with db.for_identity(identity) as session:
            row = await session.get(Meeting, meeting_id)
            if row is not None:
                row.sync_status, row.sync_error = removed, err
    async with db.for_identity(identity) as session:
        fresh = await session.get(Meeting, meeting_id)
    if fresh is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Meeting not found")
    return fresh


@router.get("/v1/meetings", response_model=Items[MeetingOut])
async def list_meetings(
    identity: Identity = Depends(require("crm:read")), db: Database = Depends(get_db)
) -> Items[MeetingOut]:
    async with db.for_identity(identity) as session:
        rows = (
            await session.scalars(select(Meeting).order_by(Meeting.starts_at.desc()).limit(200))
        ).all()
    return Items[MeetingOut](items=[MeetingOut.model_validate(r) for r in rows])


@router.post("/v1/meetings", response_model=MeetingOut, status_code=status.HTTP_201_CREATED)
async def create_meeting(
    data: MeetingIn,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
) -> Meeting:
    async with db.for_identity(identity) as session:
        if data.customer_id and await session.get(Customer, data.customer_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")
        if data.lead_id and await session.get(Lead, data.lead_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
        m = Meeting(tenant_id=identity.tenant_id, created_by=identity.user_id, **data.model_dump())
        session.add(m)
        await session.flush()
        await record(session, identity, "meeting.create", resource_type="meeting", resource_id=m.id)
        await session.refresh(m)
    return m


@router.get("/v1/meetings/{meeting_id}", response_model=MeetingOut)
async def get_meeting(
    meeting_id: uuid.UUID,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> Meeting:
    return await _get(db, identity, meeting_id)


@router.patch("/v1/meetings/{meeting_id}", response_model=MeetingOut)
async def patch_meeting(
    meeting_id: uuid.UUID,
    data: MeetingPatch,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
) -> Meeting:
    changes = data.model_dump(exclude_unset=True)
    if "timezone" in changes:
        try:
            _tz(changes["timezone"])
        except ValueError:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown timezone") from None
    async with db.for_identity(identity) as session:
        m = await session.get(Meeting, meeting_id)
        if m is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Meeting not found")
        if m.status != "proposed":
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Only proposed meetings can be changed; cancel and re-create",
            )
        for key, value in changes.items():
            setattr(m, key, value)
        if m.ends_at <= m.starts_at:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "ends_at must be after starts_at"
            )
        await session.flush()
        await record(
            session,
            identity,
            "meeting.update",
            resource_type="meeting",
            resource_id=meeting_id,
            metadata={"fields": sorted(changes)},
        )
        await session.refresh(m)
    return m


@router.post("/v1/meetings/{meeting_id}/confirm", response_model=MeetingOut)
async def confirm_meeting(
    meeting_id: uuid.UUID,
    data: ConfirmIn,
    request: Request,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Meeting:
    async with db.for_identity(identity) as session:
        m = await session.get(Meeting, meeting_id, with_for_update=True)
        if m is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Meeting not found")
        if m.status != "proposed":
            raise HTTPException(status.HTTP_409_CONFLICT, f"Meeting is already {m.status}")
        m.status = "confirmed"
        m.confirmation_reference = "conf_" + secrets.token_urlsafe(12)
        m.confirmation_channel = data.evidence_channel
        m.confirmation_note = data.evidence_note
        m.confirmed_by = identity.user_id
        m.confirmed_at = datetime.now(UTC)
        await record(
            session,
            identity,
            "meeting.confirm",
            resource_type="meeting",
            resource_id=meeting_id,
            metadata={"channel": data.evidence_channel},
        )
    return await _sync(request, db, settings, identity, meeting_id)


@router.post("/v1/meetings/{meeting_id}/sync", response_model=MeetingOut)
async def sync_meeting(
    meeting_id: uuid.UUID,
    request: Request,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Meeting:
    return await _sync(request, db, settings, identity, meeting_id)


@router.post("/v1/meetings/{meeting_id}/cancel", response_model=MeetingOut)
async def cancel_meeting(
    meeting_id: uuid.UUID,
    request: Request,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Meeting:
    m = await _get(db, identity, meeting_id)
    sync_status, sync_error = m.sync_status, None
    # Any sync attempt may have created the event (a "failed" insert can still have reached
    # Google), and its id is fixed per meeting, so always try to delete it (finding 3).
    if m.status == "confirmed" and m.sync_status in ("synced", "failed", "cancel_failed"):
        async with _http(request) as http:
            try:
                token = await g.access_token(db, settings, identity.tenant_id, http)
                if token:
                    await g.delete_event(http, token, m.google_event_id or g.event_id_for(m.id))
                    sync_status = "cancelled"
                else:
                    sync_status, sync_error = "cancel_failed", "Google is not connected"
            except g.GoogleError as exc:
                sync_status, sync_error = "cancel_failed", exc.message
    async with db.for_identity(identity) as session:
        row = await session.get(Meeting, meeting_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Meeting not found")
        row.status, row.sync_status, row.sync_error = "cancelled", sync_status, sync_error
        await record(
            session, identity, "meeting.cancel", resource_type="meeting", resource_id=meeting_id
        )
        await session.flush()
        await session.refresh(row)
    return row
