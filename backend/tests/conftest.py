import os
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool, StaticPool

from app.core.security import hash_password
from app.db import get_session
from app.main import app
from app.models import (
    AddOn,
    Base,
    DeliveryArea,
    Product,
    ProductTier,
    ProductVariant,
    Staff,
    StaffRole,
)
from app.payments import MockPaymentProvider, get_payment_provider

OWNER_EMAIL = "owner@romafiorita.com"
FLORIST_EMAIL = "florist@romafiorita.com"
PASSWORD = "correct-horse-battery-staple"
LOGIN_URL = "/v1/admin/auth/login"


def _tiers(slug: str, premium_cents: int) -> list[ProductVariant]:
    """Three ascending tiers; PREMIUM is the default."""
    spec = [
        (ProductTier.STANDARD, round(premium_cents * 0.8), False),
        (ProductTier.PREMIUM, premium_cents, True),
        (ProductTier.LUXURY, round(premium_cents * 1.4), False),
    ]
    return [
        ProductVariant(
            sku=f"{slug}-{tier.value.lower()}",
            tier=tier,
            price_cents=cents,
            description_en=f"{tier.value} bouquet",
            description_it=f"Mazzo {tier.value}",
            is_default=is_default,
        )
        for tier, cents, is_default in spec
    ]


# Default to in-memory SQLite so local runs need no DB. CI sets
# TEST_DATABASE_URL to a real Postgres 16 to catch Postgres-only behaviour
# (native enums, FOR UPDATE, server defaults, constraints).
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


def _make_engine() -> AsyncEngine:
    if TEST_DATABASE_URL:
        # Fresh connection per test keeps function-scoped teardown clean.
        return create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    # Shared in-memory SQLite: StaticPool keeps a single connection so setup
    # and request handlers see the same database.
    return create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


async def _fresh_schema(conn: AsyncConnection) -> None:
    """Empty schema for each test. On Postgres the DB outlives the test: CI runs the
    migrations first (they seed delivery areas) and a test that fails during setup
    never reaches teardown, so drop whatever is there before creating."""
    if TEST_DATABASE_URL:
        await conn.run_sync(Base.metadata.drop_all)
    await conn.run_sync(Base.metadata.create_all)


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    engine = _make_engine()
    async with engine.begin() as conn:
        await _fresh_schema(conn)

    TestSession = async_sessionmaker(engine, expire_on_commit=False)
    async with TestSession() as session:
        session.add_all(
            [
                Product(
                    slug="rose-di-roma",
                    name_it="Rose di Roma",
                    name_en="Roses of Rome",
                    occasion="love",
                    category="Roses",
                    variants=_tiers("rose-di-roma", 4900),
                ),
                Product(
                    slug="primavera-romana",
                    name_it="Primavera Romana",
                    name_en="Roman Spring",
                    occasion="birthday",
                    category="Seasonal",
                    variants=_tiers("primavera-romana", 3900),
                ),
                Product(
                    slug="nascosto",
                    name_it="Nascosto",
                    name_en="Hidden",
                    occasion="love",
                    is_active=False,
                    variants=_tiers("nascosto", 1000),
                ),
                DeliveryArea(slug="eur", name_it="EUR", name_en="EUR", sort_order=10),
                # Has a CAP list → the recipient CAP must be in it.
                DeliveryArea(
                    slug="parioli",
                    name_it="Parioli",
                    name_en="Parioli",
                    sort_order=20,
                    postcodes=["00197"],
                ),
                DeliveryArea(
                    slug="chiuso", name_it="Chiuso", name_en="Closed", active=False
                ),
                AddOn(code="card", name_it="Biglietto", name_en="Card", price_cents=0),
                AddOn(code="vase", name_it="Vaso", name_en="Vase", price_cents=1800),
                Staff(
                    email=OWNER_EMAIL,
                    hashed_password=hash_password(PASSWORD),
                    name="Owner",
                    role=StaffRole.OWNER,
                ),
                Staff(
                    email=FLORIST_EMAIL,
                    hashed_password=hash_password(PASSWORD),
                    name="Florist",
                    role=StaffRole.FLORIST,
                ),
            ]
        )
        await session.commit()

    async def override_get_session() -> AsyncGenerator:
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    # Never hit real Stripe from tests, whatever STRIPE_SECRET_KEY is in .env.
    mock_provider = MockPaymentProvider()
    app.dependency_overrides[get_payment_provider] = lambda: mock_provider
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c

    app.dependency_overrides.clear()
    if TEST_DATABASE_URL:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


async def _login(client: AsyncClient, email: str) -> dict[str, str]:
    """Log in; return the CSRF header to use on subsequent mutations."""
    resp = await client.post(LOGIN_URL, json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return {"X-CSRF-Token": client.cookies["rf_csrf"]}


@pytest_asyncio.fixture
async def owner(client: AsyncClient) -> tuple[AsyncClient, dict[str, str]]:
    return client, await _login(client, OWNER_EMAIL)


@pytest_asyncio.fixture
async def florist(client: AsyncClient) -> tuple[AsyncClient, dict[str, str]]:
    return client, await _login(client, FLORIST_EMAIL)


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Raw session (fresh schema, no seed) for repository/domain tests."""
    engine = _make_engine()
    async with engine.begin() as conn:
        await _fresh_schema(conn)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    if TEST_DATABASE_URL:  # Postgres persists between tests — don't leak rows
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


FUTURE = "2027-06-15"  # a Tuesday, far from any cut-off


def _checkout_body(
    *,
    variant_id: str = "rose-di-roma-premium",
    delivery_type: str = "standard",
    shift: str | None = "MORNING",
    day: str = FUTURE,
    area: str = "eur",
    cap: str = "00144",
    quantity: int = 1,
) -> dict:
    body: dict = {
        "items": [{"variant_id": variant_id, "quantity": quantity}],
        "area": area,
        "delivery_type": delivery_type,
        "delivery_date": day,
        "sender": {"name": "Sam Sender", "email": "sam@example.com", "locale": "en"},
        "recipient": {
            "name": "Rita Recipient",
            "address_line": "Via Appia 1",
            "cap": cap,
            "city": "Roma",
        },
    }
    if shift and delivery_type == "standard":
        body["delivery_shift"] = shift
    return body


@pytest.fixture
def checkout_body():  # type: ignore[no-untyped-def]
    return _checkout_body


@pytest.fixture
def emails():  # type: ignore[no-untyped-def]
    """The MockEmailProvider singleton, cleared for the test."""
    from app.notifications import get_email_provider

    provider = get_email_provider()
    provider.sent.clear()  # type: ignore[attr-defined]
    return provider
