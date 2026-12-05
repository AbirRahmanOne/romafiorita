"""Checkout use case: validate → price → book slot → create order → authorise.

All prices are recomputed server-side. Website orders use manual capture: the
payment is authorised here (mock) and captured when the shop accepts the order.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import ids
from app.domain import delivery
from app.domain.delivery import DeliveryTypeCode, Shift
from app.domain.pricing import Quote, QuoteLine, compute_quote
from app.models import (
    AddOn,
    Customer,
    DeliveryType,
    Order,
    OrderItem,
    OrderStatus,
    Payment,
    PaymentStatus,
    ProductVariant,
    Recipient,
)
from app.payments import PaymentIntent, PaymentProvider
from app.repositories import areas as area_repo
from app.repositories import catalog as catalog_repo
from app.repositories import slots as slot_repo
from app.schemas import CheckoutRequest
from app.services import settings as settings_svc
from app.services.payment_events import after_authorized, apply_authorized

_DELIVERY_TYPE = {
    DeliveryTypeCode.STANDARD: DeliveryType.STANDARD,
    DeliveryTypeCode.MIDNIGHT: DeliveryType.EXACT_MIDNIGHT,
}
_MESSAGES = {
    "shift_required": ("Standard delivery needs a Morning or Evening shift.", 422),
    "date_unavailable": ("That delivery date is closed.", 409),
    "cutoff_passed": ("Too late to order for that delivery.", 409),
}


class CheckoutError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


async def create_checkout(
    session: AsyncSession,
    provider: PaymentProvider,
    data: CheckoutRequest,
    account: Customer | None = None,
) -> tuple[Order, str, PaymentIntent]:
    area = await area_repo.get_active(session, data.area)
    if area is None:
        raise CheckoutError("area_unavailable", "We don't deliver to that area.")
    if not delivery.cap_in_area(data.recipient.cap, area.postcodes):
        raise CheckoutError(
            "postcode_not_in_area", "That postcode isn't in the chosen area."
        )

    now = datetime.now(UTC)
    dtype = DeliveryTypeCode(data.delivery_type)
    shift = (
        Shift(data.delivery_shift)
        if dtype is DeliveryTypeCode.STANDARD and data.delivery_shift
        else None
    )
    day = data.delivery_date
    cfg = settings_svc.delivery_config(await settings_svc.get_settings(session))
    reason = delivery.unavailable_reason(cfg, dtype, day, shift, now)
    if reason:
        message, status = _MESSAGES[reason]
        raise CheckoutError(reason, message, status)

    # Resolve prices + snapshots server-side.
    variants = await catalog_repo.active_variants_by_sku(
        session, [i.variant_id for i in data.items]
    )
    codes = {c for item in data.items for c in item.addons}
    addons = await catalog_repo.active_addons_by_code(session, list(codes))
    addon_prices = {code: a.price_cents for code, a in addons.items()}

    lines: list[QuoteLine] = []
    for item in data.items:
        variant = variants.get(item.variant_id)
        if variant is None:
            raise CheckoutError("unknown_variant", f"Unknown variant {item.variant_id}")
        missing = [c for c in item.addons if c not in addon_prices]
        if missing:
            raise CheckoutError("unknown_addon", f"Unknown add-on(s): {missing}")
        lines.append(
            QuoteLine(
                unit_price_cents=variant.price_cents,
                quantity=item.quantity,
                addon_prices_cents=[addon_prices[c] for c in item.addons],
            )
        )
    quote = compute_quote(lines, *delivery.fees(cfg, dtype, shift))

    # Take a place in the shift / midnight run (race-safe). Nothing is committed
    # before this, so a refusal leaves no trace.
    bucket = delivery.bucket(dtype, shift)
    if not await slot_repo.book(
        session, day, bucket, delivery.capacity(cfg, dtype, shift)
    ):
        raise CheckoutError("shift_full", "That delivery is fully booked.", 409)
    slot_start, slot_end = delivery.delivery_window(cfg, dtype, day, shift)

    order = _build_order(
        data,
        quote,
        _DELIVERY_TYPE[dtype],
        day,
        slot_start,
        slot_end,
        variants,
        account,
        addons,
    )
    order.delivery_shift = bucket
    order.delivery_area_id = area.id
    order.delivery_area_name = area.name_it
    session.add(order)
    await session.flush()  # assign order.id

    order.number = ids.order_number(order.id, datetime.now(UTC).year)
    token = ids.new_token()
    order.track_token_hash = ids.hash_token(token)

    intent = await provider.create_intent(
        amount_cents=quote.total_cents,
        currency="EUR",
        manual_capture=True,
        metadata={"order_id": str(order.id), "order_number": order.number},
        idempotency_key=f"order-{order.id}-{quote.total_cents}",
    )
    payment = Payment(
        order_id=order.id,
        stripe_payment_intent_id=intent.id,
        amount_cents=quote.total_cents,
        status=PaymentStatus.PENDING,
    )
    session.add(payment)
    # Mock authorises at once. Real Stripe leaves the order PENDING_PAYMENT until the
    # payment_intent.amount_capturable_updated webhook (services/payment_events).
    authorized = intent.status == "authorized" and apply_authorized(
        session, order, payment
    )
    await session.commit()
    if authorized:
        await after_authorized(order)
    return order, token, intent


def _build_order(
    data: CheckoutRequest,
    quote: Quote,
    dtype: DeliveryType,
    delivery_date: date,
    slot_start: datetime | None,
    slot_end: datetime | None,
    variants: dict[str, ProductVariant],
    account: Customer | None = None,
    addons: dict[str, AddOn] | None = None,
) -> Order:
    if account is not None:
        # Signed in: the order belongs to the account; fill gaps from this checkout.
        account.phone = account.phone or data.sender.phone
        account.country = account.country or data.sender.country
    order = Order(
        status=OrderStatus.PENDING_PAYMENT,
        customer=account
        or Customer(
            name=data.sender.name,
            email=data.sender.email,
            phone=data.sender.phone,
            country=data.sender.country,
            locale=data.sender.locale,
        ),
        recipient=Recipient(
            name=data.recipient.name,
            phone=data.recipient.phone,
            address_line=data.recipient.address_line,
            cap=data.recipient.cap,
            city=data.recipient.city,
            address_type=data.recipient.address_type,
            notes=data.recipient.notes,
        ),
        delivery_type=dtype,
        delivery_date=delivery_date,
        slot_start=slot_start,
        slot_end=slot_end,
        subtotal_cents=quote.subtotal_cents,
        delivery_fee_cents=quote.delivery_cents,
        time_fee_cents=quote.time_fee_cents,
        total_cents=quote.total_cents,
        currency=quote.currency,
        card_message=data.card_message,
        hide_sender=data.hide_sender,
    )
    for item in data.items:
        variant = variants[item.variant_id]
        product = variant.product
        order.items.append(
            OrderItem(
                product_id=product.id,
                variant_id=variant.id,
                name_snapshot=product.name_en or product.name_it,
                tier_snapshot=variant.tier.value,
                quantity=item.quantity,
                unit_price_cents=variant.price_cents,
                addons=[
                    {
                        "code": c,
                        "name": addons[c].name_en,
                        "price_cents": addons[c].price_cents,
                    }
                    for c in item.addons
                ]
                if addons
                else [],
            )
        )
    return order
