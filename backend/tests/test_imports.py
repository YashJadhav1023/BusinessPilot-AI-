"""CSV import through the API and the Celery task (eager mode in tests)."""

import io

from httpx import AsyncClient

from tests.conftest import Account

LEADS_CSV = (
    "Company Name,Contact Name,Phone,Email,City,PIN Code\n"
    "Hotel Sunrise,Asha,+91 98200 11111,asha@sunrise.com,Pune,411001\n"
    "Hotel Sunrise Pvt Ltd,Asha,9820011111,,Pune,411001\n"  # duplicate by phone
    "Cafe Blue,,,,Mumbai,400001\n"
    ",No Company,,,,\n"  # error: company_name
    "Bad Pin Ltd,,,,Pune,4110\n"  # error: pin_code
    "Bad Email Ltd,,,not-an-email,Pune,\n"  # error: email
)


async def _import(
    client: AsyncClient, acct: Account, body: bytes, kind: str = "leads", source: str = "csv_upload"
) -> dict:  # type: ignore[type-arg]
    r = await client.post(
        "/v1/leads/imports",
        data={"kind": kind, "source": source},
        files={"file": ("list.csv", io.BytesIO(body), "text/csv")},
        headers=acct.headers,
    )
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    job = (await client.get(f"/v1/leads/imports/{job_id}", headers=acct.headers)).json()
    return job  # type: ignore[no-any-return]


async def test_lead_import_dedupes_and_reports_row_errors(
    client: AsyncClient,
    tenant_a: Account,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    job = await _import(client, tenant_a, LEADS_CSV.encode())
    assert job["status"] == "succeeded"
    assert (
        job["total_rows"],
        job["created_count"],
        job["duplicate_count"],
        job["error_count"],
    ) == (6, 2, 1, 3)
    assert sorted(e["row"] for e in job["errors"]) == [5, 6, 7]
    payload = admin_conn.execute(
        "SELECT payload FROM import_jobs WHERE id=%s", (job["id"],)
    ).fetchone()[0]
    assert payload is None  # uploaded file is not kept after processing

    leads = (await client.get("/v1/leads?source=csv_upload", headers=tenant_a.headers)).json()
    assert {x["company_name"] for x in leads["items"]} == {"Hotel Sunrise", "Cafe Blue"}

    # Importing the same file again creates nothing new.
    again = await _import(client, tenant_a, LEADS_CSV.encode())
    assert (again["created_count"], again["duplicate_count"]) == (0, 3)


async def test_customer_import_and_export(client: AsyncClient, tenant_a: Account) -> None:
    body = b"company_name,phone,city\nDepot One,9811111111,Pune\nDepot One,9811111111,Pune\n"
    job = await _import(client, tenant_a, body, kind="customers", source="old_crm")
    assert (job["created_count"], job["duplicate_count"]) == (1, 1)
    csv_text = (await client.get("/v1/customers/export", headers=tenant_a.headers)).text
    assert "Depot One" in csv_text and "old_crm" in csv_text


async def test_bad_files_fail_cleanly(client: AsyncClient, tenant_a: Account) -> None:
    job = await _import(client, tenant_a, b"name,phone\nX,1\n")
    assert job["status"] == "failed"
    assert "company_name" in job["errors"][0]["message"]

    job = await _import(client, tenant_a, b"\xff\xfe\x00bad")
    assert job["status"] == "failed" and "UTF-8" in job["errors"][0]["message"]

    empty = await client.post(
        "/v1/leads/imports",
        data={"source": "csv"},
        files={"file": ("e.csv", io.BytesIO(b""), "text/csv")},
        headers=tenant_a.headers,
    )
    assert empty.status_code == 400


async def test_import_size_limit(client: AsyncClient, tenant_a: Account, app) -> None:  # type: ignore[no-untyped-def]
    big = b"company_name\n" + b"A" * (app.state.settings.MAX_IMPORT_BYTES + 10)
    r = await client.post(
        "/v1/leads/imports",
        data={"source": "csv"},
        files={"file": ("big.csv", io.BytesIO(big), "text/csv")},
        headers=tenant_a.headers,
    )
    assert r.status_code == 413


async def test_enqueue_failure_marks_job_failed(
    client: AsyncClient,
    tenant_a: Account,
    admin_conn,  # type: ignore[no-untyped-def]
    monkeypatch,  # type: ignore[no-untyped-def]
) -> None:
    """If the queue is down, the job must not stay 'queued' with its file kept (finding 3)."""
    from app.worker.tasks import leads as tasks

    def broken(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise ConnectionError("broker unreachable")

    monkeypatch.setattr(tasks.process_import_job, "apply_async", broken)
    r = await client.post(
        "/v1/leads/imports",
        data={"source": "csv"},
        files={"file": ("q.csv", io.BytesIO(b"company_name\nQueue Down Ltd\n"), "text/csv")},
        headers=tenant_a.headers,
    )
    assert r.status_code == 503
    row = admin_conn.execute(
        "SELECT status, payload FROM import_jobs WHERE tenant_id = %s ORDER BY created_at DESC "
        "LIMIT 1",
        (tenant_a.tenant_id,),
    ).fetchone()
    assert row == ("failed", None)
