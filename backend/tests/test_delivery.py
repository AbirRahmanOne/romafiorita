"""Delivery engine: cut-offs, midnight date logic, blocked dates, fees (Europe/Rome)."""

from datetime import date, datetime, time

from app.domain import delivery
from app.domain.delivery import (
    DeliveryConfig,
    DeliveryTypeCode,
    Shift,
    ShiftConfig,
)

ROME = delivery.ROME_TZ
STD, MID = DeliveryTypeCode.STANDARD, DeliveryTypeCode.MIDNIGHT
MORNING, EVENING = Shift.MORNING, Shift.EVENING
D = date(2027, 2, 14)  # Sunday

CFG = DeliveryConfig(
    shifts={
        MORNING: ShiftConfig(time(9), time(13), fee_cents=0, capacity=20),
        EVENING: ShiftConfig(time(16), time(20), fee_cents=300, capacity=20),
    },
    midnight_fee_cents=900,
    midnight_capacity=5,
    cutoff_hour=14,
    blocked_dates=frozenset({"2027-02-20"}),
)


def rome(y: int, m: int, d: int, hh: int, mm: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=ROME)


def why(
    dtype: DeliveryTypeCode, day: date, shift: Shift | None, now: datetime
) -> str | None:
    return delivery.unavailable_reason(CFG, dtype, day, shift, now)


# --- area postcodes ------------------------------------------------------


def test_area_without_caps_accepts_any_rome_cap() -> None:
    assert delivery.cap_in_area("00144", [])
    assert delivery.cap_in_area("00199", [])
    assert not delivery.cap_in_area("00117", [])
    assert not delivery.cap_in_area("20121", [])  # Milan


def test_area_caps_win_once_filled() -> None:
    assert delivery.cap_in_area("00197", ["00197"])
    assert not delivery.cap_in_area("00144", ["00197"])


# --- standard: shift cut-offs --------------------------------------------


def test_morning_same_day_closes_at_shift_start() -> None:
    assert why(STD, D, MORNING, rome(2027, 2, 14, 8, 59)) is None
    assert why(STD, D, MORNING, rome(2027, 2, 14, 9, 0)) == "cutoff_passed"


def test_evening_same_day_closes_at_cutoff_hour() -> None:
    assert why(STD, D, EVENING, rome(2027, 2, 14, 13, 59)) is None
    assert why(STD, D, EVENING, rome(2027, 2, 14, 14, 0)) == "cutoff_passed"


def test_future_day_is_open() -> None:
    assert why(STD, D, EVENING, rome(2027, 2, 13, 22, 0)) is None


def test_past_day_is_closed() -> None:
    assert why(STD, D, EVENING, rome(2027, 2, 15, 8, 0)) == "cutoff_passed"


def test_standard_needs_a_shift() -> None:
    assert why(STD, D, None, rome(2027, 2, 1, 8)) == "shift_required"


# --- midnight: 00:00 at the START of the chosen date ---------------------


def test_midnight_is_the_start_of_the_date() -> None:
    at = delivery.midnight_at(D)
    assert at == rome(2027, 2, 14, 0, 0)
    start, end = delivery.delivery_window(CFG, MID, D, None)
    assert start == end == at


def test_midnight_cutoff_is_the_day_before() -> None:
    # Night between Sat 13 and Sun 14: order by Sat 13 at 14:00.
    assert why(MID, D, None, rome(2027, 2, 13, 13, 59)) is None
    assert why(MID, D, None, rome(2027, 2, 13, 14, 0)) == "cutoff_passed"
    assert why(MID, D, None, rome(2027, 2, 14, 0, 30)) == "cutoff_passed"


def test_midnight_ignores_the_shift() -> None:
    assert why(MID, D, MORNING, rome(2027, 2, 1, 8)) is None
    assert delivery.bucket(MID, MORNING) == "MIDNIGHT"


# --- blocked dates -------------------------------------------------------


def test_blocked_date_closes_both_types() -> None:
    blocked = date(2027, 2, 20)
    early = rome(2027, 2, 1, 8)
    assert why(STD, blocked, MORNING, early) == "date_unavailable"
    assert why(MID, blocked, None, early) == "date_unavailable"


# --- fees, capacity, windows ---------------------------------------------


def test_fees() -> None:
    assert delivery.fees(CFG, STD, MORNING) == (0, 0)  # 0 allowed
    assert delivery.fees(CFG, STD, EVENING) == (300, 0)
    assert delivery.fees(CFG, MID, None) == (0, 900)


def test_capacity_and_buckets() -> None:
    assert delivery.capacity(CFG, STD, EVENING) == 20
    assert delivery.capacity(CFG, MID, None) == 5
    assert delivery.bucket(STD, EVENING) == "EVENING"


def test_shift_window_is_dst_safe() -> None:
    # 2027-03-28: Rome springs forward at 02:00. Shift times stay wall-clock.
    start, end = delivery.delivery_window(CFG, STD, date(2027, 3, 28), MORNING)
    assert (start.hour, end.hour) == (9, 13)
    assert start.utcoffset() != rome(2027, 3, 27, 9).utcoffset()
