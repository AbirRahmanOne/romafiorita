from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories import slots as repo

_DAY = date(2027, 6, 15)


async def test_capacity_cannot_be_exceeded(db_session: AsyncSession) -> None:
    assert await repo.book(db_session, _DAY, "MORNING", capacity=2) is True
    assert await repo.book(db_session, _DAY, "MORNING", capacity=2) is True
    assert await repo.book(db_session, _DAY, "MORNING", capacity=2) is False


async def test_shifts_are_separate_buckets(db_session: AsyncSession) -> None:
    assert await repo.book(db_session, _DAY, "MORNING", capacity=1) is True
    assert await repo.book(db_session, _DAY, "EVENING", capacity=1) is True
    assert await repo.book(db_session, _DAY, "MIDNIGHT", capacity=1) is True
    assert await repo.held(db_session, _DAY) == {
        "MORNING": 1,
        "EVENING": 1,
        "MIDNIGHT": 1,
    }


async def test_release_frees_a_place(db_session: AsyncSession) -> None:
    assert await repo.book(db_session, _DAY, "MIDNIGHT", capacity=1) is True
    assert await repo.book(db_session, _DAY, "MIDNIGHT", capacity=1) is False
    await repo.release(db_session, _DAY, "MIDNIGHT")
    assert await repo.book(db_session, _DAY, "MIDNIGHT", capacity=1) is True


async def test_zero_capacity_closes_the_shift(db_session: AsyncSession) -> None:
    assert await repo.book(db_session, _DAY, "EVENING", capacity=0) is False
