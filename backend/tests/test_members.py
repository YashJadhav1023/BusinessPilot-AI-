"""Staff invitations, member roles and login throttling."""

from urllib.parse import parse_qs, urlsplit

from httpx import AsyncClient

from tests.conftest import Account

PW = "staff member password 1"


def _token(invite_url: str) -> str:
    return parse_qs(urlsplit(invite_url).query)["token"][0]


async def _invite(client: AsyncClient, owner: Account, email: str, role: str = "sales") -> dict:  # type: ignore[type-arg]
    r = await client.post(
        "/v1/members/invitations", json={"email": email, "role": role}, headers=owner.headers
    )
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


async def test_invite_new_user_accept_and_role_applies(
    client: AsyncClient,
    tenant_a: Account,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    inv = await _invite(client, tenant_a, "ravi.sales@example.com")
    token = _token(inv["invite_url"])
    stored = admin_conn.execute(
        "SELECT token_hash FROM invitations WHERE id=%s", (inv["id"],)
    ).fetchone()[0]
    assert token not in stored  # only a hash is stored

    accepted = await client.post(
        "/v1/auth/accept-invite", json={"token": token, "display_name": "Ravi", "password": PW}
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["tenant_id"] == str(tenant_a.tenant_id)
    h = {"Authorization": f"Bearer {accepted.json()['access_token']}"}
    me = (await client.get("/v1/me", headers=h)).json()
    assert me["role"] == "sales"
    # sales can create leads but not change workspace settings
    assert (
        await client.post("/v1/leads", json={"company_name": "By Ravi", "source": "m"}, headers=h)
    ).status_code == 201
    assert (
        await client.post(
            "/v1/members/invitations", json={"email": "x@example.com", "role": "viewer"}, headers=h
        )
    ).status_code == 403

    # The token works once.
    again = await client.post(
        "/v1/auth/accept-invite", json={"token": token, "display_name": "Ravi", "password": PW}
    )
    assert again.status_code == 400

    members = (await client.get("/v1/members", headers=tenant_a.headers)).json()["items"]
    assert {m["role"] for m in members} == {"owner", "sales"}
    client.cookies.clear()


async def test_existing_user_joins_while_signed_in(
    client: AsyncClient, tenant_a: Account, tenant_b: Account
) -> None:
    inv = await _invite(client, tenant_a, tenant_b.email, "manager")
    token = _token(inv["invite_url"])
    ok = await client.post(
        "/v1/members/invitations/accept", json={"token": token}, headers=tenant_b.headers
    )
    assert ok.status_code == 200
    tenants = (
        await client.get(
            "/v1/tenants", headers={"Authorization": f"Bearer {ok.json()['access_token']}"}
        )
    ).json()
    assert {t["id"] for t in tenants} == {str(tenant_a.tenant_id), str(tenant_b.tenant_id)}
    client.cookies.clear()


async def test_bad_expired_and_revoked_invites(
    client: AsyncClient,
    tenant_a: Account,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    body = {"token": "bpi_not-a-real-token", "display_name": "X", "password": PW}
    assert (await client.post("/v1/auth/accept-invite", json=body)).status_code == 400

    inv = await _invite(client, tenant_a, "late@example.com")
    admin_conn.execute(
        "UPDATE invitations SET expires_at = now() - interval '1 minute' WHERE id=%s", (inv["id"],)
    )
    body["token"] = _token(inv["invite_url"])
    assert (await client.post("/v1/auth/accept-invite", json=body)).status_code == 400

    inv2 = await _invite(client, tenant_a, "revoked@example.com")
    assert (
        await client.delete(f"/v1/members/invitations/{inv2['id']}", headers=tenant_a.headers)
    ).status_code == 204
    body["token"] = _token(inv2["invite_url"])
    assert (await client.post("/v1/auth/accept-invite", json=body)).status_code == 400

    # Owner role cannot be handed out by invitation.
    r = await client.post(
        "/v1/members/invitations",
        json={"email": "o@example.com", "role": "owner"},
        headers=tenant_a.headers,
    )
    assert r.status_code == 422


async def test_role_change_and_removal_take_effect_immediately(
    client: AsyncClient, tenant_a: Account
) -> None:
    inv = await _invite(client, tenant_a, "temp@example.com", "manager")
    acc = (
        await client.post(
            "/v1/auth/accept-invite",
            json={"token": _token(inv["invite_url"]), "display_name": "Temp", "password": PW},
        )
    ).json()
    h = {"Authorization": f"Bearer {acc['access_token']}"}
    uid = acc["user_id"]

    r = await client.patch(f"/v1/members/{uid}", json={"role": "viewer"}, headers=tenant_a.headers)
    assert r.status_code == 200
    assert (
        await client.post("/v1/leads", json={"company_name": "No", "source": "m"}, headers=h)
    ).status_code == 403

    # Nobody can demote or remove the owner.
    assert (
        await client.patch(
            f"/v1/members/{tenant_a.user_id}", json={"role": "viewer"}, headers=tenant_a.headers
        )
    ).status_code == 400
    assert (
        await client.delete(f"/v1/members/{tenant_a.user_id}", headers=tenant_a.headers)
    ).status_code == 400

    assert (await client.delete(f"/v1/members/{uid}", headers=tenant_a.headers)).status_code == 204
    assert (await client.get("/v1/leads", headers=h)).status_code == 403
    client.cookies.clear()


async def test_members_are_tenant_isolated(
    client: AsyncClient, tenant_a: Account, tenant_b: Account
) -> None:
    inv = await _invite(client, tenant_b, "b.staff@example.com")
    members = (await client.get("/v1/members", headers=tenant_a.headers)).json()["items"]
    assert [m["user_id"] for m in members] == [str(tenant_a.user_id)]
    invites = (await client.get("/v1/members/invitations", headers=tenant_a.headers)).json()
    assert invites["items"] == []
    assert (
        await client.delete(f"/v1/members/invitations/{inv['id']}", headers=tenant_a.headers)
    ).status_code == 404
    assert (
        await client.patch(
            f"/v1/members/{tenant_b.user_id}", json={"role": "viewer"}, headers=tenant_a.headers
        )
    ).status_code == 404


async def test_login_is_locked_after_repeated_failures(
    client: AsyncClient,
    tenant_a: Account,
    admin_conn,  # type: ignore[no-untyped-def]
) -> None:
    bad = {"email": tenant_a.email, "password": "wrong password guess"}
    codes = [(await client.post("/v1/auth/login", json=bad)).status_code for _ in range(5)]
    assert codes == [401] * 5
    locked = await client.post("/v1/auth/login", json=bad)
    assert locked.status_code == 429 and int(locked.headers["Retry-After"]) > 0
    # Even the right password waits until the lock ends.
    good = {"email": tenant_a.email, "password": tenant_a.password}
    assert (await client.post("/v1/auth/login", json=good)).status_code == 429

    admin_conn.execute("UPDATE login_throttle SET locked_until = now() - interval '1 second'")
    assert (await client.post("/v1/auth/login", json=good)).status_code == 200
    # A success resets the counter.
    assert (await client.post("/v1/auth/login", json=bad)).status_code == 401
    client.cookies.clear()


async def test_throttle_rows_hide_the_email(
    admin_conn,
    tenant_a: Account,  # type: ignore[no-untyped-def]
    client: AsyncClient,
) -> None:
    await client.post("/v1/auth/login", json={"email": tenant_a.email, "password": "nope nope"})
    keys = [r[0] for r in admin_conn.execute("SELECT key_hash FROM login_throttle").fetchall()]
    assert keys and all(tenant_a.email not in k for k in keys)


async def test_invite_link_is_not_a_password_oracle_for_existing_accounts(
    client: AsyncClient, tenant_a: Account, tenant_b: Account
) -> None:
    """Review finding 1: the public accept endpoint must never check an existing account's
    password. An existing user joins only while logged in as that same email."""
    inv = await _invite(client, tenant_a, tenant_b.email, "manager")
    token = _token(inv["invite_url"])
    public = await client.post(
        "/v1/auth/accept-invite",
        json={"token": token, "display_name": "B", "password": tenant_b.password},
    )
    assert public.status_code == 400 and "sign in" in public.json()["detail"].lower()

    # Someone else, logged in, cannot use the link.
    r = await client.post(
        "/v1/members/invitations/accept", json={"token": token}, headers=tenant_a.headers
    )
    assert r.status_code == 403
    # The invited person, logged in, can.
    ok = await client.post(
        "/v1/members/invitations/accept", json={"token": token}, headers=tenant_b.headers
    )
    assert ok.status_code == 200 and ok.json()["tenant_id"] == str(tenant_a.tenant_id)
    client.cookies.clear()


async def test_parallel_login_guesses_cannot_pass_the_limit(
    client: AsyncClient, tenant_a: Account
) -> None:
    """Review finding 2: the attempt is counted before the password is checked, in one
    atomic statement, so a burst of parallel requests cannot all slip through."""
    import asyncio

    bad = {"email": tenant_a.email, "password": "parallel wrong guess"}
    results = await asyncio.gather(*[client.post("/v1/auth/login", json=bad) for _ in range(12)])
    codes = sorted(r.status_code for r in results)
    assert 500 not in codes
    assert codes.count(401) <= 5 and codes.count(429) >= 7
