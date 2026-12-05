from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import rate_limit
from app.domain import delivery
from app.domain.delivery import DeliveryTypeCode, Shift
from app.repositories import areas as area_repo
from app.repositories import slots as slot_repo
from app.schemas import (
    DeliveryAreaListResponse,
    DeliveryAreaRead,
    DeliveryAvailability,
    MidnightAvailability,
    ShiftAvailability,
)
from app.services import settings as settings_svc

router = APIRouter(prefix="/v1/delivery", tags=["delivery"])


@router.get(
    "/areas", response_model=DeliveryAreaListResponse, operation_id="deliveryAreas"
)
async def areas(
    session: AsyncSession = Depends(get_session),
) -> DeliveryAreaListResponse:
    """Active Rome delivery areas, in display order."""
    rows = await area_repo.list_areas(session)
    return DeliveryAreaListResponse(
        items=[DeliveryAreaRead.model_validate(a) for a in rows]
    )


@router.get(
    "/availability",
    response_model=DeliveryAvailability,
    operation_id="deliveryAvailability",
    dependencies=[Depends(rate_limit("delivery_check", limit=60))],
)
async def availability(
    date_: date | None = Query(default=None, alias="date"),
    session: AsyncSession = Depends(get_session),
) -> DeliveryAvailability:
    """What can be booked on a Rome date: each standard shift + the midnight run."""
    now = datetime.now(UTC)
    day = date_ or now.astimezone(delivery.ROME_TZ).date()
    cfg = settings_svc.delivery_config(await settings_svc.get_settings(session))
    taken = await slot_repo.held(session, day)

    def status(dtype: DeliveryTypeCode, shift: Shift | None) -> tuple[bool, bool]:
        full = taken.get(delivery.bucket(dtype, shift), 0) >= delivery.capacity(
            cfg, dtype, shift
        )
        closed = delivery.unavailable_reason(cfg, dtype, day, shift, now) is not None
        return not (full or closed), full

    shifts = []
    for code, s in cfg.shifts.items():
        available, full = status(DeliveryTypeCode.STANDARD, code)
        shifts.append(
            ShiftAvailability(
                code=code.value,
                start=s.start.strftime("%H:%M"),
                end=s.end.strftime("%H:%M"),
                fee_cents=s.fee_cents,
                available=available,
                full=full,
                order_by=delivery.deadline(cfg, DeliveryTypeCode.STANDARD, day, code),
            )
        )
    m_available, m_full = status(DeliveryTypeCode.MIDNIGHT, None)
    return DeliveryAvailability(
        date=day,
        blocked=day.isoformat() in cfg.blocked_dates,
        shifts=shifts,
        midnight=MidnightAvailability(
            fee_cents=cfg.midnight_fee_cents,
            at=delivery.midnight_at(day),
            night_of=day - timedelta(days=1),
            available=m_available,
            full=m_full,
            order_by=delivery.deadline(cfg, DeliveryTypeCode.MIDNIGHT, day, None),
        ),
    )
