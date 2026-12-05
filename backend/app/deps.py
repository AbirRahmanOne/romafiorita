"""Request-level auth dependencies: current staff, role guards, CSRF."""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.db import get_session
from app.models import Customer, Staff, StaffRole

ACCESS_COOKIE = "rf_access"
REFRESH_COOKIE = "rf_refresh"
CSRF_COOKIE = "rf_csrf"
CUSTOMER_COOKIE = "rf_customer"
CSRF_HEADER = "x-csrf-token"


def _unauthorized(message: str = "Not authenticated.") -> HTTPException:
    return HTTPException(
        status_code=401,
        detail={"code": "not_authenticated", "message": message},
    )


async def get_current_staff(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Staff:
    token = request.cookies.get(ACCESS_COOKIE)
    if not token:
        raise _unauthorized()
    try:
        payload = security.decode_token(token, "access")
    except security.TokenError as exc:
        raise _unauthorized("Invalid or expired session.") from exc
    staff = await session.get(Staff, int(payload["sub"]))
    if staff is None or not staff.is_active:
        raise _unauthorized("Account not found or disabled.")
    return staff


async def get_optional_customer(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Customer | None:
    """The signed-in storefront customer, or None for guests / bad tokens."""
    token = request.cookies.get(CUSTOMER_COOKIE)
    if not token:
        return None
    try:
        payload = security.decode_token(token, "customer")
    except security.TokenError:
        return None
    customer = await session.get(Customer, int(payload["sub"]))
    return customer if customer and customer.password_hash else None


async def get_current_customer(
    customer: Customer | None = Depends(get_optional_customer),
) -> Customer:
    if customer is None:
        raise _unauthorized()
    return customer


def require_roles(
    *roles: StaffRole,
) -> Callable[[Staff], Awaitable[Staff]]:
    """Dependency factory: allow only the given roles."""

    async def guard(staff: Staff = Depends(get_current_staff)) -> Staff:
        if staff.role not in roles:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "forbidden",
                    "message": "Insufficient role for this action.",
                },
            )
        return staff

    return guard


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "anon"


def rate_limit(
    name: str, *, limit: int, window_seconds: int = 60
) -> Callable[[Request], Awaitable[None]]:
    """Dependency factory: throttle by client IP. No-op if no limiter is
    configured on app.state (e.g. tests without the lifespan)."""

    async def guard(request: Request) -> None:
        limiter = getattr(request.app.state, "rate_limiter", None)
        if limiter is None:
            return
        key = f"{name}:{_client_ip(request)}"
        if not await limiter.allow(key, limit, window_seconds):
            raise HTTPException(
                status_code=429,
                detail={
                    "code": "rate_limited",
                    "message": "Too many requests. Please slow down.",
                },
            )

    return guard


async def csrf_protect(request: Request) -> None:
    """Double-submit cookie check for cookie-authenticated mutations."""
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get(CSRF_HEADER)
    if not cookie or not header or not secrets.compare_digest(cookie, header):
        raise HTTPException(
            status_code=403,
            detail={"code": "csrf_failed", "message": "Missing or invalid CSRF token."},
        )
