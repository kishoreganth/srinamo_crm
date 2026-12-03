"""WhatsApp language per guest and per lead ('en' or 'ta').

Revision ID: 007_preferred_language
Revises: 006_resort_profile
Create Date: 2026-12-03

Additive. Existing rows get 'en'. Downgrade drops the two columns.
"""
from alembic import op
import sqlalchemy as sa

revision = "007_preferred_language"
down_revision = "006_resort_profile"
branch_labels = None
depends_on = None

TABLES = ("Guest", "Lead")


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if table not in insp.get_table_names():
        return False
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    for table in TABLES:
        if not _has_column(table, "preferredLanguage"):
            op.add_column(table, sa.Column("preferredLanguage", sa.String(), nullable=False, server_default="en"))


def downgrade() -> None:
    for table in TABLES:
        if _has_column(table, "preferredLanguage"):
            op.drop_column(table, "preferredLanguage")
