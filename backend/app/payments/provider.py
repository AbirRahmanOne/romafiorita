"""Payment provider seam (ADR 0002).

Everything money-related goes through ``PaymentProvider``. The default is
``MockPaymentProvider`` so checkout/orders work end to end with no Stripe account:
website orders use manual capture (authorise at checkout, capture on accept).

``StripeProvider`` is bound instead when ``STRIPE_SECRET_KEY`` is set. With Stripe the
intent starts ``pending``; the webhook (``api/v1/webhooks.py``) is the source of
truth for authorised / captured / failed / refunded.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Any, Protocol

import stripe

from app.config import settings


@dataclass(frozen=True)
class PaymentIntent:
    id: str
    client_secret: str
    status: str  # pending | authorized | captured | cancelled | refunded | failed


class PaymentProvider(Protocol):
    async def create_intent(
        self,
        *,
        amount_cents: int,
        currency: str,
        manual_capture: bool,
        metadata: dict[str, str],
        idempotency_key: str | None = None,
    ) -> PaymentIntent: ...

    async def capture(self, intent_id: str) -> PaymentIntent: ...

    async def retrieve(self, intent_id: str) -> PaymentIntent: ...

    async def cancel(self, intent_id: str) -> PaymentIntent: ...

    async def refund(
        self, intent_id: str, *, amount_cents: int | None = None
    ) -> PaymentIntent: ...


class MockPaymentProvider:
    """In-process fake. Manual-capture intents are immediately ``authorized``
    (a real Stripe hold would flip to authorized via a webhook)."""

    async def create_intent(
        self,
        *,
        amount_cents: int,
        currency: str,
        manual_capture: bool,
        metadata: dict[str, str],
        idempotency_key: str | None = None,
    ) -> PaymentIntent:
        intent_id = f"pi_mock_{secrets.token_hex(12)}"
        status = "authorized" if manual_capture else "captured"
        return PaymentIntent(
            id=intent_id, client_secret=f"{intent_id}_secret", status=status
        )

    async def capture(self, intent_id: str) -> PaymentIntent:
        return PaymentIntent(intent_id, f"{intent_id}_secret", "captured")

    async def retrieve(self, intent_id: str) -> PaymentIntent:
        # Mock intents are settled at creation; anything still pending stays pending.
        return PaymentIntent(intent_id, f"{intent_id}_secret", "pending")

    async def cancel(self, intent_id: str) -> PaymentIntent:
        return PaymentIntent(intent_id, f"{intent_id}_secret", "cancelled")

    async def refund(
        self, intent_id: str, *, amount_cents: int | None = None
    ) -> PaymentIntent:
        return PaymentIntent(intent_id, f"{intent_id}_secret", "refunded")


_STRIPE_STATUS = {
    "requires_capture": "authorized",
    "succeeded": "captured",
    "canceled": "cancelled",
}


class StripeProvider:
    """Real Stripe. Amounts are integer cents, EUR only. Uses the SDK's async methods
    so the event loop is never blocked."""

    def __init__(self, secret_key: str, api_version: str | None = None) -> None:
        self._opts: dict[str, Any] = {"api_key": secret_key}
        if api_version:
            self._opts["stripe_version"] = api_version

    async def create_intent(
        self,
        *,
        amount_cents: int,
        currency: str,
        manual_capture: bool,
        metadata: dict[str, str],
        idempotency_key: str | None = None,
    ) -> PaymentIntent:
        opts: dict[str, Any] = dict(self._opts)
        if idempotency_key:
            opts["idempotency_key"] = idempotency_key
        pi = await stripe.PaymentIntent.create_async(
            amount=amount_cents,
            currency=currency.lower(),
            capture_method="manual" if manual_capture else "automatic",
            automatic_payment_methods={"enabled": True},
            metadata=metadata,
            **opts,
        )
        return PaymentIntent(pi.id, pi.client_secret or "", "pending")

    async def capture(self, intent_id: str) -> PaymentIntent:
        pi = await stripe.PaymentIntent.capture_async(intent_id, **self._opts)
        return PaymentIntent(pi.id, pi.client_secret or "", "captured")

    async def retrieve(self, intent_id: str) -> PaymentIntent:
        pi = await stripe.PaymentIntent.retrieve_async(intent_id, **self._opts)
        status = _STRIPE_STATUS.get(pi.status, "pending")
        return PaymentIntent(pi.id, pi.client_secret or "", status)

    async def cancel(self, intent_id: str) -> PaymentIntent:
        pi = await stripe.PaymentIntent.cancel_async(intent_id, **self._opts)
        return PaymentIntent(pi.id, pi.client_secret or "", "cancelled")

    async def refund(
        self, intent_id: str, *, amount_cents: int | None = None
    ) -> PaymentIntent:
        opts: dict[str, Any] = dict(self._opts)
        opts["idempotency_key"] = f"refund-{intent_id}-{amount_cents or 'full'}"
        params: dict[str, Any] = {"payment_intent": intent_id}
        if amount_cents:
            params["amount"] = amount_cents
        await stripe.Refund.create_async(**params, **opts)
        return PaymentIntent(intent_id, "", "refunded")


_provider: PaymentProvider | None = None


def get_payment_provider() -> PaymentProvider:
    """FastAPI dependency / seam: Stripe when a key is configured, else the mock."""
    global _provider
    if _provider is None:
        _provider = (
            StripeProvider(settings.stripe_secret_key, settings.stripe_api_version)
            if settings.stripe_secret_key
            else MockPaymentProvider()
        )
    return _provider
