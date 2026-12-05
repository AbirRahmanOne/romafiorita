"""delivery areas + shift/midnight delivery (replaces slots, windows, exact times)

- new ``delivery_areas`` (seeded with the client's 14 Rome areas, no CAPs yet);
- ``deliverytype`` becomes STANDARD | EXACT_MIDNIGHT. Old orders map
  ROME_EXACT → EXACT_MIDNIGHT, everything else → STANDARD; the original value is
  kept in ``orders.legacy_delivery_type`` so the downgrade restores it exactly;
- orders gain area (FK + name snapshot) and shift;
- ``slot_capacity`` counts per (date, shift);
- drops the never-read ``delivery_zones`` / ``time_slot_rules`` tables.

Revision ID: d4f6b8c0e2a4
Revises: c3e5a7b9d1f2
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4f6b8c0e2a4"
down_revision: str | None = "c3e5a7b9d1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TYPES = ("ROME_SAME_DAY", "ROME_WINDOW", "ROME_EXACT", "NATIONAL_COURIER")
NEW_TYPES = ("STANDARD", "EXACT_MIDNIGHT")

# (slug, IT, EN) — client-supplied list; order = display order.
AREAS = [
    ("eur", "EUR", "EUR"),
    ("garbatella", "Garbatella", "Garbatella"),
    ("tomba-di-nerone", "Tomba di Nerone", "Tomba di Nerone"),
    ("tor-di-quinto", "Tor di Quinto", "Tor di Quinto"),
    ("parioli", "Parioli", "Parioli"),
    ("fidene", "Fidene", "Fidene"),
    ("settebagni", "Settebagni", "Settebagni"),
    ("bufalotta", "Bufalotta", "Bufalotta"),
    ("san-basilio", "San Basilio", "San Basilio"),
    ("casal-monastero", "Casal Monastero", "Casal Monastero"),
    ("settecamini", "Settecamini", "Settecamini"),
    ("tor-sapienza", "Tor Sapienza", "Tor Sapienza"),
    ("cinecitta", "Cinecittà", "Cinecittà"),
    ("portuense", "Portuense", "Portuense"),
]


def _timestamps() -> list[sa.Column]:  # type: ignore[type-arg]
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"

    areas = op.create_table(
        "delivery_areas",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("name_it", sa.String(128), nullable=False),
        sa.Column("name_en", sa.String(128), nullable=False),
        sa.Column(
            "active", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("postcodes", sa.JSON(), server_default="[]", nullable=False),
        *_timestamps(),
    )
    op.create_index("ix_delivery_areas_slug", "delivery_areas", ["slug"], unique=True)
    op.bulk_insert(
        areas,
        [
            {
                "slug": s,
                "name_it": it,
                "name_en": en,
                "sort_order": i * 10,
                "postcodes": [],
            }
            for i, (s, it, en) in enumerate(AREAS)
        ],
    )

    # Dead config tables (never read) — they also pin the old enum type.
    op.drop_table("time_slot_rules")
    op.drop_index("ix_delivery_zones_cap_prefix", table_name="delivery_zones")
    op.drop_table("delivery_zones")

    op.add_column("orders", sa.Column("legacy_delivery_type", sa.String(32)))
    op.add_column("orders", sa.Column("delivery_shift", sa.String(16)))
    op.add_column("orders", sa.Column("delivery_area_name", sa.String(128)))
    with op.batch_alter_table("orders") as b:
        b.add_column(sa.Column("delivery_area_id", sa.Integer()))
        b.create_foreign_key(
            "fk_orders_delivery_area_id",
            "delivery_areas",
            ["delivery_area_id"],
            ["id"],
            ondelete="SET NULL",
        )

    op.execute(
        "UPDATE orders SET legacy_delivery_type = CAST(delivery_type AS VARCHAR)"
    )
    new_value = "CASE CAST(delivery_type AS VARCHAR) WHEN 'ROME_EXACT' THEN 'EXACT_MIDNIGHT' ELSE 'STANDARD' END"
    if pg:
        op.execute("ALTER TYPE deliverytype RENAME TO deliverytype_old")
        op.execute(f"CREATE TYPE deliverytype AS ENUM {NEW_TYPES}")
        op.execute(
            f"ALTER TABLE orders ALTER COLUMN delivery_type TYPE deliverytype USING ({new_value})::deliverytype"
        )
        op.execute("DROP TYPE deliverytype_old")
    else:  # SQLite stores the enum as VARCHAR
        op.execute(f"UPDATE orders SET delivery_type = {new_value}")

    # Shift (MORNING/EVENING) and night (MIDNIGHT) bookings by Rome date: shift
    # start times are editable, so the counter is keyed by name, not time.
    with op.batch_alter_table("slot_capacity") as b:
        b.drop_constraint("uq_slot", type_="unique")
        b.add_column(sa.Column("shift", sa.String(16)))
        b.alter_column(
            "slot_start", existing_type=sa.DateTime(timezone=True), nullable=True
        )
        b.create_unique_constraint("uq_slot_shift", ["slot_date", "shift"])


def downgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"

    op.execute("DELETE FROM slot_capacity WHERE shift IS NOT NULL")
    with op.batch_alter_table("slot_capacity") as b:
        b.drop_constraint("uq_slot_shift", type_="unique")
        b.drop_column("shift")
        b.alter_column(
            "slot_start", existing_type=sa.DateTime(timezone=True), nullable=False
        )
        b.create_unique_constraint("uq_slot", ["slot_date", "slot_start"])

    old_value = (
        "COALESCE(legacy_delivery_type, CASE CAST(delivery_type AS VARCHAR) "
        "WHEN 'EXACT_MIDNIGHT' THEN 'ROME_EXACT' ELSE 'ROME_SAME_DAY' END)"
    )
    if pg:
        op.execute("ALTER TYPE deliverytype RENAME TO deliverytype_new")
        op.execute(f"CREATE TYPE deliverytype AS ENUM {OLD_TYPES}")
        op.execute(
            f"ALTER TABLE orders ALTER COLUMN delivery_type TYPE deliverytype USING ({old_value})::deliverytype"
        )
        op.execute("DROP TYPE deliverytype_new")
    else:
        op.execute(f"UPDATE orders SET delivery_type = {old_value}")

    with op.batch_alter_table("orders") as b:
        b.drop_constraint("fk_orders_delivery_area_id", type_="foreignkey")
        b.drop_column("delivery_area_id")
    op.drop_column("orders", "delivery_area_name")
    op.drop_column("orders", "delivery_shift")
    op.drop_column("orders", "legacy_delivery_type")

    old_enum = sa.Enum(*OLD_TYPES, name="deliverytype", create_type=False)
    op.create_table(
        "delivery_zones",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("cap_prefix", sa.String(5), nullable=False),
        sa.Column("delivery_type", old_enum, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        *_timestamps(),
    )
    op.create_index("ix_delivery_zones_cap_prefix", "delivery_zones", ["cap_prefix"])
    op.create_table(
        "time_slot_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("delivery_type", old_enum, nullable=False),
        sa.Column("step_minutes", sa.Integer(), nullable=False),
        sa.Column("capacity_per_rider", sa.Integer(), nullable=False),
        sa.Column("cutoff_time", sa.Time()),
        sa.Column("exact_min_notice_minutes", sa.Integer(), nullable=False),
        sa.Column("window_fee_cents", sa.Integer(), nullable=False),
        sa.Column("exact_fee_cents", sa.Integer(), nullable=False),
        *_timestamps(),
    )

    op.drop_index("ix_delivery_areas_slug", table_name="delivery_areas")
    op.drop_table("delivery_areas")
