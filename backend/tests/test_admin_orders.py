from collections.abc import Callable

from httpx import AsyncClient

ORDERS = "/v1/admin/orders"
CHECKOUT = "/v1/checkout"


async def _checkout_id(client: AsyncClient, body: dict) -> int:
    co = (await client.post(CHECKOUT, json=body)).json()
    listing = (await client.get(ORDERS)).json()
    return next(o["id"] for o in listing["items"] if o["number"] == co["order_number"])


async def test_list_and_detail(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, _ = owner
    oid = await _checkout_id(client, checkout_body())
    listing = (await client.get(ORDERS)).json()
    assert listing["counts"].get("NEW", 0) >= 1
    detail = (await client.get(f"{ORDERS}/{oid}")).json()
    assert detail["status"] == "NEW"
    assert detail["items"][0]["tier"] == "PREMIUM"
    assert any(e["to_status"] == "NEW" for e in detail["events"])


async def test_happy_path(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, h = owner
    oid = await _checkout_id(client, checkout_body())

    async def act(action: str, **kw: object) -> dict:
        resp = await client.post(f"{ORDERS}/{oid}/{action}", headers=h, **kw)  # type: ignore[arg-type]
        assert resp.status_code == 200, resp.text
        return resp.json()

    # New order -> Approved -> Out for delivery -> Delivered (no photo gate)
    assert (await act("accept"))["status"] == "APPROVED"
    photo = await act("photo", json={"url": "https://img/x.jpg"})
    assert photo["status"] == "APPROVED"  # optional photo never moves the status
    assert photo["bouquet_photo"] == "https://img/x.jpg"
    assert (await act("dispatch"))["status"] == "OUT_FOR_DELIVERY"
    assert (await act("deliver"))["status"] == "DELIVERED"


async def test_florist_cannot_accept(
    florist: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, h = florist
    oid = await _checkout_id(client, checkout_body())
    resp = await client.post(f"{ORDERS}/{oid}/accept", headers=h)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "forbidden"


async def test_accept_requires_csrf(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, _ = owner
    oid = await _checkout_id(client, checkout_body())
    resp = await client.post(f"{ORDERS}/{oid}/accept")  # no CSRF header
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "csrf_failed"


async def test_invalid_transition(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, h = owner
    oid = await _checkout_id(client, checkout_body())
    resp = await client.post(f"{ORDERS}/{oid}/deliver", headers=h)  # NEW -> deliver
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "invalid_state"


async def test_unknown_action(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, h = owner
    oid = await _checkout_id(client, checkout_body())
    resp = await client.post(f"{ORDERS}/{oid}/frobnicate", headers=h)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "unknown_action"


async def test_refund_after_accept(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, h = owner
    oid = await _checkout_id(client, checkout_body())
    await client.post(f"{ORDERS}/{oid}/accept", headers=h)
    resp = await client.post(f"{ORDERS}/{oid}/refund", headers=h, json={"reason": "x"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "REFUNDED"


async def test_decline_releases_slot(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, h = owner
    body = checkout_body(delivery_type="midnight")
    ids = [await _checkout_id(client, body) for _ in range(5)]  # fill capacity 5
    assert (await client.post(CHECKOUT, json=body)).status_code == 409  # full
    # Decline one -> its place is released.
    assert (
        await client.post(f"{ORDERS}/{ids[0]}/decline", headers=h)
    ).status_code == 200
    assert (await client.post(CHECKOUT, json=body)).status_code == 200


async def test_order_items_include_product_image(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, h = owner
    oid = await _checkout_id(client, checkout_body())
    item = (await client.get(f"{ORDERS}/{oid}")).json()["items"][0]
    assert item["slug"] == "rose-di-roma"
    assert {"name", "tier", "quantity", "unit_price_cents", "image"} <= set(item)


async def test_order_item_keeps_chosen_addons(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, _ = owner
    body = checkout_body()
    body["items"][0]["addons"] = ["vase", "card"]
    oid = await _checkout_id(client, body)
    item = (await client.get(f"{ORDERS}/{oid}")).json()["items"][0]
    assert {(a["code"], a["name"], a["price_cents"]) for a in item["addons"]} == {
        ("vase", "Vase", 1800),
        ("card", "Card", 0),
    }


async def test_order_without_addons_has_empty_list(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, _ = owner
    oid = await _checkout_id(client, checkout_body())
    assert (await client.get(f"{ORDERS}/{oid}")).json()["items"][0]["addons"] == []


async def test_admin_sees_full_recipient_details(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, _ = owner
    body = checkout_body()
    body["recipient"] |= {
        "phone": "+39 333 1234567",
        "notes": "Citofono Rossi, scala B, 3° piano",
        "address_type": "OFFICE",
    }
    oid = await _checkout_id(client, body)
    detail = (await client.get(f"{ORDERS}/{oid}")).json()
    assert detail["recipient_address"] == "Via Appia 1"
    assert detail["recipient_cap"] == "00144"
    assert detail["recipient_city"] == "Roma"
    assert detail["recipient_phone"] == "+39 333 1234567"
    assert detail["recipient_notes"] == "Citofono Rossi, scala B, 3° piano"
    assert detail["recipient_address_type"] == "OFFICE"


async def test_checkout_rejects_overlong_recipient_notes(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    body = checkout_body()
    body["recipient"]["notes"] = "x" * 501
    assert (await client.post(CHECKOUT, json=body)).status_code == 422


def test_item_image_prefers_ordered_tier_photo() -> None:
    from types import SimpleNamespace as NS

    from app.api.v1.admin.orders import _item_image

    product = NS(images=["product.jpg"])
    tier = NS(images=["tier.jpg"])
    assert _item_image(NS(variant=tier, product=product)) == "tier.jpg"  # type: ignore[arg-type]
    assert _item_image(NS(variant=NS(images=[]), product=product)) == "product.jpg"  # type: ignore[arg-type]
    assert _item_image(NS(variant=None, product=None)) is None  # type: ignore[arg-type]
