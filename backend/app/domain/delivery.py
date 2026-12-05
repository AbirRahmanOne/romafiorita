"""Delivery engine — pure business logic (no FastAPI, no DB).

Rome only. Two delivery types:

- **standard**: a date + a MORNING or EVENING shift (times, price, capacity are
  dashboard settings);
- **midnight**: exactly 00:00 at the *start* of the chosen date, i.e. the night
  between the day before and that date.

Cut-off (Europe/Rome): a standard shift on day D must be ordered before the
earlier of D at the cut-off hour and the shift start; a midnight delivery on D
before the cut-off hour on D-1. Blocked dates close both.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

ROME_TZ = ZoneInfo("Europe/Rome")

# Rome CAPs 00118–00199: the fallback check while an area has no CAP list yet.
ROME_CAP_MIN = 118  # placeholder
ROME_CAP_MAX = 199  # placeholder
RESERVATION_HOLD = timedelta(minutes=15)  # placeholder: unpaid hold lifetime

_CAP_RE = re.compile(r"^\d{5}$")


class DeliveryTypeCode(StrEnum):
    STANDARD = "standard"
    MIDNIGHT = "midnight"


class Shift(StrEnum):
    MORNING = "MORNING"
    EVENING = "EVENING"


MIDNIGHT_BUCKET = "MIDNIGHT"  # capacity bucket for the one midnight run per night


@dataclass(frozen=True)
class ShiftConfig:
    start: time
    end: time
    fee_cents: int
    capacity: int


@dataclass(frozen=True)
class DeliveryConfig:
    shifts: dict[Shift, ShiftConfig]
    midnight_fee_cents: int
    midnight_capacity: int
    cutoff_hour: int
    blocked_dates: frozenset[str]


def is_rome_cap(postcode: str) -> bool:
    cap = postcode.strip()
    return bool(_CAP_RE.match(cap)) and ROME_CAP_MIN <= int(cap) <= ROME_CAP_MAX


def cap_in_area(postcode: str, area_postcodes: list[str]) -> bool:
    """The area's CAP list wins once the client fills it; until then, any Rome CAP."""
    cap = postcode.strip()
    return cap in area_postcodes if area_postcodes else is_rome_cap(cap)


def _at(day: date, t: time) -> datetime:
    return datetime.combine(day, t, ROME_TZ)


def midnight_at(day: date) -> datetime:
    """00:00 at the start of ``day`` — the night between ``day - 1`` and ``day``."""
    return _at(day, time(0, 0))


def deadline(
    cfg: DeliveryConfig, dtype: DeliveryTypeCode, day: date, shift: Shift | None
) -> datetime:
    """Last moment (exclusive) an order for this delivery can be placed."""
    if dtype is DeliveryTypeCode.MIDNIGHT:
        return _at(day - timedelta(days=1), time(cfg.cutoff_hour))
    assert shift is not None
    return min(_at(day, time(cfg.cutoff_hour)), _at(day, cfg.shifts[shift].start))


def bucket(dtype: DeliveryTypeCode, shift: Shift | None) -> str:
    """Capacity bucket name (also stored on the order as its shift)."""
    if dtype is DeliveryTypeCode.MIDNIGHT:
        return MIDNIGHT_BUCKET
    assert shift is not None
    return shift.value


def capacity(cfg: DeliveryConfig, dtype: DeliveryTypeCode, shift: Shift | None) -> int:
    if dtype is DeliveryTypeCode.MIDNIGHT:
        return cfg.midnight_capacity
    assert shift is not None
    return cfg.shifts[shift].capacity


def fees(
    cfg: DeliveryConfig, dtype: DeliveryTypeCode, shift: Shift | None
) -> tuple[int, int]:
    """(delivery_cents, time_fee_cents): shift price, or the midnight surcharge."""
    if dtype is DeliveryTypeCode.MIDNIGHT:
        return 0, cfg.midnight_fee_cents
    return (cfg.shifts[shift].fee_cents if shift else 0), 0


def delivery_window(
    cfg: DeliveryConfig, dtype: DeliveryTypeCode, day: date, shift: Shift | None
) -> tuple[datetime, datetime]:
    """When the rider arrives: the shift span, or exactly midnight."""
    if dtype is DeliveryTypeCode.MIDNIGHT:
        at = midnight_at(day)
        return at, at
    assert shift is not None
    s = cfg.shifts[shift]
    return _at(day, s.start), _at(day, s.end)


def unavailable_reason(
    cfg: DeliveryConfig,
    dtype: DeliveryTypeCode,
    day: date,
    shift: Shift | None,
    now: datetime,
) -> str | None:
    """Error code if this delivery can't be booked (capacity aside), else None."""
    if dtype is DeliveryTypeCode.STANDARD and shift is None:
        return "shift_required"
    if day.isoformat() in cfg.blocked_dates:
        return "date_unavailable"
    if now >= deadline(cfg, dtype, day, shift):
        return "cutoff_passed"
    return None
