from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DeliveryArea


async def list_areas(
    session: AsyncSession, *, include_inactive: bool = False
) -> Sequence[DeliveryArea]:
    stmt = select(DeliveryArea).order_by(DeliveryArea.sort_order, DeliveryArea.id)
    if not include_inactive:
        stmt = stmt.where(DeliveryArea.active.is_(True))
    return (await session.scalars(stmt)).all()


async def get_active(session: AsyncSession, slug: str) -> DeliveryArea | None:
    return await session.scalar(
        select(DeliveryArea).where(
            DeliveryArea.slug == slug, DeliveryArea.active.is_(True)
        )
    )
