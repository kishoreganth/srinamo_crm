"""Unpaid reservation holds taken by the Zoft AI assistant.

Revision ID: 010_reservation_holds
Revises: 009_zoft_calls
Create Date: 2026-12-08

Additive: InventoryBlock.enquiryId links a HOLD block to the enquiry it was made for, so the
enquiry page can show and release it, and converting the enquiry to a booking can replace it.
"""
from alembic import op
import sqlalchemy as sa

revision = "010_reservation_holds"
down_revision = "009_zoft_calls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("InventoryBlock", sa.Column("enquiryId", sa.String(), sa.ForeignKey("Enquiry.id", ondelete="SET NULL"), nullable=True))
    op.create_index("InventoryBlock_enquiryId_idx", "InventoryBlock", ["enquiryId"])


def downgrade() -> None:
    op.drop_index("InventoryBlock_enquiryId_idx", table_name="InventoryBlock")
    op.drop_column("InventoryBlock", "enquiryId")
