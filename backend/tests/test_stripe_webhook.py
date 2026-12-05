import hashlib
import hmac
import json
import time
from collections.abc import Callable

import pytest
from httpx import AsyncClient

from app.config import settings
from app.main import app
from app.payments import MockPaymentProvider, PaymentIntent, get_payment_provider

SECRET = "whsec_test"
URL = "/webhooks/stripe"


class _PendingProvider(MockPaymentProvider):
    """Behaves like Stripe: the intent exists but nothing is authorised yet."""

    async def create_intent(self, **kw) -> PaymentIntent:  # type: ignore[no-untyped-def]
        i = await super().create_intent(**kw)
        return PaymentIntent(i.id, i.client_secret, "pending")


def _signed(event: dict) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(event).encode()
    t = str(int(time.time()))
    sig = hmac.new(SECRET.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return body, {"stripe-signature": f"t={t},v1={sig}"}


@pytest.fixture(autouse=True)
def _secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "stripe_webhook_secret", SECRET)


async def test_rejects_bad_signature(client: AsyncClient) -> None:
    r = await client.post(URL, content=b"{}", headers={"stripe-signature": "t=1,v1=x"})
    assert r.status_code == 400


async def test_authorised_event_moves_order_to_new_once(
    client: AsyncClient, checkout_body: Callable[..., dict]
) -> None:
    app.dependency_overrides[get_payment_provider] = lambda: _PendingProvider()
    co = (await client.post("/v1/checkout", json=checkout_body())).json()
    track = f"/v1/orders/track/{co['token']}"
    assert (await client.get(track)).json()["status"] == "PENDING_PAYMENT"

    pi = co["client_secret"].removesuffix("_secret")
    event = {
        "id": "evt_1",
        "type": "payment_intent.amount_capturable_updated",
        "data": {"object": {"id": pi}},
    }
    body, headers = _signed(event)
    assert (await client.post(URL, content=body, headers=headers)).status_code == 200
    assert (await client.get(track)).json()["status"] == "NEW"

    # Replay of the same event id is acked and ignored.
    assert (await client.post(URL, content=body, headers=headers)).status_code == 200
