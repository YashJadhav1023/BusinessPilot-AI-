"""Registration, login, token refresh rotation, logout and workspace switching."""

import uuid

import jwt
from httpx import AsyncClient

from tests.conftest import Account, register

CSRF = {"X-BP-CSRF": "1"}


async def test_register_creates_owner_workspace(client: AsyncClient, tenant_a: Account) -> None:
    r = await client.get("/v1/me", headers=tenant_a.headers)
    assert r.status_code == 200
    me = r.json()
    assert me["role"] == "owner"
    assert me["active_tenant_id"] == str(tenant_a.tenant_id)
    assert [m["tenant_name"] for m in me["memberships"]] == ["Tenant A Water"]
    profile = (await client.get("/v1/business/profile", headers=tenant_a.headers)).json()
    assert profile["display_name"] == "Tenant A Water"


async def test_register_rejects_duplicate_email_and_short_password(
    client: AsyncClient, tenant_a: Account
) -> None:
    body = {
        "email": tenant_a.email,
        "password": "another long password",
        "display_name": "X",
        "business_name": "Dup Co",
    }
    assert (await client.post("/v1/auth/register", json=body)).status_code == 409
    body |= {"email": "short@example.com", "password": "short"}
    assert (await client.post("/v1/auth/register", json=body)).status_code == 422


async def test_password_is_stored_as_argon2id(admin_conn, tenant_a: Account) -> None:  # type: ignore[no-untyped-def]
    row = admin_conn.execute(
        "SELECT password_hash FROM users WHERE id = %s", (tenant_a.user_id,)
    ).fetchone()
    assert row[0].startswith("$argon2id$")
    assert tenant_a.password not in row[0]


async def test_login_success_and_failures(client: AsyncClient, tenant_a: Account) -> None:
    ok = await client.post(
        "/v1/auth/login", json={"email": tenant_a.email, "password": tenant_a.password}
    )
    assert ok.status_code == 200
    assert "bp_refresh" in ok.cookies
    set_cookie = ok.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=strict" in set_cookie

    bad = await client.post(
        "/v1/auth/login", json={"email": tenant_a.email, "password": "wrong password!!"}
    )
    unknown = await client.post(
        "/v1/auth/login", json={"email": "nobody@example.com", "password": "whatever123"}
    )
    assert bad.status_code == unknown.status_code == 401
    assert bad.json() == unknown.json()  # no account enumeration


async def test_refresh_rotates_and_detects_reuse(
    client: AsyncClient,
    tenant_a: Account,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    login = await client.post(
        "/v1/auth/login", json={"email": tenant_a.email, "password": tenant_a.password}
    )
    first_refresh = login.cookies["bp_refresh"]

    no_csrf = await client.post("/v1/auth/refresh")
    assert no_csrf.status_code == 403

    rotated = await client.post("/v1/auth/refresh", headers=CSRF)
    assert rotated.status_code == 200
    second_refresh = rotated.cookies["bp_refresh"]
    assert second_refresh != first_refresh
    new_token = rotated.json()["access_token"]
    assert (
        await client.get("/v1/me", headers={"Authorization": f"Bearer {new_token}"})
    ).status_code == 200

    # Replaying the first token after the grace window is treated as theft: the family dies.
    admin_conn.execute(
        "UPDATE user_sessions SET rotated_at = now() - interval '5 minutes' "
        "WHERE user_id = %s AND rotated_at IS NOT NULL",
        (tenant_a.user_id,),
    )
    client.cookies.clear()
    client.cookies.set("bp_refresh", first_refresh, path="/v1/auth")
    replay = await client.post("/v1/auth/refresh", headers=CSRF)
    assert replay.status_code == 401
    client.cookies.clear()
    client.cookies.set("bp_refresh", second_refresh, path="/v1/auth")
    assert (await client.post("/v1/auth/refresh", headers=CSRF)).status_code == 401
    assert (
        await client.get("/v1/me", headers={"Authorization": f"Bearer {new_token}"})
    ).status_code == 401
    client.cookies.clear()


async def test_parallel_refresh_within_grace_window_is_not_theft(
    client: AsyncClient, tenant_a: Account
) -> None:
    """Two tabs refreshing with the same cookie at once must both succeed (review finding 2)."""
    login = await client.post(
        "/v1/auth/login", json={"email": tenant_a.email, "password": tenant_a.password}
    )
    token = login.cookies["bp_refresh"]
    results = []
    for _ in range(2):
        client.cookies.clear()
        client.cookies.set("bp_refresh", token, path="/v1/auth")
        results.append(await client.post("/v1/auth/refresh", headers=CSRF))
    assert [r.status_code for r in results] == [200, 200]
    for r in results:
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert (await client.get("/v1/me", headers=h)).status_code == 200
    client.cookies.clear()


async def test_password_whitespace_is_kept(client: AsyncClient) -> None:
    """Passwords are used exactly as typed; only other text fields are trimmed."""
    email = "spaces@example.com"
    r = await client.post(
        "/v1/auth/register",
        json={
            "email": email,
            "password": "  padded password  ",
            "display_name": "  Spaces  ",
            "business_name": "Space Co",
        },
    )
    assert r.status_code == 201
    exact = await client.post(
        "/v1/auth/login", json={"email": email, "password": "  padded password  "}
    )
    trimmed = await client.post(
        "/v1/auth/login", json={"email": email, "password": "padded password"}
    )
    assert (exact.status_code, trimmed.status_code) == (200, 401)
    me = await client.get(
        "/v1/me", headers={"Authorization": f"Bearer {exact.json()['access_token']}"}
    )
    assert me.json()["display_name"] == "Spaces"
    client.cookies.clear()


async def test_logout_revokes_session(client: AsyncClient) -> None:
    account = await register(client, "Logout Co")
    assert (await client.post("/v1/auth/logout", headers=account.headers)).status_code == 204
    assert (await client.get("/v1/me", headers=account.headers)).status_code == 401
    client.cookies.clear()


async def test_rejects_missing_tampered_and_foreign_tokens(
    client: AsyncClient, tenant_a: Account, tenant_b: Account
) -> None:
    assert (await client.get("/v1/me")).status_code == 401
    assert (
        await client.get("/v1/me", headers={"Authorization": "Bearer nonsense"})
    ).status_code == 401

    # Re-sign user A's claims for tenant B with a guessed key: bad signature.
    claims = jwt.decode(tenant_a.token, options={"verify_signature": False})
    claims["tid"] = str(tenant_b.tenant_id)
    forged = jwt.encode(claims, "guessed-key-" + "z" * 32, algorithm="HS256")
    assert (
        await client.get("/v1/me", headers={"Authorization": f"Bearer {forged}"})
    ).status_code == 401

    # Even a validly signed token for a tenant the user is not a member of is refused.
    from app.auth.tokens import create_access_token
    from app.config import get_settings

    signed = create_access_token(
        get_settings(),
        user_id=tenant_a.user_id,
        tenant_id=tenant_b.tenant_id,
        session_id=uuid.UUID(claims["sid"]),
    )
    r = await client.get("/v1/leads", headers={"Authorization": f"Bearer {signed}"})
    assert r.status_code in (401, 403)

    none_alg = jwt.encode(claims, key="", algorithm="none")
    assert (
        await client.get("/v1/me", headers={"Authorization": f"Bearer {none_alg}"})
    ).status_code == 401


async def test_switch_tenant_requires_membership(
    client: AsyncClient, tenant_a: Account, tenant_b: Account
) -> None:
    created = await client.post(
        "/v1/tenants", json={"name": "A Second Shop"}, headers=tenant_a.headers
    )
    assert created.status_code == 201
    second = created.json()["id"]
    tenants = (await client.get("/v1/tenants", headers=tenant_a.headers)).json()
    assert {t["id"] for t in tenants} == {str(tenant_a.tenant_id), second}

    switched = await client.post(
        "/v1/auth/switch-tenant", json={"tenant_id": second}, headers=tenant_a.headers
    )
    assert switched.status_code == 200
    assert switched.json()["tenant_id"] == second
    # Switching ends the old session, so the old token no longer works.
    assert (await client.get("/v1/me", headers=tenant_a.headers)).status_code == 401
    new_headers = {"Authorization": f"Bearer {switched.json()['access_token']}"}
    me = (await client.get("/v1/me", headers=new_headers)).json()
    assert me["active_tenant_id"] == second and me["role"] == "owner"

    denied = await client.post(
        "/v1/auth/switch-tenant", json={"tenant_id": str(tenant_b.tenant_id)}, headers=new_headers
    )
    assert denied.status_code == 403
    client.cookies.clear()


async def test_tenant_read_and_update_are_membership_checked(
    client: AsyncClient, tenant_a: Account, tenant_b: Account
) -> None:
    assert (
        await client.get(f"/v1/tenants/{tenant_b.tenant_id}", headers=tenant_a.headers)
    ).status_code == 404
    assert (
        await client.patch(
            f"/v1/tenants/{tenant_b.tenant_id}", json={"name": "Hacked"}, headers=tenant_a.headers
        )
    ).status_code == 404
    ok = await client.patch(
        f"/v1/tenants/{tenant_a.tenant_id}", json={"name": "Renamed A"}, headers=tenant_a.headers
    )
    assert ok.status_code == 200 and ok.json()["name"] == "Renamed A"
    b = await client.get(f"/v1/tenants/{tenant_b.tenant_id}", headers=tenant_b.headers)
    assert b.json()["name"] == "Tenant B Water"
