from collections.abc import Callable

from httpx import AsyncClient

REG = {
    "name": "Ann",
    "email": "Ann@Example.com",
    "password": "longenough1",
    "locale": "en",
}


async def test_register_login_logout(client: AsyncClient) -> None:
    r = await client.post("/v1/account/register", json=REG)
    assert r.status_code == 201
    assert r.json()["email"] == "ann@example.com"
    assert (await client.get("/v1/account/me")).status_code == 200
    await client.post("/v1/account/logout")
    assert (await client.get("/v1/account/me")).status_code == 401
    bad = await client.post(
        "/v1/account/login", json={"email": "ann@example.com", "password": "nope"}
    )
    assert bad.status_code == 401
    ok = await client.post(
        "/v1/account/login",
        json={"email": "ann@example.com", "password": REG["password"]},
    )
    assert ok.status_code == 200


async def test_duplicate_email_rejected(client: AsyncClient) -> None:
    await client.post("/v1/account/register", json=REG)
    again = await client.post("/v1/account/register", json=REG)
    assert again.status_code == 409


async def test_signed_in_checkout_shows_in_my_orders(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    await client.post("/v1/account/register", json=REG)
    order = (await client.post("/v1/checkout", json=checkout_body())).json()
    mine = (await client.get("/v1/account/orders")).json()["items"]
    assert [o["number"] for o in mine] == [order["order_number"]]
    detail = await client.get(f"/v1/account/orders/{order['order_number']}")
    assert detail.status_code == 200
    assert detail.json()["timeline"]


async def test_guest_order_not_in_other_account(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    await client.post("/v1/checkout", json=checkout_body())  # guest
    await client.post("/v1/account/register", json=REG)
    assert (await client.get("/v1/account/orders")).json()["items"] == []


async def test_admin_customer_list(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, _ = owner
    await client.post("/v1/checkout", json=checkout_body())
    body = (await client.get("/v1/admin/customers")).json()
    assert body["total"] == 1
    assert body["items"][0]["orders"] == 1
    assert body["items"][0]["spent_cents"] == 4900
    assert body["accounts"] == 0


# --- forgot / reset password ---------------------------------------------

import re  # noqa: E402
from typing import Any  # noqa: E402

from app.core import security  # noqa: E402


def _token(emails: Any) -> str:
    match = re.search(r"token=([\w.\-]+)", emails.sent[-1].body)
    assert match, emails.sent[-1].body
    return match.group(1)


async def test_forgot_then_reset_changes_password_once(
    client: AsyncClient, emails: Any
) -> None:
    await client.post("/v1/account/register", json=REG)
    emails.sent.clear()
    r = await client.post("/v1/account/forgot", json={"email": "ANN@example.com"})
    assert (r.status_code, r.json()) == (202, {"ok": True})
    assert emails.sent[-1].template == "password_reset.v1"
    token = _token(emails)

    new = "a-brand-new-password"
    done = await client.post(
        "/v1/account/reset", json={"token": token, "password": new}
    )
    assert done.status_code == 204
    login = "/v1/account/login"
    old = await client.post(
        login, json={"email": "ann@example.com", "password": REG["password"]}
    )
    assert old.status_code == 401
    ok = await client.post(login, json={"email": "ann@example.com", "password": new})
    assert ok.status_code == 200

    # the same link can't be replayed
    again = await client.post(
        "/v1/account/reset", json={"token": token, "password": "another-pass-1"}
    )
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_token"


async def test_forgot_does_not_reveal_unknown_emails(
    client: AsyncClient, emails: Any
) -> None:
    emails.sent.clear()
    r = await client.post("/v1/account/forgot", json={"email": "nobody@example.com"})
    assert (r.status_code, r.json()) == (202, {"ok": True})  # same as a real account
    assert emails.sent == []


async def test_reset_rejects_bad_tokens(client: AsyncClient) -> None:
    reg = (await client.post("/v1/account/register", json=REG)).json()
    for bad in (
        "garbage",
        security.create_customer_token(reg["id"]),  # wrong token type
    ):
        r = await client.post(
            "/v1/account/reset", json={"token": bad, "password": "longenough1"}
        )
        assert r.status_code == 400, bad
    short = security.create_reset_token(reg["id"], "x")
    r = await client.post(
        "/v1/account/reset", json={"token": short, "password": "short"}
    )
    assert r.status_code == 422


async def test_italian_reset_email_links_to_italian_page(
    client: AsyncClient, emails: Any
) -> None:
    await client.post("/v1/account/register", json=REG | {"locale": "it"})
    emails.sent.clear()
    await client.post("/v1/account/forgot", json={"email": "ann@example.com"})
    assert "/it/account/reimposta?token=" in emails.sent[-1].body
    assert "Reimposta" in emails.sent[-1].subject
