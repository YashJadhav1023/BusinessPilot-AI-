"""Website enquiry form: public link and embeddable HTML form that create leads."""

from httpx import AsyncClient

from tests.conftest import Account

GOOD = {
    "name": "Sunita Patil",
    "company": "Hotel Green Leaf",
    "phone": "+91 98230 11122",
    "email": "sunita@greenleaf.example",
    "city": "Pune",
    "pin_code": "411001",
    "message": "Need 40 jars of 20 litre every week",
    "consent_whatsapp": "yes",
}


async def _form(client: AsyncClient, acct: Account, **extra: object) -> dict:  # type: ignore[type-arg]
    r = await client.post(
        "/v1/enquiry-forms", json={"name": "Website", **extra}, headers=acct.headers
    )
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


async def test_hosted_page_and_submission_create_lead_with_consent(
    client: AsyncClient, tenant_a: Account
) -> None:
    form = await _form(client, tenant_a)
    assert form["public_url"].endswith(f"/v1/public/enquiry/{form['public_key']}")
    assert "<form" in form["embed_html"] and 'name="website"' in form["embed_html"]

    page = await client.get(f"/v1/public/enquiry/{form['public_key']}")
    assert page.status_code == 200 and "Tenant A Water" in page.text
    assert "text/html" in page.headers["content-type"]

    r = await client.post(f"/v1/public/enquiry/{form['public_key']}", data=GOOD)
    assert r.status_code == 200 and "Thank you" in r.text

    leads = (await client.get("/v1/leads?source=website_form", headers=tenant_a.headers)).json()[
        "items"
    ]
    assert len(leads) == 1
    lead = leads[0]
    assert (lead["company_name"], lead["contact_name"], lead["pin_code"]) == (
        "Hotel Green Leaf",
        "Sunita Patil",
        "411001",
    )
    assert "40 jars" in lead["notes"]
    consents = (
        await client.get(f"/v1/consents?lead_id={lead['id']}", headers=tenant_a.headers)
    ).json()["items"]
    assert [(c["channel"], c["status"], c["evidence_source"]) for c in consents] == [
        ("whatsapp", "granted", "website_form")
    ]


async def test_no_consent_box_means_no_consent_record(
    client: AsyncClient, tenant_a: Account
) -> None:
    form = await _form(client, tenant_a)
    body = {k: v for k, v in GOOD.items() if k != "consent_whatsapp"} | {"phone": "9000011111"}
    await client.post(f"/v1/public/enquiry/{form['public_key']}", data=body)
    lead = (await client.get("/v1/leads?source=website_form", headers=tenant_a.headers)).json()[
        "items"
    ][0]
    consents = (
        await client.get(f"/v1/consents?lead_id={lead['id']}", headers=tenant_a.headers)
    ).json()["items"]
    assert consents == []


async def test_redirect_to_thank_you_page(client: AsyncClient, tenant_a: Account) -> None:
    form = await _form(client, tenant_a, thank_you_url="https://greenleaf.example/thanks")
    r = await client.post(f"/v1/public/enquiry/{form['public_key']}", data=GOOD)
    assert r.status_code == 303 and r.headers["location"] == "https://greenleaf.example/thanks"
    bad = await client.post(
        "/v1/enquiry-forms",
        json={"name": "x", "thank_you_url": "javascript:alert(1)"},
        headers=tenant_a.headers,
    )
    assert bad.status_code == 422


async def test_spam_honeypot_and_validation(client: AsyncClient, tenant_a: Account) -> None:
    form = await _form(client, tenant_a)
    url = f"/v1/public/enquiry/{form['public_key']}"
    # Bots fill the hidden "website" field: answered like success, but nothing is stored.
    bot = await client.post(url, data=GOOD | {"website": "http://spam.example"})
    assert bot.status_code == 200
    # Phone or email is required.
    none = await client.post(url, data={"name": "No Contact", "message": "hi"})
    assert none.status_code == 400
    leads = (await client.get("/v1/leads?source=website_form", headers=tenant_a.headers)).json()[
        "items"
    ]
    assert leads == []


async def test_submissions_are_rate_limited_per_ip(client: AsyncClient, tenant_a: Account) -> None:
    form = await _form(client, tenant_a)
    url = f"/v1/public/enquiry/{form['public_key']}"
    codes = [
        (await client.post(url, data=GOOD | {"phone": f"90000{i:05d}"})).status_code
        for i in range(12)
    ]
    assert codes[:10] == [200] * 10 and codes[10:] == [429, 429]


async def test_inactive_unknown_and_cross_tenant(
    client: AsyncClient, tenant_a: Account, tenant_b: Account
) -> None:
    form = await _form(client, tenant_a)
    assert (
        await client.post("/v1/public/enquiry/bpf_does-not-exist", data=GOOD)
    ).status_code == 404
    # B cannot see or change A's form.
    assert (await client.get("/v1/enquiry-forms", headers=tenant_b.headers)).json()["items"] == []
    assert (
        await client.patch(
            f"/v1/enquiry-forms/{form['id']}", json={"active": False}, headers=tenant_b.headers
        )
    ).status_code == 404
    # A turns it off: the public link stops working.
    assert (
        await client.patch(
            f"/v1/enquiry-forms/{form['id']}", json={"active": False}, headers=tenant_a.headers
        )
    ).status_code == 200
    assert (
        await client.post(f"/v1/public/enquiry/{form['public_key']}", data=GOOD)
    ).status_code == 404
    # Submissions never land in another tenant.
    b_leads = (await client.get("/v1/leads?source=website_form", headers=tenant_b.headers)).json()[
        "items"
    ]
    assert b_leads == []


async def test_page_escapes_html(client: AsyncClient, tenant_a: Account) -> None:
    await client.put(
        "/v1/business/profile",
        json={"display_name": "<script>alert(1)</script>", "industry": "water"},
        headers=tenant_a.headers,
    )
    form = await _form(client, tenant_a)
    page = await client.get(f"/v1/public/enquiry/{form['public_key']}")
    assert "<script>alert(1)</script>" not in page.text
    assert "&lt;script&gt;" in page.text
    assert page.headers["content-security-policy"].startswith("default-src 'none'")


async def test_suppressed_contact_is_stored_as_suppressed(
    client: AsyncClient, tenant_a: Account
) -> None:
    await client.post(
        "/v1/suppressions",
        json={"channel": "all", "value_type": "phone", "value": GOOD["phone"]},
        headers=tenant_a.headers,
    )
    form = await _form(client, tenant_a)
    await client.post(f"/v1/public/enquiry/{form['public_key']}", data=GOOD)
    lead = (await client.get("/v1/leads?source=website_form", headers=tenant_a.headers)).json()[
        "items"
    ][0]
    assert lead["status"] == "suppressed"


async def test_consent_never_lands_on_a_lead_with_different_contact_details(
    client: AsyncClient, tenant_a: Account
) -> None:
    """Review finding 1: matching an existing lead by company+city (or email) must not let a
    visitor grant WhatsApp consent for that lead's real phone number."""
    h = tenant_a.headers
    real = await client.post(
        "/v1/leads",
        json={
            "company_name": "Hotel Green Leaf",
            "city": "Pune",
            "phone": "9876500001",
            "source": "manual",
        },
        headers=h,
    )
    lead_id = real.json()["lead"]["id"]
    form = await _form(client, tenant_a)
    attacker = GOOD | {"phone": "9111122222", "email": "", "consent_whatsapp": "yes"}
    r = await client.post(f"/v1/public/enquiry/{form['public_key']}", data=attacker)
    assert r.status_code == 200
    consents = (await client.get(f"/v1/consents?lead_id={lead_id}", headers=h)).json()["items"]
    assert consents == []
    # The visitor's own details are not lost: they are kept on the lead's timeline.
    acts = (await client.get(f"/v1/activities?lead_id={lead_id}", headers=h)).json()["items"]
    assert any("9111122222" in a["summary"] for a in acts)


async def test_same_person_enquiring_again_can_grant_consent(
    client: AsyncClient, tenant_a: Account
) -> None:
    form = await _form(client, tenant_a)
    url = f"/v1/public/enquiry/{form['public_key']}"
    first = {k: v for k, v in GOOD.items() if k != "consent_whatsapp"}
    await client.post(url, data=first)
    await client.post(url, data=GOOD)  # same phone, now ticks the box
    lead = (await client.get("/v1/leads?source=website_form", headers=tenant_a.headers)).json()[
        "items"
    ][0]
    consents = (
        await client.get(f"/v1/consents?lead_id={lead['id']}", headers=tenant_a.headers)
    ).json()["items"]
    assert [c["channel"] for c in consents] == ["whatsapp"]


async def test_patch_null_and_counter_and_unknown_keys(
    client: AsyncClient,
    tenant_a: Account,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    """Review findings 2, 4, 5."""
    form = await _form(client, tenant_a)
    r = await client.patch(
        f"/v1/enquiry-forms/{form['id']}", json={"active": None}, headers=tenant_a.headers
    )
    assert r.status_code == 422

    before = admin_conn.execute("SELECT count(*) FROM login_throttle").fetchone()[0]
    for i in range(5):
        await client.post(f"/v1/public/enquiry/bpf_random_{i}", data=GOOD)
    after = admin_conn.execute("SELECT count(*) FROM login_throttle").fetchone()[0]
    assert after == before  # unknown keys write nothing

    import asyncio

    url = f"/v1/public/enquiry/{form['public_key']}"
    await asyncio.gather(
        *[client.post(url, data=GOOD | {"phone": f"93000{i:05d}"}) for i in range(4)]
    )
    count = admin_conn.execute(
        "SELECT submissions FROM enquiry_forms WHERE id=%s", (form["id"],)
    ).fetchone()[0]
    assert count == 4
