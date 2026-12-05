"""Background task functions (pure callables on a session).

Phase 5b schedules these with arq + Redis cron. They are written so they can be
unit-tested directly and called from a scheduler without change.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domain.delivery import RESERVATION_HOLD
from app.models import Order, OrderEvent, OrderStatus, Payment, Reminder
from app.notifications.service import notify_occasion_reminder
from app.payments import PaymentProvider, get_payment_provider
from app.repositories import orders as orders_repo
from app.repositories import slots as slot_repo
from app.services.payment_events import after_authorized, apply_authorized

# Occasion reminders fire this many days before the date (spec §G).
REMINDER_LEAD_DAYS = (7, 2)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


async def expire_stale_holds(
    session: AsyncSession,
    now: datetime | None = None,
    provider: PaymentProvider | None = None,
) -> int:
    """Release slot holds for orders stuck in PENDING_PAYMENT past the hold window
    (unpaid checkouts), and mark them EXPIRED.

    Safety net for a missed Stripe webhook: ask the provider first, and if the card
    was actually authorised move the order to NEW instead of expiring it."""
    now = now or datetime.now(UTC)
    provider = provider or get_payment_provider()
    threshold = now - RESERVATION_HOLD
    orders = (
        await session.scalars(
            select(Order).where(Order.status == OrderStatus.PENDING_PAYMENT)
        )
    ).all()
    expired = 0
    recovered: list[Order] = []
    for order in orders:
        if _aware(order.created_at) >= threshold:
            continue
        payment = await session.scalar(
            select(Payment)
            .where(Payment.order_id == order.id)
            .order_by(Payment.id.desc())
        )
        if payment and payment.stripe_payment_intent_id:
            intent = await provider.retrieve(payment.stripe_payment_intent_id)
            if intent.status == "authorized" and apply_authorized(
                session, order, payment
            ):
                recovered.append(order)
                continue
        if order.delivery_shift and order.delivery_date:
            await slot_repo.release(session, order.delivery_date, order.delivery_shift)
        order.status = OrderStatus.EXPIRED
        session.add(
            OrderEvent(
                order_id=order.id,
                actor="system",
                from_status=OrderStatus.PENDING_PAYMENT,
                to_status=OrderStatus.EXPIRED,
                note="reservation expired",
            )
        )
        expired += 1
    if expired or recovered:
        await session.commit()
    for order in recovered:
        # Reload with relationships eager-loaded: notifications read customer/items.
        loaded = await orders_repo.get_by_id(session, order.id)
        if loaded is not None:
            await after_authorized(loaded)
    return expired


async def send_due_occasion_reminders(
    session: AsyncSession, today: date | None = None
) -> int:
    """Send occasion reminders due today (7 and 2 days before), once each."""
    today = today or datetime.now(UTC).date()
    target_dates = [today + timedelta(days=d) for d in REMINDER_LEAD_DAYS]
    reminders = (
        await session.scalars(
            select(Reminder)
            .where(Reminder.remind_on.in_(target_dates), Reminder.sent_at.is_(None))
            .options(selectinload(Reminder.customer))
        )
    ).all()
    sent = 0
    for reminder in reminders:
        customer = reminder.customer
        if customer and customer.email:
            await notify_occasion_reminder(
                customer.email, customer.locale, reminder.occasion
            )
        reminder.sent_at = datetime.now(UTC)
        sent += 1
    if sent:
        await session.commit()
    return sent


async def anonymise_old_recipients(session: AsyncSession, cutoff: datetime) -> int:
    """GDPR retention: strip recipient address/phone and card messages from
    delivered orders older than ``cutoff``."""
    orders = (
        await session.scalars(
            select(Order)
            .where(Order.status == OrderStatus.DELIVERED)
            .options(selectinload(Order.recipient))
        )
    ).all()
    anonymised = 0
    for order in orders:
        if _aware(order.updated_at) >= cutoff:
            continue
        if order.card_message is None and order.recipient is None:
            continue
        order.card_message = None
        if order.recipient:
            order.recipient.address_line = "[anonymised]"
            order.recipient.phone = None
        anonymised += 1
    if anonymised:
        await session.commit()
    return anonymised
