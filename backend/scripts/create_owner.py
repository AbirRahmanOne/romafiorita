"""Create the first OWNER so someone can sign in to the admin and add other staff.

Staff can only be created by an OWNER, so a fresh database needs this once.
Runs in Render's preDeployCommand and is a no-op when:
  - BOOTSTRAP_OWNER_EMAIL / BOOTSTRAP_OWNER_PASSWORD are not set, or
  - an active OWNER already exists.

    BOOTSTRAP_OWNER_EMAIL=you@romafiorita.com BOOTSTRAP_OWNER_PASSWORD=... \
        python -m scripts.create_owner

After the first deploy, remove BOOTSTRAP_OWNER_PASSWORD from the Render env.
"""

import asyncio
import os
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.db import dispose_engine, get_sessionmaker
from app.models import Staff, StaffRole


async def ensure_owner(
    session: AsyncSession, email: str, password: str, name: str = "Owner"
) -> bool:
    """Create an OWNER unless an active one exists. True if one was created."""
    exists = await session.scalar(
        select(Staff.id).where(Staff.role == StaffRole.OWNER, Staff.is_active.is_(True))
    )
    if exists is not None:
        return False
    if len(password) < 8:
        raise ValueError("BOOTSTRAP_OWNER_PASSWORD must be at least 8 characters.")
    email = email.strip().lower()  # login looks emails up lower-cased
    staff = await session.scalar(select(Staff).where(Staff.email == email))
    if staff is None:
        staff = Staff(email=email, name=name)
        session.add(staff)
    staff.role = StaffRole.OWNER
    staff.is_active = True
    staff.hashed_password = hash_password(password)
    await session.commit()
    return True


async def main() -> int:
    email = os.environ.get("BOOTSTRAP_OWNER_EMAIL", "")
    password = os.environ.get("BOOTSTRAP_OWNER_PASSWORD", "")
    if not email or not password:
        print("create_owner: BOOTSTRAP_OWNER_EMAIL/PASSWORD not set; skipping.")
        return 0
    name = os.environ.get("BOOTSTRAP_OWNER_NAME", "Owner")
    try:
        async with get_sessionmaker()() as session:
            created = await ensure_owner(session, email, password, name)
    except ValueError as exc:
        print(f"create_owner: {exc}", file=sys.stderr)
        return 1
    finally:
        await dispose_engine()
    print("create_owner: owner created." if created else "create_owner: owner exists.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
