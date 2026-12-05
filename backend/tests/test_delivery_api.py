"""Public delivery API: areas, availability (shifts + midnight), shift capacity."""

from collections.abc import Callable

from httpx import AsyncClient

AREAS = "/v1/delivery/areas"
AVAIL = "/v1/delivery/availability"
ADMIN = "/v1/admin/settings"
CHECKOUT = "/v1/checkout"
FUTURE = "2027-06-15"


async def _set_delivery(
    owner: tuple[AsyncClient, dict[str, str]], **patch: object
) -> None:
    client, h = owner
    current = (await client.get(ADMIN)).json()["delivery"]
    resp = await client.patch(ADMIN, headers=h, json={"delivery": current | patch})
    assert resp.status_code == 200, resp.text


async def test_areas_are_active_and_ordered(client: AsyncClient) -> None:
    items = (await client.get(AREAS)).json()["items"]
    assert [a["slug"] for a in items] == ["eur", "parioli"]  # "chiuso" is inactive
    assert items[1]["postcodes"] == ["00197"]
    assert set(items[0]) == {"slug", "name_it", "name_en", "postcodes"}


async def test_availability_future_day(client: AsyncClient) -> None:
    body = (await client.get(AVAIL, params={"date": FUTURE})).json()
    assert body["blocked"] is False
    morning, evening = body["shifts"]
    assert (morning["code"], morning["start"], morning["end"]) == (
        "MORNING",
        "09:00",
        "13:00",
    )
    assert (evening["code"], evening["start"], evening["end"]) == (
        "EVENING",
        "16:00",
        "20:00",
    )
    assert morning["available"] and evening["available"]
    mid = body["midnight"]
    assert mid["available"] and mid["fee_cents"] == 900
    assert mid["at"].startswith("2027-06-15T00:00:00")
    assert mid["night_of"] == "2027-06-14"  # night between Mon 14 and Tue 15
    assert mid["order_by"].startswith("2027-06-14T14:00:00")


async def test_availability_past_day_is_closed(client: AsyncClient) -> None:
    body = (await client.get(AVAIL, params={"date": "2020-01-10"})).json()
    assert not any(s["available"] for s in body["shifts"])
    assert body["midnight"]["available"] is False
    assert body["midnight"]["full"] is False  # closed by cut-off, not capacity


async def test_blocked_date(owner: tuple[AsyncClient, dict[str, str]]) -> None:
    client, h = owner
    await client.patch(ADMIN, headers=h, json={"blocked_dates": [FUTURE]})
    body = (await client.get(AVAIL, params={"date": FUTURE})).json()
    assert body["blocked"] is True
    assert not any(s["available"] for s in body["shifts"])
    assert body["midnight"]["available"] is False


async def test_shift_capacity_is_enforced(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, _ = owner
    shifts = (await client.get(ADMIN)).json()["delivery"]["shifts"]
    shifts["MORNING"]["capacity"] = 1
    await _set_delivery(owner, shifts=shifts)

    assert (await client.post(CHECKOUT, json=checkout_body())).status_code == 200
    full = await client.post(CHECKOUT, json=checkout_body())
    assert full.status_code == 409
    assert full.json()["error"]["code"] == "shift_full"
    # The evening shift on the same day is a separate bucket.
    ok = await client.post(CHECKOUT, json=checkout_body(shift="EVENING"))
    assert ok.status_code == 200

    morning, evening = (await client.get(AVAIL, params={"date": FUTURE})).json()[
        "shifts"
    ]
    assert morning["full"] and not morning["available"]
    assert evening["available"]


async def test_midnight_capacity_per_night(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, _ = owner
    await _set_delivery(owner, midnight={"fee_cents": 1500, "capacity": 1})
    body = checkout_body(delivery_type="midnight")
    first = await client.post(CHECKOUT, json=body)
    assert first.status_code == 200
    assert first.json()["time_fee_cents"] == 1500
    again = await client.post(CHECKOUT, json=body)
    assert again.json()["error"]["code"] == "shift_full"
    # Another night is free.
    other = checkout_body(delivery_type="midnight", day="2027-06-16")
    assert (await client.post(CHECKOUT, json=other)).status_code == 200


async def test_raising_capacity_applies_at_once(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, _ = owner
    await _set_delivery(owner, midnight={"fee_cents": 900, "capacity": 1})
    body = checkout_body(delivery_type="midnight")
    assert (await client.post(CHECKOUT, json=body)).status_code == 200
    assert (await client.post(CHECKOUT, json=body)).status_code == 409
    await _set_delivery(owner, midnight={"fee_cents": 900, "capacity": 2})
    assert (await client.post(CHECKOUT, json=body)).status_code == 200
