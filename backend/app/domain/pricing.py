"""Pricing — pure business logic. Totals are always computed here from
server-resolved prices; the client only ever sends IDs (spec §4C).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class QuoteLine:
    unit_price_cents: int
    quantity: int
    addon_prices_cents: Sequence[int] = ()


@dataclass(frozen=True)
class Quote:
    subtotal_cents: int
    delivery_cents: int
    time_fee_cents: int
    total_cents: int
    currency: str = "EUR"


def compute_quote(
    lines: Sequence[QuoteLine], delivery_cents: int = 0, time_fee_cents: int = 0
) -> Quote:
    """variant + add-ons per line, × quantity, + delivery (shift price) + time fee
    (midnight surcharge). Fees come from ``delivery.fees`` (dashboard settings)."""
    subtotal = sum(
        (line.unit_price_cents + sum(line.addon_prices_cents)) * line.quantity
        for line in lines
    )
    return Quote(
        subtotal_cents=subtotal,
        delivery_cents=delivery_cents,
        time_fee_cents=time_fee_cents,
        total_cents=subtotal + delivery_cents + time_fee_cents,
    )
