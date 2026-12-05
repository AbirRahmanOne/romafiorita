"""Admin CRUD for Rome delivery areas (Settings → Delivery areas). OWNER/MANAGER."""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import csrf_protect, require_roles
from app.models import DeliveryArea, StaffRole
from app.repositories import areas as repo
from app.schemas import (
    AdminDeliveryAreaList,
    AdminDeliveryAreaRead,
    DeliveryAreaCreate,
    DeliveryAreaUpdate,
)

router = APIRouter(prefix="/v1/admin/delivery-areas", tags=["admin-settings"])

_can = Depends(require_roles(StaffRole.OWNER, StaffRole.MANAGER))
_csrf = Depends(csrf_protect)


def _slug_taken() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "slug_taken",
            "message": "Another area already uses that slug.",
        },
    )


async def _get(session: AsyncSession, area_id: int) -> DeliveryArea:
    area = await session.get(DeliveryArea, area_id)
    if area is None:
        raise HTTPException(
            status_code=404, detail={"code": "not_found", "message": "No such area."}
        )
    return area


async def _save(session: AsyncSession, area: DeliveryArea) -> AdminDeliveryAreaRead:
    try:
        await session.commit()
    except IntegrityError as exc:  # unique slug
        await session.rollback()
        raise _slug_taken() from exc
    await session.refresh(area)
    return AdminDeliveryAreaRead.model_validate(area)


@router.get("", response_model=AdminDeliveryAreaList, dependencies=[_can])
async def list_areas(
    session: AsyncSession = Depends(get_session),
) -> AdminDeliveryAreaList:
    rows = await repo.list_areas(session, include_inactive=True)
    return AdminDeliveryAreaList(
        items=[AdminDeliveryAreaRead.model_validate(a) for a in rows]
    )


@router.post(
    "",
    response_model=AdminDeliveryAreaRead,
    status_code=201,
    dependencies=[_can, _csrf],
)
async def create_area(
    body: DeliveryAreaCreate, session: AsyncSession = Depends(get_session)
) -> AdminDeliveryAreaRead:
    area = DeliveryArea(**body.model_dump())
    session.add(area)
    return await _save(session, area)


@router.patch(
    "/{area_id}", response_model=AdminDeliveryAreaRead, dependencies=[_can, _csrf]
)
async def update_area(
    area_id: int, body: DeliveryAreaUpdate, session: AsyncSession = Depends(get_session)
) -> AdminDeliveryAreaRead:
    area = await _get(session, area_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(area, field, value)
    return await _save(session, area)


@router.delete("/{area_id}", status_code=204, dependencies=[_can, _csrf])
async def delete_area(
    area_id: int, session: AsyncSession = Depends(get_session)
) -> Response:
    """Past orders keep the area name (snapshot); their link is set to null."""
    await session.delete(await _get(session, area_id))
    await session.commit()
    return Response(status_code=204)
