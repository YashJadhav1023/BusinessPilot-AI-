"""Migration tests: upgrade, downgrade, re-upgrade, RLS registry and role hardening."""

from collections.abc import Iterator

import psycopg
import pytest

from tests.conftest import PgEnv, create_database, drop_database, new_pg_env, run_alembic

GLOBAL_TABLES = {"alembic_version"}


@pytest.fixture(scope="module")
def fresh() -> Iterator[PgEnv]:
    env = new_pg_env("bpmig")
    create_database(
        env.admin_url, env.db_name, env.migrator, env.migrator_pw, env.app_role, env.app_pw
    )
    try:
        yield env
    finally:
        drop_database(env.admin_url, env.db_name, [env.app_role, env.migrator])


def _tables(env: PgEnv) -> set[str]:
    with psycopg.connect(env.url("admin")) as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        ).fetchall()
    return {r[0] for r in rows}


def test_upgrade_downgrade_upgrade(fresh: PgEnv) -> None:
    url = fresh.url("migrator", "psycopg")
    run_alembic(url, "head")
    assert {"tenants", "users", "leads", "import_jobs"} <= _tables(fresh)

    run_alembic(url, "0001_identity_tenancy", downgrade=True)
    assert "leads" not in _tables(fresh)
    assert "tenants" in _tables(fresh)

    run_alembic(url, "base", downgrade=True)
    assert _tables(fresh) <= GLOBAL_TABLES

    run_alembic(url, "head")
    assert {"tenants", "leads"} <= _tables(fresh)


def test_every_table_has_forced_rls_and_a_policy(pg: PgEnv) -> None:
    with psycopg.connect(pg.url("admin")) as conn:
        rows = conn.execute("""
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                   (SELECT count(*) FROM pg_policies p WHERE p.tablename = c.relname)
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r'
        """).fetchall()
    missing = [
        name
        for name, rls, forced, policies in rows
        if name not in GLOBAL_TABLES and not (rls and forced and policies > 0)
    ]
    assert missing == []
    assert len(rows) > 10


def test_tenant_tables_with_tenant_id_use_tenant_policy(pg: PgEnv) -> None:
    with psycopg.connect(pg.url("admin")) as conn:
        tenant_tables = {
            r[0]
            for r in conn.execute("""
            SELECT table_name FROM information_schema.columns
            WHERE table_schema = 'public' AND column_name = 'tenant_id'
        """).fetchall()
        }
        policy_text = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT tablename, string_agg(coalesce(qual, '') || coalesce(with_check, ''), ' ') "
                "FROM pg_policies GROUP BY tablename"
            ).fetchall()
        }
    # user_sessions is user-owned (policy on user_id); every other tenant_id table must
    # compare tenant_id with current_tenant_id().
    for table in tenant_tables - {"user_sessions"}:
        assert "current_tenant_id()" in policy_text.get(table, ""), table


def test_app_role_is_not_privileged_and_owns_nothing(pg: PgEnv) -> None:
    with psycopg.connect(pg.url("admin")) as conn:
        superuser, bypass = conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s", (pg.app_role,)
        ).fetchone()  # type: ignore[misc]
        owned = conn.execute(
            "SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tableowner = %s",
            (pg.app_role,),
        ).fetchone()
        mig_super, mig_bypass = conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s", (pg.migrator,)
        ).fetchone()  # type: ignore[misc]
    assert (superuser, bypass) == (False, False)
    assert (mig_super, mig_bypass) == (False, False)
    assert owned == (0,)


def test_app_role_cannot_disable_rls_or_truncate(pg: PgEnv) -> None:
    for sql in (
        "ALTER TABLE leads DISABLE ROW LEVEL SECURITY",
        "ALTER TABLE leads NO FORCE ROW LEVEL SECURITY",
        "DROP POLICY tenant_isolation ON leads",
        "TRUNCATE leads",
    ):
        with (
            psycopg.connect(pg.url("app")) as conn,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            conn.execute(sql)


def test_orm_models_match_migrated_schema(pg: PgEnv) -> None:
    from app.db.models import Base

    with psycopg.connect(pg.url("admin")) as conn:
        rows = conn.execute("""
            SELECT table_name, column_name, is_nullable FROM information_schema.columns
            WHERE table_schema = 'public'
        """).fetchall()
    db_cols = {(t, c): n == "YES" for t, c, n in rows}
    problems = []
    for table in Base.metadata.tables.values():
        for col in table.columns:
            key = (table.name, col.name)
            if key not in db_cols:
                problems.append(f"missing column {key}")
            elif db_cols[key] != col.nullable and not col.primary_key:
                problems.append(f"nullability differs {key}")
    assert problems == []
