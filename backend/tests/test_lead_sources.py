"""Marketplace lead sources: IndiaMART / TradeIndia connect, sync, dedupe, isolation.

No real marketplace is called: an httpx.MockTransport plays IndiaMART/TradeIndia.
"""

import base64
import json
import os
import uuid
from collections.abc import Iterator

import httpx
import pytest
from httpx import AsyncClient

from app.security.crypto import CryptoError, decrypt, encrypt
from tests.conftest import Account

TEST_KEY = base64.b64encode(b"k" * 32).decode()
CRM_KEY = "test-indiamart-crm-key-1234567890"

INDIAMART_OK = {
    "CODE": 200,
    "STATUS": "SUCCESS",
    "TOTAL_RECORDS": 3,
    "RESPONSE": [
        {
            "UNIQUE_QUERY_ID": "IM-1001",
            "QUERY_TYPE": "W",
            "SENDER_NAME": "Ramesh Kulkarni",
            "SENDER_COMPANY": "Kulkarni Caterers",
            "SENDER_MOBILE": "+91-9822000001",
            "SENDER_EMAIL": "ramesh@kulkarni.example",
            "SENDER_CITY": "Pune",
            "SENDER_STATE": "Maharashtra",
            "SENDER_PINCODE": "411038",
            "QUERY_PRODUCT_NAME": "20 Litre Water Jar",
            "QUERY_MESSAGE": "Need 100 jars weekly",
        },
        {
            "UNIQUE_QUERY_ID": "IM-1002",
            "QUERY_TYPE": "B",
            "SENDER_NAME": "Anita Rao",
            "SENDER_MOBILE": "+91-9822000002",
            "SENDER_EMAIL": "not-an-email",
            "SENDER_CITY": "Mumbai",
            "SENDER_PINCODE": "40",
            "QUERY_PRODUCT_NAME": "Bottles",
        },
        {"UNIQUE_QUERY_ID": "", "SENDER_NAME": ""},  # unusable: skipped
    ],
}


@pytest.fixture(autouse=True)
def encryption_key(app) -> Iterator[None]:  # type: ignore[no-untyped-def]
    old = app.state.settings.TOKEN_ENCRYPTION_KEY
    app.state.settings.TOKEN_ENCRYPTION_KEY = TEST_KEY
    app.state.settings.LEAD_SYNC_INTERVAL_SECONDS = 300
    yield
    app.state.settings.TOKEN_ENCRYPTION_KEY = old
    app.state.lead_source_transport = None


def _mock(app, responder) -> list[httpx.Request]:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return responder(request)

    app.state.lead_source_transport = httpx.MockTransport(handler)
    return seen


async def _connect(client: AsyncClient, acct: Account) -> str:
    r = await client.post(
        "/v1/integrations/indiamart", json={"crm_key": CRM_KEY}, headers=acct.headers
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]  # type: ignore[no-any-return]


def test_encryption_is_bound_to_tenant_and_provider() -> None:
    t1, t2 = uuid.uuid4(), uuid.uuid4()
    blob = encrypt(TEST_KEY, "secret", tenant_id=t1, provider="indiamart")
    assert b"secret" not in blob
    assert decrypt(TEST_KEY, blob, tenant_id=t1, provider="indiamart") == "secret"
    for tenant, provider in ((t2, "indiamart"), (t1, "tradeindia")):
        with pytest.raises(CryptoError):
            decrypt(TEST_KEY, blob, tenant_id=tenant, provider=provider)
    other_key = base64.b64encode(os.urandom(32)).decode()
    with pytest.raises(CryptoError):
        decrypt(other_key, blob, tenant_id=t1, provider="indiamart")


async def test_connect_stores_only_ciphertext_and_never_returns_key(
    client: AsyncClient,
    tenant_a: Account,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    iid = await _connect(client, tenant_a)
    listed = await client.get("/v1/integrations", headers=tenant_a.headers)
    assert CRM_KEY not in listed.text
    assert listed.json()["items"][0]["provider"] == "indiamart"
    blob, meta = admin_conn.execute(
        "SELECT access_token_ciphertext, metadata FROM integrations WHERE id=%s", (iid,)
    ).fetchone()
    assert CRM_KEY.encode() not in bytes(blob) and CRM_KEY not in json.dumps(meta)
    audit = admin_conn.execute(
        "SELECT metadata::text FROM audit_logs WHERE resource_id=%s", (iid,)
    ).fetchall()
    assert all(CRM_KEY not in row[0] for row in audit)


async def test_sync_creates_leads_dedupes_and_records_run(
    client: AsyncClient,
    tenant_a: Account,
    app,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    seen = _mock(app, lambda req: httpx.Response(200, json=INDIAMART_OK))
    iid = await _connect(client, tenant_a)

    r = await client.post(f"/v1/integrations/{iid}/sync", headers=tenant_a.headers)
    assert r.status_code == 200, r.text
    assert r.json() | {"message": None} == {
        "status": "succeeded",
        "fetched": 2,
        "created": 2,
        "duplicates": 0,
        "skipped": 1,
        "message": None,
    }
    params = seen[0].url.params
    assert params["glusr_crm_key"] == CRM_KEY
    assert len(params["start_time"]) == len("01-01-202216:30:00")

    leads = (await client.get("/v1/leads?source=indiamart", headers=tenant_a.headers)).json()
    by_ref = {x["source_reference"]: x for x in leads["items"]}
    first = by_ref["IM-1001"]
    assert (first["company_name"], first["contact_name"], first["city"], first["pin_code"]) == (
        "Kulkarni Caterers",
        "Ramesh Kulkarni",
        "Pune",
        "411038",
    )
    assert "Need 100 jars weekly" in first["notes"]
    second = by_ref["IM-1002"]
    assert second["company_name"] == "Anita Rao"  # no company: falls back to the name
    assert second["email"] is None and second["pin_code"] is None  # bad values dropped

    # A second sync inside 5 minutes is refused (IndiaMART's limit).
    assert (
        await client.post(f"/v1/integrations/{iid}/sync", headers=tenant_a.headers)
    ).status_code == 429

    # After the interval, the same records come back (overlap window): nothing new created.
    admin_conn.execute(
        "UPDATE integrations SET last_synced_at = now() - interval '6 minutes' WHERE id=%s", (iid,)
    )
    again = await client.post(f"/v1/integrations/{iid}/sync", headers=tenant_a.headers)
    assert (again.json()["created"], again.json()["duplicates"]) == (0, 2)

    runs = (await client.get(f"/v1/integrations/{iid}/runs", headers=tenant_a.headers)).json()
    assert [x["status"] for x in runs["items"]] == ["succeeded", "succeeded"]


async def test_bad_key_marks_integration_error(
    client: AsyncClient,
    tenant_a: Account,
    app,  # type: ignore[no-untyped-def]
) -> None:
    _mock(
        app,
        lambda req: httpx.Response(
            200,
            json={
                "CODE": 401,
                "STATUS": "FAILURE",
                "MESSAGE": "Pull API Key that you are using is incorrect",
            },
        ),
    )
    iid = await _connect(client, tenant_a)
    r = await client.post(f"/v1/integrations/{iid}/sync", headers=tenant_a.headers)
    assert r.json()["status"] == "failed"
    item = (await client.get("/v1/integrations", headers=tenant_a.headers)).json()["items"][0]
    assert item["status"] == "error" and "incorrect" in item["last_error"]


async def test_rate_limit_and_network_errors_do_not_crash(
    client: AsyncClient,
    tenant_a: Account,
    app,  # type: ignore[no-untyped-def]
) -> None:
    _mock(app, lambda req: httpx.Response(200, json={"CODE": 429, "STATUS": "FAILURE"}))
    iid = await _connect(client, tenant_a)
    r = await client.post(f"/v1/integrations/{iid}/sync", headers=tenant_a.headers)
    assert r.json()["status"] == "rate_limited"

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    _mock(app, boom)
    r = await client.post(f"/v1/integrations/{iid}/sync", headers=tenant_a.headers)
    assert r.json()["status"] == "failed" and CRM_KEY not in r.text


async def test_tradeindia_connect_and_sync(
    client: AsyncClient,
    tenant_a: Account,
    app,  # type: ignore[no-untyped-def]
) -> None:
    seen = _mock(
        app,
        lambda req: httpx.Response(
            200,
            json=[
                {
                    "rfi_id": "TI-77",
                    "sender_name": "Vikas Jain",
                    "sender_co": "Jain Events",
                    "sender_mobile": "9811100077",
                    "sender_city": "Nagpur",
                    "subject": "Water bottles",
                    "message": "Quote for 500 cases",
                }
            ],
        ),
    )
    r = await client.post(
        "/v1/integrations/tradeindia",
        json={"user_id": "123", "profile_id": "456", "api_key": "tradeindia-key-xyz"},
        headers=tenant_a.headers,
    )
    assert r.status_code == 201 and r.json()["support"].startswith("limited")
    s = await client.post(f"/v1/integrations/{r.json()['id']}/sync", headers=tenant_a.headers)
    assert s.json()["created"] == 1
    assert seen[0].url.params["profile_id"] == "456"
    lead = (await client.get("/v1/leads?source=tradeindia", headers=tenant_a.headers)).json()[
        "items"
    ][0]
    assert (lead["company_name"], lead["source_reference"]) == ("Jain Events", "TI-77")


async def test_integrations_are_tenant_isolated_and_owner_only(
    client: AsyncClient,
    tenant_a: Account,
    tenant_b: Account,
    app,  # type: ignore[no-untyped-def]
) -> None:
    _mock(app, lambda req: httpx.Response(200, json=INDIAMART_OK))
    b_iid = await _connect(client, tenant_b)
    h = tenant_a.headers
    assert (await client.get("/v1/integrations", headers=h)).json()["items"] == []
    for method, url in (
        ("POST", f"/v1/integrations/{b_iid}/sync"),
        ("GET", f"/v1/integrations/{b_iid}/runs"),
        ("DELETE", f"/v1/integrations/{b_iid}"),
    ):
        assert (await client.request(method, url, headers=h)).status_code == 404, url
    # B's key is still connected.
    assert (await client.get("/v1/integrations", headers=tenant_b.headers)).json()["items"][0][
        "status"
    ] == "connected"


async def test_scheduler_lists_only_connected_sources_and_syncs_each_in_own_tenant(
    client: AsyncClient,
    tenant_a: Account,
    tenant_b: Account,
    app,  # type: ignore[no-untyped-def]
) -> None:
    from app.lead_sources.service import list_connected, sync_all

    _mock(app, lambda req: httpx.Response(200, json=INDIAMART_OK))
    a_iid = await _connect(client, tenant_a)
    b_iid = await _connect(client, tenant_b)
    assert (
        await client.delete(f"/v1/integrations/{b_iid}", headers=tenant_b.headers)
    ).status_code == 204

    listed = await list_connected(app.state.db)
    assert (tenant_a.tenant_id, uuid.UUID(a_iid)) in listed
    assert all(i != uuid.UUID(b_iid) for _, i in listed)  # revoked: not listed

    await sync_all(app.state.db, app.state.settings, app.state.lead_source_transport)
    a_leads = (await client.get("/v1/leads?source=indiamart", headers=tenant_a.headers)).json()
    b_leads = (await client.get("/v1/leads?source=indiamart", headers=tenant_b.headers)).json()
    assert len(a_leads["items"]) == 2 and b_leads["items"] == []


async def test_scheduler_path_exposes_nothing_without_service_flag(
    app_conn,
    tenant_a: Account,
    client: AsyncClient,  # type: ignore[no-untyped-def]
) -> None:
    await _connect(client, tenant_a)
    app_conn.execute("SELECT set_config('app.service', 'something_else', true)")
    assert app_conn.execute("SELECT count(*) FROM integrations").fetchone() == (0,)
    app_conn.rollback()
    # The service flag never opens other tables.
    app_conn.execute("SELECT set_config('app.service', 'lead_sync', true)")
    assert app_conn.execute("SELECT count(*) FROM leads").fetchone() == (0,)
    assert app_conn.execute("SELECT count(*) FROM workflow_runs").fetchone() == (0,)
    app_conn.rollback()


async def test_viewer_cannot_connect(client: AsyncClient, tenant_a: Account, admin_conn) -> None:  # type: ignore[no-untyped-def]
    from tests.conftest import register

    viewer = await register(client, "Viewer Two")
    admin_conn.execute(
        "INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s,%s,'viewer')",
        (tenant_a.tenant_id, viewer.user_id),
    )
    sw = await client.post(
        "/v1/auth/switch-tenant",
        json={"tenant_id": str(tenant_a.tenant_id)},
        headers=viewer.headers,
    )
    vh = {"Authorization": f"Bearer {sw.json()['access_token']}"}
    r = await client.post("/v1/integrations/indiamart", json={"crm_key": CRM_KEY}, headers=vh)
    assert r.status_code == 403
    client.cookies.clear()
