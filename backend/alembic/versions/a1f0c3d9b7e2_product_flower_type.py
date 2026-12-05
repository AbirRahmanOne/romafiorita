"""product flower_type

Revision ID: a1f0c3d9b7e2
Revises: 158dda226653
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1f0c3d9b7e2"
down_revision: str | None = "158dda226653"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("products", sa.Column("flower_type", sa.String(length=64), nullable=True))
    op.create_index(op.f("ix_products_flower_type"), "products", ["flower_type"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_products_flower_type"), table_name="products")
    op.drop_column("products", "flower_type")
