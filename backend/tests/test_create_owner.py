import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import verify_password
from app.models import Staff, StaffRole
from scripts.create_owner import ensure_owner


async def test_creates_first_owner_once(db_session: AsyncSession) -> None:
    assert await ensure_owner(db_session, "Boss@RomaFiorita.com", "password123") is True
    owner = await db_session.scalar(select(Staff))
    assert owner is not None
    assert owner.email == "boss@romafiorita.com"
    assert owner.role is StaffRole.OWNER
    assert verify_password(owner.hashed_password, "password123")
    # An active owner exists → a second run (every deploy) changes nothing.
    assert (
        await ensure_owner(db_session, "other@romafiorita.com", "password456") is False
    )
    assert len((await db_session.scalars(select(Staff))).all()) == 1


async def test_rejects_short_password(db_session: AsyncSession) -> None:
    with pytest.raises(ValueError):
        await ensure_owner(db_session, "boss@romafiorita.com", "short")
