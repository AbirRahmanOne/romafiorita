"""customer accounts: password_hash + unique account email

Revision ID: b7c2d4e8f1a3
Revises: a1f0c3d9b7e2
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7c2d4e8f1a3"
down_revision: str | None = "a1f0c3d9b7e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("customers", sa.Column("password_hash", sa.String(length=255), nullable=True))
    op.create_index(
        "uq_customers_account_email",
        "customers",
        ["email"],
        unique=True,
        postgresql_where=sa.text("password_hash IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_customers_account_email", table_name="customers")
    op.drop_column("customers", "password_hash")
