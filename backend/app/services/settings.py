"""Settings: one JSON document (row id=1) merged over code defaults.

Business identity fields stay null until the client supplies them (spec §J).
"""

from __future__ import annotations

from copy import deepcopy
from datetime import time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.delivery import DeliveryConfig, Shift, ShiftConfig
from app.models import AppSettings

DEFAULTS: dict[str, Any] = {
    "cutoffs": {"rome_hour": 14},  # placeholder [14:00]
    "blocked_dates": [],
    # Rome delivery (Europe/Rome wall-clock). All values are placeholders until the
    # client confirms: shift times, prices (0 allowed), per-shift daily capacity,
    # midnight fee €[Y] and max deliveries per night.
    "delivery": {
        "shifts": {
            "MORNING": {
                "start": "09:00",
                "end": "13:00",
                "fee_cents": 0,
                "capacity": 20,
            },
            "EVENING": {
                "start": "16:00",
                "end": "20:00",
                "fee_cents": 0,
                "capacity": 20,
            },
        },
        "midnight": {"fee_cents": 900, "capacity": 5},
    },
    "notification_recipients": [],
    "business": {
        "company_name": None,
        "address": None,
        "vat_number": None,
        "pec": None,
        "phone": None,
        "whatsapp": "+393297837545",
        "email": "ciao@romafiorita.com",  # public contact address
    },
}


def _merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = {**out[key], **value}
        else:
            out[key] = value
    return out


async def _row(session: AsyncSession) -> AppSettings:
    row = await session.get(AppSettings, 1)
    if row is None:
        row = AppSettings(id=1, data={})
        session.add(row)
        await session.flush()
    return row


async def get_settings(session: AsyncSession) -> dict[str, Any]:
    row = await _row(session)
    return _merge(DEFAULTS, row.data)


async def update_settings(
    session: AsyncSession, patch: dict[str, Any]
) -> dict[str, Any]:
    row = await _row(session)
    row.data = _merge(row.data, patch)  # reassign so SQLAlchemy tracks the change
    await session.commit()
    return _merge(DEFAULTS, row.data)


def delivery_config(data: dict[str, Any]) -> DeliveryConfig:
    """Typed view of the delivery settings from an already-merged settings dict."""
    d = data["delivery"]
    return DeliveryConfig(
        shifts={
            Shift(code): ShiftConfig(
                start=time.fromisoformat(v["start"]),
                end=time.fromisoformat(v["end"]),
                fee_cents=v["fee_cents"],
                capacity=v["capacity"],
            )
            for code, v in d["shifts"].items()
        },
        midnight_fee_cents=d["midnight"]["fee_cents"],
        midnight_capacity=d["midnight"]["capacity"],
        cutoff_hour=data["cutoffs"]["rome_hour"],
        blocked_dates=frozenset(data["blocked_dates"]),
    )
