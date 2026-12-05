"""Payment state changes, shared by the mock provider (immediate) and the Stripe
webhook (asynchronous). The webhook is the source of truth with real Stripe."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Order,
    OrderEvent,
    OrderStatus,
    Payment,
    PaymentRequest,
    PaymentRequestStatus,
    PaymentStatus,
)
from app.notifications.service import notify_order
from app.notifications.templates import NotificationKind
from app.realtime.bus import get_event_bus
from app.repositories import orders as orders_repo


def _event(order: Order, to: OrderStatus, note: str) -> OrderEvent:
    return OrderEvent(
        order_id=order.id,
        actor="system",
        from_status=order.status,
        to_status=to,
        note=note,
    )


def apply_authorized(session: AsyncSession, order: Order, payment: Payment) -> bool:
    """Card hold placed → NEW. No commit. False if there was nothing to do."""
    if payment.status not in (PaymentStatus.PENDING, PaymentStatus.FAILED):
        return False
    payment.status = PaymentStatus.AUTHORIZED
    if order.status != OrderStatus.PENDING_PAYMENT:
        return False  # e.g. cancelled/expired meanwhile — keep the audit trail only
    session.add(_event(order, OrderStatus.NEW, "payment authorised"))
    order.status = OrderStatus.NEW
    return True


async def after_authorized(order: Order) -> None:
    await notify_order(order, NotificationKind.ORDER_RECEIVED)
    # Wake the admin inbox (SSE) — it refetches NEW orders on this event.
    await get_event_bus().publish(
        {"order_id": order.id, "number": order.number, "status": order.status.value}
    )


async def apply_request_paid(
    session: AsyncSession, order: Order, payment: Payment
) -> bool:
    """Custom-order payment captured → request PAID, order APPROVED. No commit."""
    if payment.status not in (PaymentStatus.PENDING, PaymentStatus.FAILED):
        return False
    payment.status = PaymentStatus.CAPTURED
    pr = await session.scalar(
        select(PaymentRequest).where(PaymentRequest.order_id == order.id)
    )
    if pr is not None:
        pr.status = PaymentRequestStatus.PAID
    session.add(_event(order, OrderStatus.APPROVED, "payment request paid"))
    order.status = OrderStatus.APPROVED
    return True


async def _by_intent(session: AsyncSession, intent_id: str) -> Payment | None:
    return await session.scalar(
        select(Payment).where(Payment.stripe_payment_intent_id == intent_id)
    )


async def _order(session: AsyncSession, payment: Payment) -> Order:
    order = await orders_repo.get_by_id(session, payment.order_id)  # eager-loads all
    assert order is not None
    return order


async def handle_stripe_event(session: AsyncSession, event: dict) -> None:  # type: ignore[type-arg]
    """Apply one verified Stripe event. Commits; notifies after commit."""
    kind: str = event["type"]
    obj = event["data"]["object"]
    intent_id: str | None = (
        obj.get("payment_intent") if kind.startswith("charge.") else obj.get("id")
    )
    payment = await _by_intent(session, intent_id) if intent_id else None
    if payment is None:
        return  # not ours (or a stray test event) — ack, nothing to do
    order = await _order(session, payment)
    notify: NotificationKind | None = None
    wake = False

    if kind == "payment_intent.amount_capturable_updated":
        wake = apply_authorized(session, order, payment)
    elif kind == "payment_intent.succeeded":
        if await apply_request_paid(session, order, payment):
            notify = NotificationKind.PAYMENT_RECEIVED
        elif payment.status == PaymentStatus.AUTHORIZED:
            payment.status = PaymentStatus.CAPTURED  # admin capture confirmed
    elif kind == "payment_intent.payment_failed":
        if payment.status == PaymentStatus.PENDING:
            payment.status = PaymentStatus.FAILED  # customer can retry the same intent
    elif kind == "payment_intent.canceled":
        if payment.status in (PaymentStatus.PENDING, PaymentStatus.AUTHORIZED):
            payment.status = PaymentStatus.CANCELLED
    elif kind == "charge.refunded":
        full = obj.get("amount_refunded", 0) >= obj.get("amount", 0)
        payment.status = (
            PaymentStatus.REFUNDED if full else PaymentStatus.PARTIALLY_REFUNDED
        )
    elif kind == "charge.dispute.created":
        session.add(_event(order, OrderStatus.PROBLEM, "payment dispute opened"))
        order.status = OrderStatus.PROBLEM

    await session.commit()
    if wake:
        await after_authorized(order)
    if notify:
        await notify_order(order, notify)
