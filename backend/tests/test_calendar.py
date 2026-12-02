"""Milestone 4 part 1: Google Calendar connection, meetings, confirmation, idempotent sync.

A MockTransport plays Google; nothing real is called.
"""

import base64
import hashlib
import json
from collections.abc import Iterator
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from httpx import AsyncClient

from tests.conftest import Account

TEST_KEY = base64.b64encode(b"g" * 32).decode()


class FakeGoogle:
    def __init__(self) -> None:
        self.events: dict[str, dict] = {}  # type: ignore[type-arg]
        self.requests: list[httpx.Request] = []
        self.fail_insert = False
        self.code_verifier_seen: str | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url.startswith("https://oauth2.googleapis.com/token"):
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                self.code_verifier_seen = form["code_verifier"][0]
                if form["code"] != ["good-code"]:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(
                    200,
                    json={
                        "access_token": "ya29.access-1",
                        "refresh_token": "1//refresh-secret",
                        "expires_in": 3600,
                        "scope": "calendar.events calendar.freebusy",
                    },
                )
            return httpx.Response(200, json={"access_token": "ya29.access-2", "expires_in": 3600})
        if url.startswith("https://oauth2.googleapis.com/revoke"):
            return httpx.Response(200)
        assert request.headers["Authorization"].startswith("Bearer ya29.")
        if url.endswith("/freeBusy"):
            return httpx.Response(
                200,
                json={
                    "calendars": {
                        "primary": {
                            "busy": [
                                {"start": "2026-12-03T05:00:00Z", "end": "2026-12-03T06:00:00Z"}
                            ]
                        }
                    }
                },
            )
        if request.method == "POST" and url.endswith("/events"):
            if self.fail_insert:
                return httpx.Response(503)
            body = json.loads(request.content)
            if body["id"] in self.events:
                return httpx.Response(409, json={"error": {"message": "duplicate"}})
            self.events[body["id"]] = body
            return httpx.Response(200, json=body | {"status": "confirmed"})
        if request.method == "DELETE":
            event_id = url.rsplit("/", 1)[-1]
            if self.events.pop(event_id, None) is None:
                return httpx.Response(410)
            return httpx.Response(204)
        return httpx.Response(404)


@pytest.fixture
def google(app) -> Iterator[FakeGoogle]:  # type: ignore[no-untyped-def]
    s = app.state.settings
    saved = (s.TOKEN_ENCRYPTION_KEY, s.GOOGLE_CLIENT_ID, s.GOOGLE_CLIENT_SECRET)
    s.TOKEN_ENCRYPTION_KEY = TEST_KEY
    s.GOOGLE_CLIENT_ID, s.GOOGLE_CLIENT_SECRET = "client-id.apps", "client-secret"
    fake = FakeGoogle()
    app.state.google_transport = httpx.MockTransport(fake)
    yield fake
    s.TOKEN_ENCRYPTION_KEY, s.GOOGLE_CLIENT_ID, s.GOOGLE_CLIENT_SECRET = saved
    app.state.google_transport = None


async def _connect(client: AsyncClient, acct: Account, fake: FakeGoogle) -> None:
    r = await client.post("/v1/integrations/google/connect", headers=acct.headers)
    assert r.status_code == 200, r.text
    url = urlsplit(r.json()["authorization_url"])
    q = parse_qs(url.query)
    assert url.netloc == "accounts.google.com" and q["code_challenge_method"] == ["S256"]
    assert q["access_type"] == ["offline"]
    cb = await client.get(
        "/v1/integrations/google/callback", params={"code": "good-code", "state": q["state"][0]}
    )
    assert cb.status_code == 302 and "connected=google" in cb.headers["location"]
    # PKCE: the verifier sent to the token endpoint matches the challenge in the link.
    assert fake.code_verifier_seen is not None
    digest = hashlib.sha256(fake.code_verifier_seen.encode()).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == q["code_challenge"][0]


async def _meeting(client: AsyncClient, acct: Account) -> str:
    cid = (
        await client.post(
            "/v1/customers", json={"company_name": "Hotel Sunrise"}, headers=acct.headers
        )
    ).json()["id"]
    r = await client.post(
        "/v1/meetings",
        json={
            "customer_id": cid,
            "title": "Jar delivery trial",
            "starts_at": "2026-12-04T05:30:00Z",
            "ends_at": "2026-12-04T06:00:00Z",
            "location_or_link": "Hotel Sunrise, Pune",
        },
        headers=acct.headers,
    )
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "proposed"
    return r.json()["id"]  # type: ignore[no-any-return]


async def test_connect_stores_tokens_encrypted_and_never_returns_them(
    client: AsyncClient,
    tenant_a: Account,
    google: FakeGoogle,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    await _connect(client, tenant_a, google)
    listed = await client.get("/v1/integrations", headers=tenant_a.headers)
    assert "refresh-secret" not in listed.text and "ya29" not in listed.text
    assert [i["provider"] for i in listed.json()["items"]] == ["google"]
    blob = admin_conn.execute(
        "SELECT access_token_ciphertext FROM integrations WHERE provider='google'"
    ).fetchone()[0]
    assert b"refresh-secret" not in bytes(blob)


async def test_state_is_single_use_and_bound(
    client: AsyncClient, tenant_a: Account, google: FakeGoogle
) -> None:
    r = await client.post("/v1/integrations/google/connect", headers=tenant_a.headers)
    state = parse_qs(urlsplit(r.json()["authorization_url"]).query)["state"][0]
    bad = await client.get(
        "/v1/integrations/google/callback", params={"code": "good-code", "state": "forged-state"}
    )
    assert bad.status_code == 302 and "error=" in bad.headers["location"]
    ok = await client.get(
        "/v1/integrations/google/callback", params={"code": "good-code", "state": state}
    )
    assert "connected=google" in ok.headers["location"]
    again = await client.get(
        "/v1/integrations/google/callback", params={"code": "good-code", "state": state}
    )
    assert "error=" in again.headers["location"]


async def test_google_not_configured_is_clear(client: AsyncClient, tenant_a: Account, app) -> None:  # type: ignore[no-untyped-def]
    s = app.state.settings
    old = s.GOOGLE_CLIENT_ID
    s.GOOGLE_CLIENT_ID = ""
    try:
        r = await client.post("/v1/integrations/google/connect", headers=tenant_a.headers)
        assert r.status_code == 503
    finally:
        s.GOOGLE_CLIENT_ID = old


async def test_unconfirmed_meeting_never_reaches_google(
    client: AsyncClient, tenant_a: Account, google: FakeGoogle
) -> None:
    await _connect(client, tenant_a, google)
    await _meeting(client, tenant_a)
    assert google.events == {}


async def test_confirm_creates_exactly_one_event_even_on_retry(
    client: AsyncClient, tenant_a: Account, google: FakeGoogle
) -> None:
    await _connect(client, tenant_a, google)
    mid = await _meeting(client, tenant_a)
    h = tenant_a.headers
    r = await client.post(
        f"/v1/meetings/{mid}/confirm",
        json={"evidence_channel": "call", "evidence_note": "Asha agreed on the phone"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "confirmed" and body["sync_status"] == "synced"
    assert body["confirmation_reference"].startswith("conf_")
    assert len(google.events) == 1
    event = next(iter(google.events.values()))
    assert (
        event["start"]["timeZone"] == "Asia/Kolkata" and event["reminders"]["useDefault"] is False
    )
    # Retrying sync, or confirming twice, never makes a second event.
    assert (await client.post(f"/v1/meetings/{mid}/sync", headers=h)).json()[
        "sync_status"
    ] == "synced"
    assert (
        await client.post(
            f"/v1/meetings/{mid}/confirm", json={"evidence_channel": "call"}, headers=h
        )
    ).status_code == 409
    assert len(google.events) == 1


async def test_sync_failure_is_recorded_and_retry_works(
    client: AsyncClient, tenant_a: Account, google: FakeGoogle
) -> None:
    await _connect(client, tenant_a, google)
    mid = await _meeting(client, tenant_a)
    google.fail_insert = True
    r = await client.post(
        f"/v1/meetings/{mid}/confirm",
        json={"evidence_channel": "whatsapp"},
        headers=tenant_a.headers,
    )
    assert r.json()["status"] == "confirmed" and r.json()["sync_status"] == "failed"
    google.fail_insert = False
    r = await client.post(f"/v1/meetings/{mid}/sync", headers=tenant_a.headers)
    assert r.json()["sync_status"] == "synced" and len(google.events) == 1


async def test_cancel_removes_event(
    client: AsyncClient, tenant_a: Account, google: FakeGoogle
) -> None:
    await _connect(client, tenant_a, google)
    mid = await _meeting(client, tenant_a)
    await client.post(
        f"/v1/meetings/{mid}/confirm", json={"evidence_channel": "call"}, headers=tenant_a.headers
    )
    r = await client.post(f"/v1/meetings/{mid}/cancel", headers=tenant_a.headers)
    assert r.json()["status"] == "cancelled" and google.events == {}


async def test_meeting_without_google_still_works(client: AsyncClient, tenant_a: Account) -> None:
    mid = await _meeting(client, tenant_a)
    r = await client.post(
        f"/v1/meetings/{mid}/confirm",
        json={"evidence_channel": "in_person"},
        headers=tenant_a.headers,
    )
    assert r.json()["status"] == "confirmed" and r.json()["sync_status"] == "not_connected"


async def test_availability_returns_busy_blocks_only(
    client: AsyncClient, tenant_a: Account, google: FakeGoogle
) -> None:
    await _connect(client, tenant_a, google)
    r = await client.get(
        "/v1/calendar/availability",
        params={"start": "2026-12-03T00:00:00Z", "end": "2026-12-04T00:00:00Z"},
        headers=tenant_a.headers,
    )
    assert r.status_code == 200
    assert r.json()["busy"] == [{"start": "2026-12-03T05:00:00Z", "end": "2026-12-03T06:00:00Z"}]
    bad = await client.get(
        "/v1/calendar/availability",
        params={"start": "2026-12-04T00:00:00Z", "end": "2026-12-03T00:00:00Z"},
        headers=tenant_a.headers,
    )
    assert bad.status_code == 422
    long = await client.get(
        "/v1/calendar/availability",
        params={"start": "2026-12-01T00:00:00Z", "end": "2027-03-01T00:00:00Z"},
        headers=tenant_a.headers,
    )
    assert long.status_code == 422


async def test_expired_access_token_is_refreshed(
    client: AsyncClient, tenant_a: Account, google: FakeGoogle, app
) -> None:  # type: ignore[no-untyped-def]
    await _connect(client, tenant_a, google)
    from app.calendar import google_client

    await google_client.force_expire_for_tests(app.state.db, app.state.settings, tenant_a.tenant_id)
    await client.get(
        "/v1/calendar/availability",
        params={"start": "2026-12-03T00:00:00Z", "end": "2026-12-04T00:00:00Z"},
        headers=tenant_a.headers,
    )
    grants = [
        parse_qs(r.content.decode())["grant_type"][0]
        for r in google.requests
        if str(r.url).startswith("https://oauth2.googleapis.com/token")
    ]
    assert grants == ["authorization_code", "refresh_token"]


async def test_meetings_are_tenant_isolated(
    client: AsyncClient, tenant_a: Account, tenant_b: Account
) -> None:
    mid = await _meeting(client, tenant_b)
    h = tenant_a.headers
    assert (await client.get("/v1/meetings", headers=h)).json()["items"] == []
    for method, url in (
        ("GET", f"/v1/meetings/{mid}"),
        ("POST", f"/v1/meetings/{mid}/cancel"),
        ("POST", f"/v1/meetings/{mid}/sync"),
    ):
        assert (await client.request(method, url, headers=h)).status_code == 404, url
    r = await client.post(
        f"/v1/meetings/{mid}/confirm", json={"evidence_channel": "call"}, headers=h
    )
    assert r.status_code == 404
    b_customer = (await client.get("/v1/customers", headers=tenant_b.headers)).json()["items"][0]
    r = await client.post(
        "/v1/meetings",
        json={
            "customer_id": b_customer["id"],
            "title": "Sneaky",
            "starts_at": "2026-12-04T05:30:00Z",
            "ends_at": "2026-12-04T06:00:00Z",
        },
        headers=h,
    )
    assert r.status_code == 404


async def test_disconnect_revokes_at_google(
    client: AsyncClient, tenant_a: Account, google: FakeGoogle
) -> None:
    await _connect(client, tenant_a, google)
    iid = (await client.get("/v1/integrations", headers=tenant_a.headers)).json()["items"][0]["id"]
    assert (
        await client.delete(f"/v1/integrations/{iid}", headers=tenant_a.headers)
    ).status_code == 204
    assert any(
        str(r.url).startswith("https://oauth2.googleapis.com/revoke") for r in google.requests
    )


async def test_callback_must_come_from_the_browser_that_started(
    client: AsyncClient, tenant_a: Account, google: FakeGoogle
) -> None:
    """Review finding 1: an attacker's connect link, opened by a victim, must not store the
    victim's Google tokens in the attacker's workspace."""
    r = await client.post("/v1/integrations/google/connect", headers=tenant_a.headers)
    state = parse_qs(urlsplit(r.json()["authorization_url"]).query)["state"][0]
    client.cookies.clear()  # a different browser: no binding cookie
    cb = await client.get(
        "/v1/integrations/google/callback", params={"code": "good-code", "state": state}
    )
    assert "error=" in cb.headers["location"]
    assert google.code_verifier_seen is None  # code was never exchanged
    listed = (await client.get("/v1/integrations", headers=tenant_a.headers)).json()["items"]
    assert listed == []


async def test_cancel_during_sync_leaves_no_event(
    client: AsyncClient, tenant_a: Account, google: FakeGoogle, app, pg
) -> None:  # type: ignore[no-untyped-def]
    """Review finding 2: if the meeting was cancelled while the insert ran, remove the event."""
    await _connect(client, tenant_a, google)
    mid = await _meeting(client, tenant_a)

    original = google.__call__

    def cancel_mid_insert(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and str(request.url).endswith("/events"):
            import psycopg

            with psycopg.connect(pg.url("admin"), autocommit=True) as conn:
                conn.execute("UPDATE meetings SET status='cancelled' WHERE id=%s", (mid,))
        return original(request)

    app.state.google_transport = httpx.MockTransport(cancel_mid_insert)
    r = await client.post(
        f"/v1/meetings/{mid}/confirm", json={"evidence_channel": "call"}, headers=tenant_a.headers
    )
    assert r.json()["status"] == "cancelled"
    assert google.events == {}


async def test_cancel_after_ambiguous_failed_insert_still_deletes(
    client: AsyncClient,
    tenant_a: Account,
    google: FakeGoogle,
    app,  # type: ignore[no-untyped-def]
) -> None:
    """Review finding 3: Google created the event but our request timed out."""
    await _connect(client, tenant_a, google)
    mid = await _meeting(client, tenant_a)
    original = google.__call__

    def created_then_timeout(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and str(request.url).endswith("/events"):
            original(request)
            raise httpx.ReadTimeout("timed out")
        return original(request)

    app.state.google_transport = httpx.MockTransport(created_then_timeout)
    r = await client.post(
        f"/v1/meetings/{mid}/confirm", json={"evidence_channel": "call"}, headers=tenant_a.headers
    )
    assert r.json()["sync_status"] == "failed" and len(google.events) == 1
    app.state.google_transport = httpx.MockTransport(google)
    r = await client.post(f"/v1/meetings/{mid}/cancel", headers=tenant_a.headers)
    assert r.json()["sync_status"] == "cancelled" and google.events == {}
