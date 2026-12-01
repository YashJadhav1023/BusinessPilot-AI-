"""Milestone 2 behaviour: catalogue, price tiers, customers, leads, consent, suppression."""

import io

from httpx import AsyncClient

from tests.conftest import Account, register


async def test_product_catalogue_variants_and_price_tiers(
    client: AsyncClient, tenant_a: Account
) -> None:
    h = tenant_a.headers
    p = await client.post(
        "/v1/products", json={"name": "20L Water Jar", "sku": "JAR-20", "unit": "jar"}, headers=h
    )
    assert p.status_code == 201
    pid = p.json()["id"]
    assert (
        await client.post("/v1/products", json={"name": "Dup", "sku": "JAR-20"}, headers=h)
    ).status_code == 409

    v = await client.post(f"/v1/products/{pid}/variants", json={"name": "Chilled"}, headers=h)
    assert v.status_code == 201

    t1 = await client.post(
        f"/v1/products/{pid}/prices",
        json={"min_quantity": "1", "max_quantity": "49", "unit_price": "60"},
        headers=h,
    )
    t2 = await client.post(
        f"/v1/products/{pid}/prices", json={"min_quantity": "50", "unit_price": "52.50"}, headers=h
    )
    assert t1.status_code == t2.status_code == 201
    overlap = await client.post(
        f"/v1/products/{pid}/prices",
        json={"min_quantity": "40", "max_quantity": "60", "unit_price": "55"},
        headers=h,
    )
    assert overlap.status_code == 409
    bad = await client.post(
        f"/v1/products/{pid}/prices",
        json={"min_quantity": "10", "max_quantity": "5", "unit_price": "1"},
        headers=h,
    )
    assert bad.status_code == 422
    prices = (await client.get(f"/v1/products/{pid}/prices", headers=h)).json()["items"]
    assert [x["unit_price"] for x in prices] == ["60.00", "52.50"]

    assert (await client.delete(f"/v1/products/{pid}", headers=h)).status_code == 204
    active = (await client.get("/v1/products", headers=h)).json()["items"]
    everything = (await client.get("/v1/products?active_only=false", headers=h)).json()["items"]
    assert pid not in [x["id"] for x in active] and pid in [x["id"] for x in everything]


async def test_customer_search_filters_and_pagination(
    client: AsyncClient, tenant_a: Account
) -> None:
    h = tenant_a.headers
    for i in range(5):
        await client.post(
            "/v1/customers",
            json={
                "company_name": f"Hotel {i}",
                "city": "Pune" if i % 2 else "Mumbai",
                "business_type": "hotel",
            },
            headers=h,
        )
    await client.post(
        "/v1/customers", json={"company_name": "100% Pure Cafe", "city": "Pune"}, headers=h
    )
    pune = (await client.get("/v1/customers?city=pune", headers=h)).json()["items"]
    assert len(pune) == 3
    # LIKE wildcards in the search text are literal, not patterns.
    pct = (await client.get("/v1/customers", params={"q": "100%"}, headers=h)).json()["items"]
    assert [c["company_name"] for c in pct] == ["100% Pure Cafe"]

    first = (await client.get("/v1/customers?limit=4", headers=h)).json()
    assert len(first["items"]) == 4 and first["next_cursor"]
    second = (
        await client.get(f"/v1/customers?limit=4&cursor={first['next_cursor']}", headers=h)
    ).json()
    ids = [c["id"] for c in first["items"] + second["items"]]
    assert len(ids) == len(set(ids)) == 6 and second["next_cursor"] is None
    assert (await client.get("/v1/customers?cursor=garbage!!", headers=h)).status_code == 400

    cid = first["items"][0]["id"]
    contact = await client.post(
        f"/v1/customers/{cid}/contacts",
        json={"name": "Ravi", "phone": "+91 98111 22233", "is_primary": True},
        headers=h,
    )
    assert contact.status_code == 201


async def test_lead_dedupe_rules(client: AsyncClient, tenant_a: Account) -> None:
    h = tenant_a.headers
    first = await client.post(
        "/v1/leads",
        json={
            "company_name": "Shree Ganesh Traders Pvt Ltd",
            "city": "Pune",
            "source": "manual",
            "phone": "+91 98765-43210",
            "email": "Buy@Ganesh.com",
        },
        headers=h,
    )
    assert first.status_code == 201 and first.json()["dedupe"]["is_duplicate"] is False
    lead_id = first.json()["lead"]["id"]

    cases = [
        ({"company_name": "Other", "source": "manual", "phone": "09876543210"}, "phone"),
        ({"company_name": "Other", "source": "manual", "email": "buy@ganesh.com"}, "email"),
        ({"company_name": "Shree Ganesh Traders", "city": "pune", "source": "x"}, "company_city"),
    ]
    for body, matched in cases:
        r = await client.post("/v1/leads", json=body, headers=h)
        assert r.status_code == 200, body
        assert r.json()["dedupe"] == {
            "is_duplicate": True,
            "matched_on": matched,
            "existing_lead_id": lead_id,
        }

    ref = {"company_name": "IndiaMART Buyer", "source": "indiamart", "source_reference": "IM-1"}
    assert (await client.post("/v1/leads", json=ref, headers=h)).status_code == 201
    again = await client.post("/v1/leads", json=ref | {"company_name": "Renamed"}, headers=h)
    assert again.json()["dedupe"]["matched_on"] == "source_reference"

    # Deduplication is per tenant: another tenant can hold the same phone number.
    other = await register(client, "Other Tenant")
    r = await client.post(
        "/v1/leads",
        json={"company_name": "Other", "source": "manual", "phone": "9876543210"},
        headers=other.headers,
    )
    assert r.status_code == 201


async def test_lead_pipeline_status_changes_and_audit(
    client: AsyncClient,
    tenant_a: Account,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    h = tenant_a.headers
    lid = (
        await client.post(
            "/v1/leads", json={"company_name": "Pipeline Co", "source": "m"}, headers=h
        )
    ).json()["lead"]["id"]
    assert (await client.patch(f"/v1/leads/{lid}", json={"status": "qualified"}, headers=h)).json()[
        "status"
    ] == "qualified"
    assert (
        await client.patch(f"/v1/leads/{lid}", json={"status": "bogus"}, headers=h)
    ).status_code == 422
    counts = (await client.get("/v1/leads/pipeline", headers=h)).json()["counts"]
    assert counts["qualified"] == 1 and counts["new"] == 0
    filtered = (await client.get("/v1/leads?status=qualified", headers=h)).json()["items"]
    assert [x["id"] for x in filtered] == [lid]
    meta = admin_conn.execute(
        "SELECT metadata FROM audit_logs WHERE resource_id=%s AND action='lead.update'", (lid,)
    ).fetchone()[0]
    assert meta["status_from"] == "new" and meta["status_to"] == "qualified"


async def test_export_neutralises_formula_injection(client: AsyncClient, tenant_a: Account) -> None:
    h = tenant_a.headers
    await client.post(
        "/v1/leads",
        json={"company_name": '=HYPERLINK("http://evil")', "source": "manual"},
        headers=h,
    )
    csv_text = (await client.get("/v1/leads/export", headers=h)).text
    assert csv_text.splitlines()[0].startswith("company_name,")
    assert "'=HYPERLINK" in csv_text


async def test_suppression_marks_leads_and_blocks_contact(
    client: AsyncClient, tenant_a: Account, app: object
) -> None:
    h = tenant_a.headers
    lid = (
        await client.post(
            "/v1/leads",
            json={"company_name": "Opt Out Co", "source": "m", "phone": "9000000009"},
            headers=h,
        )
    ).json()
    lead_id = lid["lead"]["id"]
    consent = await client.post(
        "/v1/consents",
        json={
            "lead_id": lead_id,
            "channel": "whatsapp",
            "purpose": "order updates",
            "status": "granted",
            "evidence_source": "web_form",
        },
        headers=h,
    )
    assert consent.status_code == 201

    import uuid

    from app.auth.identity import Identity
    from app.policy.contact import can_contact

    db = app.state.db  # type: ignore[attr-defined]
    ident = Identity(tenant_a.user_id, tenant_a.tenant_id, uuid.uuid4(), "owner")
    async with db.for_identity(ident) as session:
        assert (await can_contact(session, channel="whatsapp", lead_id=uuid.UUID(lead_id))).allowed
        assert (
            await can_contact(session, channel="email", lead_id=uuid.UUID(lead_id))
        ).reason == "no_consent"

    s = await client.post(
        "/v1/suppressions",
        json={"channel": "all", "value_type": "phone", "value": "+91 90000 00009"},
        headers=h,
    )
    assert s.status_code == 201 and s.json()["value_normalized"] == "9000000009"
    assert (
        await client.post(
            "/v1/suppressions",
            json={"channel": "all", "value_type": "phone", "value": "9000000009"},
            headers=h,
        )
    ).status_code == 409
    assert (await client.get(f"/v1/leads/{lead_id}", headers=h)).json()["status"] == "suppressed"
    async with db.for_identity(ident) as session:
        decision = await can_contact(session, channel="whatsapp", lead_id=uuid.UUID(lead_id))
    assert (decision.allowed, decision.reason) == (False, "suppressed")

    # A new lead whose email is already suppressed starts as suppressed.
    await client.post(
        "/v1/suppressions",
        json={"channel": "all", "value_type": "email", "value": "No@Spam.com"},
        headers=h,
    )
    new = await client.post(
        "/v1/leads",
        json={"company_name": "Fresh Inc", "source": "m", "email": "no@spam.com"},
        headers=h,
    )
    assert new.status_code == 201 and new.json()["lead"]["status"] == "suppressed"


async def test_consent_withdraw(client: AsyncClient, tenant_a: Account) -> None:
    h = tenant_a.headers
    cid = (
        await client.post("/v1/customers", json={"company_name": "Consent Co"}, headers=h)
    ).json()["id"]
    c = (
        await client.post(
            "/v1/consents",
            json={
                "customer_id": cid,
                "channel": "email",
                "purpose": "newsletter",
                "status": "granted",
            },
            headers=h,
        )
    ).json()
    w = await client.post(f"/v1/consents/{c['id']}/withdraw", headers=h)
    assert w.status_code == 200
    assert w.json()["status"] == "withdrawn" and w.json()["withdrawn_at"]
    assert (
        await client.post(
            "/v1/consents",
            json={"channel": "email", "purpose": "xx", "status": "granted"},
            headers=h,
        )
    ).status_code == 422


async def test_role_permissions(client: AsyncClient, tenant_a: Account, admin_conn) -> None:  # type: ignore[no-untyped-def]
    """A viewer can read but not write; enforced server-side by role."""
    viewer = await register(client, "Viewer Home")
    admin_conn.execute(
        "INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s,%s,'viewer')",
        (tenant_a.tenant_id, viewer.user_id),
    )
    switched = await client.post(
        "/v1/auth/switch-tenant",
        json={"tenant_id": str(tenant_a.tenant_id)},
        headers=viewer.headers,
    )
    vh = {"Authorization": f"Bearer {switched.json()['access_token']}"}
    assert (await client.get("/v1/leads", headers=vh)).status_code == 200
    assert (
        await client.post("/v1/leads", json={"company_name": "No", "source": "m"}, headers=vh)
    ).status_code == 403
    assert (
        await client.put(
            "/v1/business/profile", json={"display_name": "x" * 3, "industry": "water"}, headers=vh
        )
    ).status_code == 403
    assert (await client.get("/v1/leads/export", headers=vh)).status_code == 403
    files = {"file": ("a.csv", io.BytesIO(b"company_name\nA\n"), "text/csv")}
    assert (
        await client.post("/v1/leads/imports", data={"source": "csv"}, files=files, headers=vh)
    ).status_code == 403
    client.cookies.clear()


async def test_business_profile_update_validates_pin_codes(
    client: AsyncClient, tenant_a: Account
) -> None:
    h = tenant_a.headers
    body = {
        "display_name": "Aqua Wholesale",
        "industry": "packaged_drinking_water",
        "serviceable_pin_codes": ["411001", "411001", "411002"],
        "serviceable_regions": ["Pune"],
        "business_rules": {"min_order_jars": 10},
    }
    r = await client.put("/v1/business/profile", json=body, headers=h)
    assert r.status_code == 200
    assert r.json()["serviceable_pin_codes"] == ["411001", "411002"]
    bad = await client.put(
        "/v1/business/profile", json=body | {"serviceable_pin_codes": ["12AB"]}, headers=h
    )
    assert bad.status_code == 422


async def test_patch_refuses_null_for_required_fields(
    client: AsyncClient, tenant_a: Account
) -> None:
    h = tenant_a.headers
    lid = (
        await client.post("/v1/leads", json={"company_name": "Null Co", "source": "m"}, headers=h)
    ).json()["lead"]["id"]
    pid = (await client.post("/v1/products", json={"name": "Null Jar"}, headers=h)).json()["id"]
    cid = (
        await client.post("/v1/customers", json={"company_name": "Null Cust"}, headers=h)
    ).json()["id"]
    cases = [
        (f"/v1/leads/{lid}", {"company_name": None}),
        (f"/v1/leads/{lid}", {"status": None}),
        (f"/v1/products/{pid}", {"name": None}),
        (f"/v1/products/{pid}", {"active": None}),
        (f"/v1/customers/{cid}", {"company_name": None}),
        (f"/v1/tenants/{tenant_a.tenant_id}", {"name": None}),
    ]
    for url, body in cases:
        r = await client.patch(url, json=body, headers=h)
        assert r.status_code == 422, (url, body, r.status_code)
    # Optional fields can still be cleared.
    r = await client.patch(f"/v1/leads/{lid}", json={"city": None, "notes": None}, headers=h)
    assert r.status_code == 200 and r.json()["city"] is None


async def test_price_tiers_with_separate_validity_dates_do_not_overlap(
    client: AsyncClient, tenant_a: Account
) -> None:
    """A future price change for the same quantities is allowed (finding 5)."""
    h = tenant_a.headers
    pid = (await client.post("/v1/products", json={"name": "Dated Jar"}, headers=h)).json()["id"]
    url = f"/v1/products/{pid}/prices"
    current = {"min_quantity": "1", "unit_price": "60", "valid_until": "2027-01-01T00:00:00Z"}
    future = {"min_quantity": "1", "unit_price": "65", "valid_from": "2027-01-01T00:00:00Z"}
    clash = {"min_quantity": "1", "unit_price": "70", "valid_from": "2026-12-15T00:00:00Z"}
    assert (await client.post(url, json=current, headers=h)).status_code == 201
    assert (await client.post(url, json=future, headers=h)).status_code == 201
    assert (await client.post(url, json=clash, headers=h)).status_code == 409


async def test_duplicate_insert_race_returns_existing_lead(
    client: AsyncClient,
    tenant_a: Account,
    monkeypatch,  # type: ignore[no-untyped-def]
) -> None:
    """If a parallel request inserts the same lead between check and insert, the unique index
    fires; the API must answer with the existing lead, not a 500 (finding 4)."""
    from app.leads import service

    h = tenant_a.headers
    body = {"company_name": "Race Ltd", "source": "indiamart", "source_reference": "IM-RACE"}
    first = await client.post("/v1/leads", json=body, headers=h)
    assert first.status_code == 201

    real = service.find_duplicate
    calls = {"n": 0}

    async def miss_once(session, f):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:
            return None, None  # simulate the other request not being visible yet
        return await real(session, f)

    monkeypatch.setattr(service, "find_duplicate", miss_once)
    second = await client.post("/v1/leads", json=body, headers=h)
    assert second.status_code == 200
    assert second.json()["dedupe"]["existing_lead_id"] == first.json()["lead"]["id"]
