"""Race-safe delivery capacity: one counter per (Rome date, shift).

Shifts are MORNING / EVENING (standard) and MIDNIGHT (one midnight run per
night). Booking is a single atomic UPDATE guarded by ``held_count < capacity``;
the database serialises row updates, so concurrent checkouts can never overbook.
``capacity`` is passed in from the current settings on every booking, so a
dashboard change applies immediately (the stored column just mirrors it).
"""

from __future__ import annotations

from datetime import date
from typing import cast

from sqlalchemy import CursorResult, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SlotCapacity


async def _ensure_counter(
    session: AsyncSession, slot_date: date, shift: str, capacity: int
) -> None:
    exists = await session.scalar(
        select(SlotCapacity.id).where(
            SlotCapacity.slot_date == slot_date, SlotCapacity.shift == shift
        )
    )
    if exists is not None:
        return
    try:
        async with session.begin_nested():  # savepoint: survive a concurrent insert
            session.add(
                SlotCapacity(
                    slot_date=slot_date, shift=shift, capacity=capacity, held_count=0
                )
            )
    except IntegrityError:
        pass  # created concurrently — fine, the UPDATE below will handle it


async def book(
    session: AsyncSession, slot_date: date, shift: str, capacity: int
) -> bool:
    """Atomically take one place in ``shift`` on ``slot_date``. False if full."""
    await _ensure_counter(session, slot_date, shift, capacity)
    result = cast(
        "CursorResult[object]",
        await session.execute(
            update(SlotCapacity)
            .where(
                SlotCapacity.slot_date == slot_date,
                SlotCapacity.shift == shift,
                SlotCapacity.held_count < capacity,
            )
            .values(held_count=SlotCapacity.held_count + 1, capacity=capacity)
        ),
    )
    return result.rowcount == 1


async def release(session: AsyncSession, slot_date: date, shift: str) -> None:
    await session.execute(
        update(SlotCapacity)
        .where(
            SlotCapacity.slot_date == slot_date,
            SlotCapacity.shift == shift,
            SlotCapacity.held_count > 0,
        )
        .values(held_count=SlotCapacity.held_count - 1)
    )


async def held(session: AsyncSession, slot_date: date) -> dict[str, int]:
    """{shift: places taken} on ``slot_date`` (for availability)."""
    rows = await session.execute(
        select(SlotCapacity.shift, SlotCapacity.held_count).where(
            SlotCapacity.slot_date == slot_date, SlotCapacity.shift.is_not(None)
        )
    )
    return {str(shift): count for shift, count in rows.all()}
