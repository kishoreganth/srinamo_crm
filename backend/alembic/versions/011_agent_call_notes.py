"""What the Zoft AI assistant asked the CRM on each phone call.

Revision ID: 011_agent_call_notes
Revises: 010_reservation_holds
Create Date: 2026-12-19

Additive: AgentCallNote keeps, per call, the stay the assistant checked, the answer it got and the
caller's name, so a call that ends without a reservation or a saved enquiry becomes an enquiry, and
a new caller who gave their name becomes a guest.
"""
from alembic import op
import sqlalchemy as sa

revision = "011_agent_call_notes"
down_revision = "010_reservation_holds"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "AgentCallNote",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("callId", sa.String(), nullable=False),
        sa.Column("callerNumber", sa.String(), nullable=True),
        sa.Column("whatFor", sa.String(), nullable=True),
        sa.Column("checkIn", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checkOut", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dayOuting", sa.Boolean(), nullable=True),
        sa.Column("stayText", sa.String(), nullable=True),
        sa.Column("adults", sa.Integer(), nullable=True),
        sa.Column("children", sa.Integer(), nullable=True),
        sa.Column("roomType", sa.String(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("food", sa.Text(), nullable=True),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("language", sa.String(), nullable=True),
        sa.Column("existingBooking", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("guestId", sa.String(), sa.ForeignKey("Guest.id", ondelete="SET NULL"), nullable=True),
        sa.Column("enquiryId", sa.String(), sa.ForeignKey("Enquiry.id", ondelete="SET NULL"), nullable=True),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("createdAt", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updatedAt", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("AgentCallNote_callId_uidx", "AgentCallNote", ["callId"], unique=True)
    op.create_index("AgentCallNote_open_idx", "AgentCallNote", ["outcome", "createdAt"])


def downgrade() -> None:
    op.drop_index("AgentCallNote_open_idx", table_name="AgentCallNote")
    op.drop_index("AgentCallNote_callId_uidx", table_name="AgentCallNote")
    op.drop_table("AgentCallNote")
