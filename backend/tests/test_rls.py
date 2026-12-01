"""Database-level tenant isolation, tested directly as the runtime app role."""

import uuid

import psycopg
import pytest

from tests.conftest import Account


def _ctx(conn: psycopg.Connection, tenant: uuid.UUID | None, user: uuid.UUID | None = None) -> None:
    conn.execute(
        "SELECT set_config('app.tenant_id', %s, true), set_config('app.user_id', %s, true)",
        (str(tenant) if tenant else "", str(user) if user else ""),
    )


def _insert_lead(conn: psycopg.Connection, tenant: uuid.UUID, name: str) -> uuid.UUID:
    row = conn.execute(
        "INSERT INTO leads (tenant_id, company_name, company_key, source) "
        "VALUES (%s, %s, %s, 'test') RETURNING id",
        (tenant, name, name.lower()),
    ).fetchone()
    assert row is not None
    return row[0]


async def test_rows_visible_only_inside_own_tenant(
    app_conn: psycopg.Connection, tenant_a: Account, tenant_b: Account
) -> None:
    _ctx(app_conn, tenant_a.tenant_id)
    _insert_lead(app_conn, tenant_a.tenant_id, "Alpha Hotel")
    app_conn.commit()
    _ctx(app_conn, tenant_b.tenant_id)
    _insert_lead(app_conn, tenant_b.tenant_id, "Beta Hotel")
    app_conn.commit()

    _ctx(app_conn, tenant_a.tenant_id)
    names = {r[0] for r in app_conn.execute("SELECT company_name FROM leads").fetchall()}
    app_conn.commit()
    assert "Alpha Hotel" in names and "Beta Hotel" not in names

    _ctx(app_conn, None)  # no tenant context: nothing is visible
    assert app_conn.execute("SELECT count(*) FROM leads").fetchone() == (0,)
    assert app_conn.execute("SELECT count(*) FROM business_profiles").fetchone() == (0,)
    assert app_conn.execute("SELECT count(*) FROM tenants").fetchone() == (0,)
    assert app_conn.execute("SELECT count(*) FROM users").fetchone() == (0,)
    app_conn.commit()


async def test_context_is_transaction_local(
    app_conn: psycopg.Connection, tenant_a: Account
) -> None:
    _ctx(app_conn, tenant_a.tenant_id)
    app_conn.commit()  # SET LOCAL ends with the transaction
    assert app_conn.execute("SELECT current_setting('app.tenant_id', true)").fetchone() in (
        ("",),
        (None,),
    )
    app_conn.commit()


async def test_cannot_write_rows_for_another_tenant(
    app_conn: psycopg.Connection, tenant_a: Account, tenant_b: Account
) -> None:
    _ctx(app_conn, tenant_a.tenant_id)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _insert_lead(app_conn, tenant_b.tenant_id, "Sneaky")
    app_conn.rollback()


async def test_cannot_move_row_to_another_tenant(
    app_conn: psycopg.Connection, tenant_a: Account, tenant_b: Account
) -> None:
    _ctx(app_conn, tenant_a.tenant_id)
    lead_id = _insert_lead(app_conn, tenant_a.tenant_id, "Mover")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute(
            "UPDATE leads SET tenant_id = %s WHERE id = %s", (tenant_b.tenant_id, lead_id)
        )
    app_conn.rollback()


async def test_update_and_delete_of_other_tenant_rows_affect_nothing(
    app_conn: psycopg.Connection, tenant_a: Account, tenant_b: Account
) -> None:
    _ctx(app_conn, tenant_b.tenant_id)
    b_lead = _insert_lead(app_conn, tenant_b.tenant_id, "Protected")
    app_conn.commit()
    _ctx(app_conn, tenant_a.tenant_id)
    assert app_conn.execute("UPDATE leads SET notes='x' WHERE id=%s", (b_lead,)).rowcount == 0
    assert app_conn.execute("DELETE FROM leads WHERE id=%s", (b_lead,)).rowcount == 0
    app_conn.commit()


async def test_composite_fk_blocks_cross_tenant_reference(
    app_conn: psycopg.Connection, tenant_a: Account, tenant_b: Account
) -> None:
    """FK checks bypass RLS, so a known foreign UUID must still be refused by the FK."""
    _ctx(app_conn, tenant_b.tenant_id)
    b_customer = app_conn.execute(
        "INSERT INTO customers (tenant_id, company_name) VALUES (%s, 'B Corp') RETURNING id",
        (tenant_b.tenant_id,),
    ).fetchone()[0]  # type: ignore[index]
    app_conn.commit()
    _ctx(app_conn, tenant_a.tenant_id)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        app_conn.execute(
            "INSERT INTO leads (tenant_id, customer_id, company_name, company_key, source) "
            "VALUES (%s, %s, 'A lead', 'a', 'test')",
            (tenant_a.tenant_id, b_customer),
        )
    app_conn.rollback()


async def test_membership_aware_identity_tables(
    app_conn: psycopg.Connection, tenant_a: Account, tenant_b: Account
) -> None:
    # User A sees own user row and own tenant, not tenant B or user B.
    _ctx(app_conn, None, tenant_a.user_id)
    tenants = {r[0] for r in app_conn.execute("SELECT id FROM tenants").fetchall()}
    users = {r[0] for r in app_conn.execute("SELECT id FROM users").fetchall()}
    app_conn.commit()
    assert tenants == {tenant_a.tenant_id}
    assert users == {tenant_a.user_id}

    # User A cannot add itself to tenant B.
    _ctx(app_conn, tenant_a.tenant_id, tenant_a.user_id)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute(
            "INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s,%s,'owner')",
            (tenant_b.tenant_id, tenant_a.user_id),
        )
    app_conn.rollback()


async def test_audit_log_is_append_only(app_conn: psycopg.Connection, tenant_a: Account) -> None:
    _ctx(app_conn, tenant_a.tenant_id)
    assert app_conn.execute("SELECT count(*) FROM audit_logs").fetchone()[0] > 0  # type: ignore[index]
    with pytest.raises(psycopg.errors.RaiseException):
        app_conn.execute("UPDATE audit_logs SET result='tampered'")
    app_conn.rollback()
    _ctx(app_conn, tenant_a.tenant_id)
    with pytest.raises(psycopg.errors.RaiseException):
        app_conn.execute("DELETE FROM audit_logs")
    app_conn.rollback()
