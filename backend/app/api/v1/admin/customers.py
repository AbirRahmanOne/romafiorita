"""Admin: customer directory (guests and registered accounts, grouped by email)."""

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import require_roles
from app.models import Customer, Order, OrderStatus, StaffRole
from app.schemas import AdminCustomer, AdminCustomerList

router = APIRouter(prefix="/v1/admin/customers", tags=["admin-customers"])

_can = Depends(require_roles(StaffRole.OWNER, StaffRole.MANAGER))
_NOT_SALES = (
    OrderStatus.PENDING_PAYMENT,
    OrderStatus.DECLINED,
    OrderStatus.CANCELLED,
    OrderStatus.REFUNDED,
)


@router.get("", response_model=AdminCustomerList, dependencies=[_can])
async def list_customers(
    q: str | None = None, session: AsyncSession = Depends(get_session)
) -> AdminCustomerList:
    # One row per person: guest checkouts make a Customer per order, so group by email.
    # ponytail: in-Python grouping; move to SQL GROUP BY when the shop outgrows it.
    people: dict[str, AdminCustomer] = {}
    for c in await session.scalars(select(Customer).order_by(Customer.id)):
        key = (c.email or f"id:{c.id}").lower()
        p = people.get(key)
        if p is None:
            p = people[key] = AdminCustomer(
                name=c.name,
                email=c.email,
                phone=c.phone,
                country=c.country,
                locale=c.locale,
                has_account=False,
                orders=0,
                spent_cents=0,
                last_order_at=None,
                joined_at=c.created_at,
            )
        p.has_account = p.has_account or c.password_hash is not None
        p.name, p.phone, p.country = (
            c.name or p.name,
            c.phone or p.phone,
            c.country or p.country,
        )
        p.joined_at = min(p.joined_at, c.created_at)
    rows = await session.execute(
        select(
            Customer.email,
            Customer.id,
            func.count(Order.id),
            func.coalesce(func.sum(Order.total_cents), 0),
            func.max(Order.created_at),
        )
        .join(Order, Order.customer_id == Customer.id)
        .where(Order.status.not_in(_NOT_SALES))
        .group_by(Customer.id, Customer.email)
    )
    for email, cid, n, spent, last in rows:
        p = people.get((email or f"id:{cid}").lower())
        if p is None:
            continue
        p.orders += n
        p.spent_cents += int(spent)
        if last and (p.last_order_at is None or last > p.last_order_at):
            p.last_order_at = last
    items = sorted(
        people.values(),
        key=lambda p: (p.last_order_at or p.joined_at).timestamp(),
        reverse=True,
    )
    if q:
        needle = q.lower()
        items = [
            p
            for p in items
            if needle in (p.name or "").lower() or needle in (p.email or "").lower()
        ]
    return AdminCustomerList(
        items=items, total=len(items), accounts=sum(p.has_account for p in items)
    )
