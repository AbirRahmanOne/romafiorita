"""Storefront customer accounts: register, login, logout, me, my orders.

Session = one httpOnly JWT cookie (SameSite=Lax, so cross-site POSTs never carry it;
the API and storefront are same-site in prod). Guest checkout stays available.
"""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.v1.public.orders import track_response
from app.config import settings
from app.core import security
from app.db import get_session
from app.deps import CUSTOMER_COOKIE, get_current_customer, rate_limit
from app.models import Customer, Order, OrderStatus
from app.notifications.service import notify_password_reset
from app.repositories import orders as repo
from app.schemas import (
    AccountForgot,
    AccountLogin,
    AccountMe,
    AccountOrderList,
    AccountOrderRead,
    AccountRegister,
    AccountReset,
    TrackItem,
    TrackResponse,
)

router = APIRouter(prefix="/v1/account", tags=["account"])


def _set_cookie(response: Response, customer: Customer) -> None:
    response.set_cookie(
        CUSTOMER_COOKIE,
        security.create_customer_token(customer.id),
        max_age=settings.refresh_token_ttl_days * 86400,
        path="/",
        domain=settings.cookie_domain,
        secure=settings.secure_cookies,
        httponly=True,
        samesite="lax",
    )


@router.post(
    "/register",
    response_model=AccountMe,
    status_code=201,
    dependencies=[Depends(rate_limit("account", limit=10))],
)
async def register(
    data: AccountRegister,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> Customer:
    email = data.email.lower()
    taken = await session.scalar(
        select(Customer.id).where(
            Customer.email == email, Customer.password_hash.is_not(None)
        )
    )
    if taken:
        raise HTTPException(
            status_code=409,
            detail={"code": "email_taken", "message": "Account already exists."},
        )
    customer = Customer(
        name=data.name,
        email=email,
        country=data.country,
        locale=data.locale,
        password_hash=security.hash_password(data.password),
    )
    session.add(customer)
    try:
        await session.commit()
    except IntegrityError:  # two simultaneous sign-ups for the same email
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "email_taken", "message": "Account already exists."},
        ) from None
    _set_cookie(response, customer)
    return customer


@router.post(
    "/login",
    response_model=AccountMe,
    dependencies=[Depends(rate_limit("account", limit=10))],
)
async def login(
    data: AccountLogin,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> Customer:
    customer = await session.scalar(
        select(Customer).where(
            Customer.email == data.email.lower(), Customer.password_hash.is_not(None)
        )
    )
    # Always run one argon2 verify so response time doesn't reveal if the email exists.
    hashed = customer.password_hash if customer and customer.password_hash else None
    ok = security.verify_password(hashed or security.DUMMY_HASH, data.password)
    if customer is None or hashed is None or not ok:
        raise HTTPException(
            status_code=401,
            detail={
                "code": "invalid_credentials",
                "message": "Invalid email or password.",
            },
        )
    _set_cookie(response, customer)
    return customer


_RESET_PATH = {"it": "/it/account/reimposta", "en": "/en/account/reset"}


@router.post(
    "/forgot",
    status_code=202,
    dependencies=[Depends(rate_limit("account_forgot", limit=5))],
)
async def forgot_password(
    data: AccountForgot, session: AsyncSession = Depends(get_session)
) -> dict[str, bool]:
    """Always 202, same body: never reveals whether the email has an account."""
    customer = await session.scalar(
        select(Customer).where(
            Customer.email == data.email.lower(), Customer.password_hash.is_not(None)
        )
    )
    if customer is not None and customer.password_hash and customer.email:
        token = security.create_reset_token(customer.id, customer.password_hash)
        path = _RESET_PATH.get(customer.locale, _RESET_PATH["en"])
        link = f"{settings.storefront_url.rstrip('/')}{path}?token={token}"
        await notify_password_reset(customer.email, customer.locale, link)
    return {"ok": True}


@router.post(
    "/reset",
    status_code=204,
    dependencies=[Depends(rate_limit("account_reset", limit=10))],
)
async def reset_password(
    data: AccountReset, session: AsyncSession = Depends(get_session)
) -> None:
    invalid = HTTPException(
        status_code=400,
        detail={
            "code": "invalid_token",
            "message": "This reset link is invalid or has expired.",
        },
    )
    try:
        payload = security.decode_token(data.token, "pwreset")
    except security.TokenError:
        raise invalid from None
    customer = await session.get(Customer, int(payload["sub"]))
    if (
        customer is None
        or not customer.password_hash
        or security.password_fingerprint(customer.password_hash) != payload.get("fp")
    ):
        raise invalid  # unknown account, or the link was already used
    customer.password_hash = security.hash_password(data.password)
    await session.commit()


@router.post("/logout", status_code=204)
async def logout(response: Response) -> None:
    response.delete_cookie(CUSTOMER_COOKIE, path="/", domain=settings.cookie_domain)


@router.get("/me", response_model=AccountMe)
async def me(customer: Customer = Depends(get_current_customer)) -> Customer:
    return customer


@router.get("/orders", response_model=AccountOrderList)
async def my_orders(
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_session),
) -> AccountOrderList:
    orders = await session.scalars(
        select(Order)
        .where(
            Order.customer_id == customer.id,
            Order.status != OrderStatus.PENDING_PAYMENT,
        )
        .options(selectinload(Order.items))
        .order_by(Order.id.desc())
    )
    return AccountOrderList(
        items=[
            AccountOrderRead(
                number=o.number,
                status=o.status.value,
                created_at=o.created_at,
                delivery_slot=o.slot_start.isoformat() if o.slot_start else None,
                total_cents=o.total_cents,
                currency=o.currency,
                items=[
                    TrackItem(name=i.name_snapshot, tier=i.tier_snapshot or "")
                    for i in o.items
                ],
            )
            for o in orders
        ]
    )


@router.get("/orders/{number}", response_model=TrackResponse)
async def my_order(
    number: str,
    customer: Customer = Depends(get_current_customer),
    session: AsyncSession = Depends(get_session),
) -> TrackResponse:
    order = await repo.get_by_number(session, number)
    if order is None or order.customer_id != customer.id:
        raise HTTPException(
            status_code=404,
            detail={"code": "order_not_found", "message": "Order not found."},
        )
    return track_response(order)
