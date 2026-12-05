"""Stripe webhook: verify signature → idempotent ledger → apply event."""

import logging

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_session
from app.models import StripeEvent
from app.services.payment_events import handle_stripe_event

log = logging.getLogger("romafiorita.stripe")
router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/stripe", operation_id="stripeWebhook", include_in_schema=False)
async def stripe_webhook(
    request: Request, session: AsyncSession = Depends(get_session)
) -> dict[str, bool]:
    if not settings.stripe_webhook_secret:
        raise HTTPException(503, "Stripe webhook not configured.")
    try:
        event = stripe.Webhook.construct_event(
            await request.body(),
            request.headers.get("stripe-signature", ""),
            settings.stripe_webhook_secret,
        )
    except (ValueError, stripe.SignatureVerificationError) as exc:
        raise HTTPException(400, "Invalid signature.") from exc

    # Idempotency: first writer wins; a replay is acked and skipped.
    ledger = StripeEvent(id=event["id"], type=event["type"])
    session.add(ledger)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        return {"received": True}
    try:
        await handle_stripe_event(session, event.to_dict())
        ledger.processed = True
        await session.commit()
    except Exception:
        await session.rollback()
        log.exception("stripe event %s failed", event["id"])
        raise HTTPException(500, "Event processing failed.") from None  # Stripe retries
    return {"received": True}
