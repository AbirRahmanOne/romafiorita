from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from httpx import AsyncClient

CHECKOUT = "/v1/checkout"
ORDERS = "/v1/admin/orders"


def _rome(iso: str) -> str:
    """Wall-clock in Rome (Postgres answers in UTC, SQLite in local)."""
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("Europe/Rome"))
    return dt.astimezone(ZoneInfo("Europe/Rome")).strftime("%Y-%m-%d %H:%M")


def _rome_today() -> str:
    return datetime.now(ZoneInfo("Europe/Rome")).date().isoformat()


async def _error(client: AsyncClient, body: dict) -> tuple[int, str]:
    resp = await client.post(CHECKOUT, json=body)
    return resp.status_code, resp.json()["error"]["code"]


async def test_standard_checkout(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    resp = await client.post(CHECKOUT, json=checkout_body())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["order_number"].startswith("RF-")
    assert body["client_secret"].startswith("pi_mock_")
    assert body["total_cents"] == 4900  # morning price 0 (placeholder)
    assert body["token"]


async def test_midnight_checkout_has_time_fee(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    resp = await client.post(CHECKOUT, json=checkout_body(delivery_type="midnight"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["time_fee_cents"] == 900
    assert body["total_cents"] == 5800


async def test_order_records_area_type_and_shift(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, _ = owner
    await client.post(CHECKOUT, json=checkout_body(shift="EVENING"))
    await client.post(CHECKOUT, json=checkout_body(delivery_type="midnight"))
    items = (await client.get(ORDERS)).json()["items"]
    by_shift = {o["delivery_shift"]: o for o in items}
    evening, midnight = by_shift["EVENING"], by_shift["MIDNIGHT"]
    assert (evening["delivery_type"], evening["delivery_area"]) == ("STANDARD", "EUR")
    assert _rome(evening["slot_start"]) == "2027-06-15 16:00"
    assert _rome(evening["slot_end"]) == "2027-06-15 20:00"
    assert midnight["delivery_type"] == "EXACT_MIDNIGHT"
    assert _rome(midnight["slot_start"]) == "2027-06-15 00:00"  # start of the date


async def test_standard_requires_shift(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    assert await _error(client, checkout_body(shift=None)) == (422, "shift_required")


async def test_unknown_or_inactive_area_rejected(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    assert await _error(client, checkout_body(area="nowhere")) == (
        422,
        "area_unavailable",
    )
    assert await _error(client, checkout_body(area="chiuso")) == (
        422,
        "area_unavailable",
    )


async def test_postcode_must_match_the_area(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    # parioli has a CAP list → only 00197; eur has none → any Rome CAP.
    assert await _error(client, checkout_body(area="parioli")) == (
        422,
        "postcode_not_in_area",
    )
    ok = await client.post(CHECKOUT, json=checkout_body(area="parioli", cap="00197"))
    assert ok.status_code == 200
    assert await _error(client, checkout_body(cap="20121")) == (
        422,
        "postcode_not_in_area",
    )


async def test_past_date_rejected_by_cutoff(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    yesterday = (datetime.fromisoformat(_rome_today()) - timedelta(days=1)).date()
    body = checkout_body(day=yesterday.isoformat())
    assert await _error(client, body) == (409, "cutoff_passed")


async def test_midnight_tonight_is_too_late(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    # Midnight "today" was 00:00 this morning — always past its cut-off.
    body = checkout_body(delivery_type="midnight", day=_rome_today())
    assert await _error(client, body) == (409, "cutoff_passed")


async def test_blocked_date_rejected(
    owner: tuple[AsyncClient, dict[str, str]], checkout_body: Callable[..., dict]
) -> None:
    client, h = owner
    await client.patch(
        "/v1/admin/settings", headers=h, json={"blocked_dates": ["2027-06-15"]}
    )
    assert await _error(client, checkout_body()) == (409, "date_unavailable")
    body = checkout_body(delivery_type="midnight")
    assert await _error(client, body) == (409, "date_unavailable")


async def test_removed_types_rejected(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    for old in ("window", "exact", "courier"):
        resp = await client.post(CHECKOUT, json=checkout_body(delivery_type=old))
        assert resp.status_code == 422, old
