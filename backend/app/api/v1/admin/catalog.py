from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.public.catalog import serialize_product
from app.db import get_session
from app.deps import csrf_protect, require_roles
from app.integrations.r2 import canonical_media_url, signed_media_url
from app.models import Product, ProductVariant, StaffRole
from app.repositories import catalog as repo
from app.schemas import (
    AdminProductListResponse,
    AdminProductRead,
    AdminVariantRead,
    ProductCreate,
    ProductPatch,
    ProductRead,
    VariantCreate,
)

router = APIRouter(prefix="/v1/admin/products", tags=["admin-catalog"])

# Catalog writes: OWNER/MANAGER only, CSRF-protected (cookie auth).
_can_write = Depends(require_roles(StaffRole.OWNER, StaffRole.MANAGER))
_csrf = Depends(csrf_protect)


def _validate_variants(data: ProductCreate | ProductPatch) -> None:
    variants = data.variants or []
    tiers = [v.tier for v in variants]
    if len(set(tiers)) != len(tiers):
        raise HTTPException(
            status_code=422,
            detail={"code": "duplicate_tier", "message": "Each tier may appear once."},
        )
    if isinstance(data, ProductCreate) and sum(v.is_default for v in variants) != 1:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "one_default_required",
                "message": "Exactly one variant must be the default.",
            },
        )


@router.post(
    "", response_model=ProductRead, status_code=201, dependencies=[_can_write, _csrf]
)
async def create_product(
    data: ProductCreate, session: AsyncSession = Depends(get_session)
) -> ProductRead:
    _validate_variants(data)
    if await repo.slug_exists(session, data.slug):
        raise HTTPException(
            status_code=409,
            detail={"code": "slug_taken", "message": "Slug already exists."},
        )
    product = Product(
        slug=data.slug,
        name_it=data.name_it,
        name_en=data.name_en,
        subtitle_it=data.subtitle_it,
        subtitle_en=data.subtitle_en,
        occasion=data.occasion,
        category=data.category,
        flower_type=data.flower_type,
        tags=data.tags,
        images=[canonical_media_url(u) for u in data.images],
        is_active=data.is_active,
    )
    for v in data.variants:
        product.variants.append(_new_variant(data.slug, v))
    session.add(product)
    await session.commit()
    return serialize_product(product, "it")


def _new_variant(slug: str, v: VariantCreate) -> ProductVariant:
    return ProductVariant(
        sku=f"{slug}-{v.tier.value.lower()}",
        tier=v.tier,
        price_cents=v.price_cents,
        description_it=v.description_it,
        description_en=v.description_en,
        images=[canonical_media_url(u) for u in v.images],
        is_active=v.is_active,
        is_default=v.is_default,
        same_day=v.same_day,
        exact_time=v.exact_time,
        stock=v.stock,
    )


def _serialize_admin(p: Product) -> AdminProductRead:
    return AdminProductRead(
        slug=p.slug,
        name_it=p.name_it,
        name_en=p.name_en,
        subtitle_it=p.subtitle_it,
        subtitle_en=p.subtitle_en,
        occasion=p.occasion,
        category=p.category,
        flower_type=p.flower_type,
        tags=p.tags or [],
        images=[signed_media_url(u) for u in p.images or []],
        is_active=p.is_active,
        variants=[
            AdminVariantRead(
                id=v.sku,
                tier=v.tier,
                price_cents=v.price_cents,
                description_it=v.description_it,
                description_en=v.description_en,
                images=[signed_media_url(u) for u in v.images or []],
                is_active=v.is_active,
                is_default=v.is_default,
                same_day=v.same_day,
                exact_time=v.exact_time,
                stock=v.stock,
            )
            for v in p.variants
        ],
    )


@router.get("", response_model=AdminProductListResponse, dependencies=[_can_write])
async def list_products(
    session: AsyncSession = Depends(get_session),
) -> AdminProductListResponse:
    """All products, including hidden ones and inactive tiers."""
    rows = await repo.list_products(session, include_inactive=True)
    return AdminProductListResponse(items=[_serialize_admin(p) for p in rows])


@router.patch(
    "/{slug}", response_model=AdminProductRead, dependencies=[_can_write, _csrf]
)
async def patch_product(
    slug: str, data: ProductPatch, session: AsyncSession = Depends(get_session)
) -> AdminProductRead:
    product = await repo.get_product_by_slug(session, slug, include_inactive=True)
    if product is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "product_not_found", "message": "Product not found."},
        )
    _validate_variants(data)
    fields = data.model_dump(exclude_unset=True, exclude={"variants"})
    if "images" in fields:
        fields["images"] = [canonical_media_url(u) for u in fields["images"] or []]
    for name, value in fields.items():
        setattr(product, name, value)
    by_tier = {v.tier: v for v in product.variants}
    for v in data.variants or []:
        existing = by_tier.get(v.tier)
        if existing is None:
            product.variants.append(_new_variant(slug, v))
            continue
        vals = v.model_dump(exclude={"tier", "is_default"})
        vals["images"] = [canonical_media_url(u) for u in vals["images"]]
        for name, value in vals.items():
            setattr(existing, name, value)
    if data.variants and any(v.is_default for v in data.variants):
        chosen = next(v.tier for v in data.variants if v.is_default)
        for pv in product.variants:
            pv.is_default = pv.tier == chosen
    await session.commit()
    refreshed = await repo.get_product_by_slug(session, slug, include_inactive=True)
    assert refreshed is not None
    return _serialize_admin(refreshed)
