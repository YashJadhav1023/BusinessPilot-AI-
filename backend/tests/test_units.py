"""Pure unit tests (no database needed beyond the session fixture setup)."""

import uuid
from datetime import UTC, datetime

import pytest

from app.common.csv_safe import safe_cell, to_csv
from app.common.pagination import decode_cursor, encode_cursor
from app.common.search import contains_pattern
from app.crm.normalize import company_key, normalize_email, normalize_phone


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("+91 98765-43210", "9876543210"),
        ("098765 43210", "9876543210"),
        ("9876543210", "9876543210"),
        ("", None),
        (None, None),
        ("020-2612 3456", "2026123456"),
    ],
)
def test_normalize_phone(raw: str | None, expected: str | None) -> None:
    assert normalize_phone(raw) == expected


def test_normalize_email_and_company_key() -> None:
    assert normalize_email("  Buy@Ganesh.COM ") == "buy@ganesh.com"
    assert company_key("Shree Ganesh Traders Pvt. Ltd.", "Pune") == "shree ganesh|pune"
    assert company_key("The Water Co", None) == "water|"


def test_csv_cells_are_neutralised() -> None:
    for bad in ("=1+1", "+1", "-1", "@SUM(A1)", "\tx"):
        assert safe_cell(bad).startswith("'")
    assert safe_cell("Hotel") == "Hotel" and safe_cell(None) == ""
    assert to_csv(["a"], [["=x"]]) == "a\n'=x\n"


def test_cursor_round_trip() -> None:
    ts, rid = datetime(2026, 12, 1, tzinfo=UTC), uuid.uuid4()
    assert decode_cursor(encode_cursor(ts, rid)) == (ts, rid)


def test_contains_pattern_escapes_wildcards() -> None:
    assert contains_pattern("100%_a\\") == "%100\\%\\_a\\\\%"


def test_production_settings_refuse_placeholders() -> None:
    from app.config import Settings

    base = {
        "DATABASE_URL": "postgresql+asyncpg://u:p@h/d",
        "APP_SECRET_KEY": "s" * 40,
        "JWT_SIGNING_KEY": "j" * 40,
        "REDIS_URL": "redis://h",
        "AUTH_COOKIE_SECURE": True,
        "CORS_ALLOWED_ORIGINS": "https://app.example.in",
    }
    Settings(APP_ENV="production", **base)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="placeholder"):
        Settings(
            APP_ENV="production",  # type: ignore[arg-type]
            **base | {"JWT_SIGNING_KEY": "REPLACE_WITH_PRIVATE_SIGNING_KEY_OR_SECRET"},
        )
    with pytest.raises(ValueError, match="AUTH_COOKIE_SECURE"):
        Settings(APP_ENV="production", **base | {"AUTH_COOKIE_SECURE": False})  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="wildcard"):
        Settings(APP_ENV="production", **base | {"CORS_ALLOWED_ORIGINS": "*"})  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Settings(APP_ENV="development", **base | {"APP_SECRET_KEY": "short"})  # type: ignore[arg-type]


async def test_sample_seed_creates_usable_tenant(client, pg) -> None:  # type: ignore[no-untyped-def]
    from scripts.seed_sample import seed

    email = f"demo-{uuid.uuid4().hex[:8]}@example.com"
    await seed(email, "sample password 123")
    login = await client.post(
        "/v1/auth/login", json={"email": email, "password": "sample password 123"}
    )
    assert login.status_code == 200
    h = {"Authorization": f"Bearer {login.json()['access_token']}"}
    products = (await client.get("/v1/products", headers=h)).json()["items"]
    assert len(products) == 3
    assert (await client.get("/v1/leads/pipeline", headers=h)).json()["counts"]["new"] == 3
    client.cookies.clear()
