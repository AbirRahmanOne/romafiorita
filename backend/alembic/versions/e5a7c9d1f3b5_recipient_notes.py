"""recipient delivery notes (buzzer name, floor, apartment, instructions)

Revision ID: e5a7c9d1f3b5
Revises: d4f6b8c0e2a4
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5a7c9d1f3b5"
down_revision: str | None = "d4f6b8c0e2a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("recipients", sa.Column("notes", sa.String(500), nullable=True))


def downgrade() -> None:
    op.drop_column("recipients", "notes")
