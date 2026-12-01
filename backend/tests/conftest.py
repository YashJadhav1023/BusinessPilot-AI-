"""Test harness. Every test runs against a real PostgreSQL 16, never a mock or SQLite,
because tenant isolation is enforced by PostgreSQL row-level security.

Superuser URL: TEST_PG_ADMIN_URL, else <repo>/.localdb/admin-url (scripts/dev-db.ps1).
psql binary:   PSQL_BIN, else %USERPROFILE%/.local/pgsql16/pgsql/bin/psql(.exe), else `psql`.

Per test session this creates a throwaway database plus throwaway migrator/app roles
using the real infrastructure/postgres-init SQL, migrates it as the migrator role and
runs the app as the non-owner app role. Everything is dropped at the end.
"""

import os
import secrets
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
INIT_SQL = REPO / "infrastructure" / "postgres-init" / "01-create-app-roles.sql"


def _admin_url() -> str:
    url = os.environ.get("TEST_PG_ADMIN_URL")
    if not url:
        f = REPO / ".localdb" / "admin-url"
        if not f.exists():
            pytest.exit(
                "No PostgreSQL for tests: set TEST_PG_ADMIN_URL or run scripts/dev-db.ps1",
                returncode=2,
            )
        url = f.read_text().strip()
    return url


def _psql_bin() -> str:
    if os.environ.get("PSQL_BIN"):
        return os.environ["PSQL_BIN"]
    local = Path.home() / ".local" / "pgsql16" / "pgsql" / "bin"
    for name in ("psql.exe", "psql"):
        if (local / name).exists():
            return str(local / name)
    found = shutil.which("psql")
    if not found:
        pytest.exit("psql not found: set PSQL_BIN", returncode=2)
    return found


def _with(
    url: str,
    *,
    user: str | None = None,
    password: str | None = None,
    db: str | None = None,
    driver: str | None = None,
) -> str:
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    port = f":{parts.port}" if parts.port else ""
    u = user if user is not None else (parts.username or "")
    p = password if password is not None else (parts.password or "")
    auth = f"{u}:{p}@" if p else f"{u}@"
    scheme = f"postgresql+{driver}" if driver else "postgresql"
    path = f"/{db}" if db else parts.path
    return urlunsplit((scheme, f"{auth}{host}{port}", path, "", ""))


@dataclass
class PgEnv:
    admin_url: str
    db_name: str
    migrator: str
    migrator_pw: str
    app_role: str
    app_pw: str

    def url(self, role: str, driver: str | None = None, db: str | None = None) -> str:
        user, pw = (
            (self.migrator, self.migrator_pw)
            if role == "migrator"
            else ((self.app_role, self.app_pw) if role == "app" else (None, None))
        )
        return _with(self.admin_url, user=user, password=pw, db=db or self.db_name, driver=driver)


def create_database(
    admin_url: str, name: str, migrator: str, migrator_pw: str, app_role: str, app_pw: str
) -> None:
    with psycopg.connect(_with(admin_url), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    env = {**os.environ, "PGPASSWORD": urlsplit(admin_url).password or ""}
    parts = urlsplit(admin_url)
    subprocess.run(  # noqa: S603 - fixed argv, test-only
        [
            _psql_bin(),
            "-h",
            parts.hostname or "127.0.0.1",
            "-p",
            str(parts.port or 5432),
            "-U",
            parts.username or "postgres",
            "-d",
            name,
            "-q",
            "-X",
            "-v",
            f"db_name={name}",
            "-v",
            f"migrator_user={migrator}",
            "-v",
            f"migrator_password={migrator_pw}",
            "-v",
            f"app_user={app_role}",
            "-v",
            f"app_password={app_pw}",
            "-f",
            str(INIT_SQL),
        ],
        check=True,
        env=env,
        capture_output=True,
    )


def drop_database(admin_url: str, name: str, roles: list[str]) -> None:
    with psycopg.connect(_with(admin_url), autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        for role in roles:
            # Roles own nothing outside the dropped database, so DROP ROLE is enough.
            conn.execute(f'DROP ROLE IF EXISTS "{role}"')


def run_alembic(url: str, target: str = "head", downgrade: bool = False) -> None:
    from alembic.config import Config

    from alembic import command

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    cfg.attributes["url"] = url
    (command.downgrade if downgrade else command.upgrade)(cfg, target)


def new_pg_env(prefix: str) -> PgEnv:
    tag = secrets.token_hex(4)
    return PgEnv(
        _admin_url(),
        f"{prefix}_{tag}",
        f"{prefix}_mig_{tag}",
        secrets.token_hex(16),
        f"{prefix}_app_{tag}",
        secrets.token_hex(16),
    )


@pytest.fixture(scope="session")
def pg() -> Iterator[PgEnv]:
    env = new_pg_env("bptest")
    create_database(
        env.admin_url, env.db_name, env.migrator, env.migrator_pw, env.app_role, env.app_pw
    )
    try:
        run_alembic(env.url("migrator", "psycopg"))
        os.environ.update(
            DATABASE_URL=env.url("app", "asyncpg"),
            APP_SECRET_KEY="test-app-secret-" + "x" * 32,
            JWT_SIGNING_KEY="test-jwt-signing-" + "y" * 32,
            AUTH_COOKIE_SECURE="false",
            CELERY_TASK_ALWAYS_EAGER="true",
            CELERY_BROKER_URL="memory://",
            REDIS_URL="",
            APP_ENV="test",
        )
        yield env
    finally:
        drop_database(env.admin_url, env.db_name, [env.app_role, env.migrator])


@pytest.fixture(scope="session")
async def app(pg: PgEnv) -> AsyncIterator[object]:
    from app.config import get_settings
    from app.main import create_app

    get_settings.cache_clear()
    application = create_app(get_settings())
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: object) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:  # type: ignore[arg-type]
        yield c


@dataclass
class Account:
    email: str
    password: str
    token: str
    tenant_id: uuid.UUID
    user_id: uuid.UUID

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


async def register(client: AsyncClient, business: str = "Acme Water") -> Account:
    email = f"owner-{secrets.token_hex(4)}@example.com"
    password = "correct horse battery staple"
    r = await client.post(
        "/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "display_name": "Owner",
            "business_name": business,
            "industry": "packaged_drinking_water",
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    return Account(
        email,
        password,
        body["access_token"],
        uuid.UUID(body["tenant_id"]),
        uuid.UUID(body["user_id"]),
    )


@pytest.fixture
async def tenant_a(client: AsyncClient) -> Account:
    return await register(client, "Tenant A Water")


@pytest.fixture
async def tenant_b(client: AsyncClient) -> Account:
    return await register(client, "Tenant B Water")


@pytest.fixture
def admin_conn(pg: PgEnv) -> Iterator[psycopg.Connection]:
    with psycopg.connect(pg.url("admin"), autocommit=True) as conn:
        yield conn


@pytest.fixture
def app_conn(pg: PgEnv) -> Iterator[psycopg.Connection]:
    """Direct connection as the runtime app role (RLS applies)."""
    with psycopg.connect(pg.url("app")) as conn:
        yield conn
