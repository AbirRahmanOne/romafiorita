"""Seed sample Roma Fiorita data. Run: python seed.py (after migrations)."""

import asyncio

from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import (
    AddOn,
    Product,
    ProductTier,
    ProductVariant,
)


def _photo(unsplash_id: str) -> str:
    # Sample photo so storefront, admin and emails all show the same picture.
    # Replace with real workshop photos via admin → Products.
    return f"https://images.unsplash.com/{unsplash_id}?w=400&h=500&fit=crop&q=75&auto=format"


def _tiers(slug: str, premium_cents: int) -> list[ProductVariant]:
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
            is_default=is_default,
        )
        for tier, cents, is_default in spec
    ]


async def seed() -> None:
    session_maker = get_sessionmaker()
    async with session_maker() as session:
        existing = await session.scalar(select(Product).limit(1))
        if existing:
            print("Already seeded; skipping.")
            return

        session.add_all(
            [
                Product(
                    slug="rose-di-roma",
                    name_it="Rose di Roma",
                    name_en="Roses of Rome",
                    subtitle_it="Un classico mazzo di rose fresche.",
                    subtitle_en="A classic bouquet of fresh roses.",
                    occasion="love",
                    category="Roses",
                    images=[_photo("photo-1572454591674-2739f30d8c40")],
                    variants=_tiers("rose-di-roma", 4900),
                ),
                Product(
                    slug="primavera-romana",
                    name_it="Primavera Romana",
                    name_en="Roman Spring",
                    subtitle_it="Composizione colorata di stagione.",
                    subtitle_en="A colourful seasonal arrangement.",
                    occasion="birthday",
                    category="Seasonal",
                    images=[_photo("photo-1522673607200-164d1b6ce486")],
                    variants=_tiers("primavera-romana", 3900),
                ),
            ]
        )
        session.add_all(
            [
                AddOn(
                    code="card",
                    name_it="Biglietto scritto a mano",
                    name_en="Handwritten card",
                    price_cents=0,
                ),
                AddOn(
                    code="chocolates",
                    name_it="Scatola di cioccolatini",
                    name_en="Box of chocolates",
                    price_cents=1200,
                ),
                AddOn(
                    code="vase",
                    name_it="Vaso di vetro",
                    name_en="Glass vase",
                    price_cents=1800,
                ),
            ]
        )

        await session.commit()
        # Delivery areas are seeded by migration d4f6b8c0e2a4.
        print("Seeded sample products and add-ons.")


if __name__ == "__main__":
    asyncio.run(seed())
