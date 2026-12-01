"""Cross-tenant isolation through the REST API (IDOR checks on every resource)."""

import io

from httpx import AsyncClient

from tests.conftest import Account


async def _seed(client: AsyncClient, acct: Account) -> dict[str, str]:
    h = acct.headers
    product = (
        await client.post("/v1/products", json={"name": "20L Jar", "sku": "JAR20"}, headers=h)
    ).json()["id"]
    variant = (
        await client.post(f"/v1/products/{product}/variants", json={"name": "Chilled"}, headers=h)
    ).json()["id"]
    price = (
        await client.post(
            f"/v1/products/{product}/prices",
            json={"min_quantity": "1", "unit_price": "60.00"},
            headers=h,
        )
    ).json()["id"]
    customer = (
        await client.post("/v1/customers", json={"company_name": "Hotel Sai"}, headers=h)
    ).json()["id"]
    lead = (
        await client.post(
            "/v1/leads",
            json={"company_name": "Cafe One", "source": "manual", "phone": "9800000001"},
            headers=h,
        )
    ).json()["lead"]["id"]
    consent = (
        await client.post(
            "/v1/consents",
            json={
                "lead_id": lead,
                "channel": "whatsapp",
                "purpose": "order updates",
                "status": "granted",
            },
            headers=h,
        )
    ).json()["id"]
    suppression = (
        await client.post(
            "/v1/suppressions",
            json={"channel": "email", "value_type": "email", "value": "stop@example.com"},
            headers=h,
        )
    ).json()["id"]
    job = (
        await client.post(
            "/v1/leads/imports",
            data={"kind": "leads", "source": "csv"},
            files={"file": ("l.csv", io.BytesIO(b"company_name\nX Ltd\n"), "text/csv")},
            headers=h,
        )
    ).json()["id"]
    return {
        "product": product,
        "variant": variant,
        "price": price,
        "customer": customer,
        "lead": lead,
        "consent": consent,
        "suppression": suppression,
        "job": job,
    }


async def test_other_tenant_resources_are_invisible_and_immutable(
    client: AsyncClient, tenant_a: Account, tenant_b: Account
) -> None:
    b = await _seed(client, tenant_b)
    h = tenant_a.headers

    reads = [
        f"/v1/products/{b['product']}",
        f"/v1/products/{b['product']}/variants",
        f"/v1/products/{b['product']}/prices",
        f"/v1/customers/{b['customer']}",
        f"/v1/customers/{b['customer']}/contacts",
        f"/v1/leads/{b['lead']}",
        f"/v1/leads/imports/{b['job']}",
    ]
    for url in reads:
        assert (await client.get(url, headers=h)).status_code == 404, url

    writes = [
        ("PATCH", f"/v1/products/{b['product']}", {"name": "pwned"}),
        ("DELETE", f"/v1/products/{b['product']}", None),
        ("POST", f"/v1/products/{b['product']}/variants", {"name": "x"}),
        ("PATCH", f"/v1/products/{b['product']}/variants/{b['variant']}", {"name": "x"}),
        ("POST", f"/v1/products/{b['product']}/prices", {"unit_price": "1"}),
        ("DELETE", f"/v1/products/{b['product']}/prices/{b['price']}", None),
        ("PATCH", f"/v1/customers/{b['customer']}", {"notes": "x"}),
        ("POST", f"/v1/customers/{b['customer']}/contacts", {"name": "x"}),
        ("PATCH", f"/v1/leads/{b['lead']}", {"status": "won"}),
        ("POST", "/v1/activities", {"lead_id": b["lead"], "activity_type": "note", "summary": "x"}),
        (
            "POST",
            "/v1/consents",
            {"lead_id": b["lead"], "channel": "email", "purpose": "marketing", "status": "granted"},
        ),
        ("POST", f"/v1/consents/{b['consent']}/withdraw", None),
        ("DELETE", f"/v1/suppressions/{b['suppression']}", None),
    ]
    for method, url, body in writes:
        r = await client.request(method, url, json=body, headers=h)
        assert r.status_code == 404, (method, url, r.status_code)

    # A's own lead cannot be linked to B's customer.
    a_lead = (
        await client.post(
            "/v1/leads", json={"company_name": "A Shop", "source": "manual"}, headers=h
        )
    ).json()["lead"]["id"]
    r = await client.patch(f"/v1/leads/{a_lead}", json={"customer_id": b["customer"]}, headers=h)
    assert r.status_code == 404

    # Lists and exports contain only A's rows.
    for url in (
        "/v1/products",
        "/v1/customers",
        "/v1/leads",
        "/v1/suppressions",
        "/v1/consents",
        "/v1/activities",
    ):
        items = (await client.get(url, headers=h)).json()["items"]
        assert all(i["id"] not in b.values() for i in items), url
    assert "Hotel Sai" not in (await client.get("/v1/customers/export", headers=h)).text
    assert "Cafe One" not in (await client.get("/v1/leads/export", headers=h)).text

    # B's data is unchanged.
    hb = tenant_b.headers
    assert (await client.get(f"/v1/products/{b['product']}", headers=hb)).json()["active"] is True
    assert (await client.get(f"/v1/leads/{b['lead']}", headers=hb)).json()["status"] == "new"


async def test_request_body_cannot_choose_tenant(
    client: AsyncClient, tenant_a: Account, tenant_b: Account
) -> None:
    r = await client.post(
        "/v1/leads",
        json={"company_name": "X", "source": "manual", "tenant_id": str(tenant_b.tenant_id)},
        headers=tenant_a.headers,
    )
    assert r.status_code == 422
    r = await client.post(
        "/v1/products",
        json={"name": "Y", "tenant_id": str(tenant_b.tenant_id)},
        headers=tenant_a.headers,
    )
    assert r.status_code == 422


async def test_worker_cannot_process_other_tenant_job(
    client: AsyncClient,
    tenant_a: Account,
    tenant_b: Account,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    """A worker task given tenant A's context cannot see or change tenant B's job."""
    from app.worker.tasks.leads import process_import_job

    admin_conn.execute(
        "INSERT INTO import_jobs (id, tenant_id, kind, source, payload) "
        "VALUES (gen_random_uuid(), %s, 'leads', 'csv', %s) RETURNING id",
        (tenant_b.tenant_id, b"company_name\nB Only Ltd\n"),
    )
    job_id = admin_conn.execute(
        "SELECT id FROM import_jobs WHERE tenant_id=%s AND status='queued' "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_b.tenant_id,),
    ).fetchone()[0]

    import anyio

    result = await anyio.to_thread.run_sync(
        lambda: process_import_job.apply(args=[str(tenant_a.tenant_id), str(job_id)]).get()
    )
    assert result == "not_found"
    status = admin_conn.execute("SELECT status FROM import_jobs WHERE id=%s", (job_id,)).fetchone()[
        0
    ]
    assert status == "queued"
