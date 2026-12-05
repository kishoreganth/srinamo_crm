"""Pricing configuration and charge links.

Revision ID: 008_pricing_config
Revises: 007_preferred_language
Create Date: 2026-12-05

Additive:
- FolioItem.refType / refId: which order, activity, package or add-on made the line,
  so cancelling that order or activity voids its own charge.
- Amenity.duration (e.g. "3 hours") and Amenity.stockPerDay (40 extra beds).
- ResortProfile.childFreeAge (children below it are free; default 5).

Data: the owner priced extra bedding at Rs 50 per bed per day with 40 beds in stock.
That row is updated only while it still has the old seed price of 0, so an admin's
own price is never overwritten. Downgrade drops the columns and leaves the data.
"""
from alembic import op
import sqlalchemy as sa

revision = "008_pricing_config"
down_revision = "007_preferred_language"
branch_labels = None
depends_on = None

COLUMNS = [
    ("FolioItem", sa.Column("refType", sa.String(), nullable=True)),
    ("FolioItem", sa.Column("refId", sa.String(), nullable=True)),
    ("Amenity", sa.Column("duration", sa.String(), nullable=True)),
    ("Amenity", sa.Column("stockPerDay", sa.Integer(), nullable=True)),
    ("ResortProfile", sa.Column("childFreeAge", sa.Integer(), nullable=False, server_default="5")),
]


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if table not in insp.get_table_names():
        return False
    return column in {c["name"] for c in insp.get_columns(table)}


def _has_index(table: str, name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return name in {i["name"] for i in insp.get_indexes(table)}


def upgrade() -> None:
    for table, column in COLUMNS:
        if not _has_column(table, column.name):
            op.add_column(table, column)
    if not _has_index("FolioItem", "FolioItem_refId_idx"):
        op.create_index("FolioItem_refId_idx", "FolioItem", ["refId"])
    op.execute(
        """
        UPDATE "Amenity"
        SET price = 50, "chargeType" = 'PER_DAY', "stockPerDay" = 40
        WHERE name = 'Extra bedding' AND price = 0
        """
    )
    op.execute(
        """
        UPDATE "Amenity" SET duration = CASE name
            WHEN 'Auditorium' THEN '3 hours'
            WHEN 'Cricket turf before 5pm' THEN '2 hours'
            WHEN 'Cricket turf from 5pm' THEN '2 hours'
            WHEN 'Steam bath' THEN '15 minutes'
        END
        WHERE duration IS NULL AND name IN ('Auditorium', 'Cricket turf before 5pm', 'Cricket turf from 5pm', 'Steam bath')
        """
    )


def downgrade() -> None:
    if _has_index("FolioItem", "FolioItem_refId_idx"):
        op.drop_index("FolioItem_refId_idx", table_name="FolioItem")
    for table, column in reversed(COLUMNS):
        if _has_column(table, column.name):
            op.drop_column(table, column.name)
