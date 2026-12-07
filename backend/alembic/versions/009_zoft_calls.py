"""Zoft AI assistant: synced enquiries, calls, transcripts and recordings.

Revision ID: 009_zoft_calls
Revises: 008_pricing_config
Create Date: 2026-12-07

Additive:
- EnquirySource gains AI_CALL and AI_CHAT (enquiries the Zoft assistant took).
- Enquiry.foodPreference, Enquiry.zoftRecordId (unique), Enquiry.zoftCallId.
- VoiceCall: one row per Zoft call (agent version, statuses, transcript, summary, copied
  recording, and Zoft's own record kept for audits).
- VoiceCallLeg: staff call-backs and Dialer calls made from Zoft on a call, with recordings.
- SyncState: when each Zoft sync job last ran and what it found.
- SyncRun: every sync run that changed something or failed.
- EmailOutbox: every email sent through the Zoft email flow (booking confirmations,
  day-before reminders, new-call alerts), kept as the email log.

Downgrade drops the tables and columns. Postgres cannot drop enum values, so
AI_CALL and AI_CHAT stay in the type (unused) after a downgrade.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "009_zoft_calls"
down_revision = "008_pricing_config"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return table in insp.get_table_names() and column in {c["name"] for c in insp.get_columns(table)}


def _has_index(table: str, name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return table in insp.get_table_names() and name in {i["name"] for i in insp.get_indexes(table)}


def upgrade() -> None:
    op.execute("""ALTER TYPE "EnquirySource" ADD VALUE IF NOT EXISTS 'AI_CALL'""")
    op.execute("""ALTER TYPE "EnquirySource" ADD VALUE IF NOT EXISTS 'AI_CHAT'""")

    for column in (
        sa.Column("foodPreference", sa.Text(), nullable=True),
        sa.Column("zoftRecordId", sa.String(), nullable=True),
        sa.Column("zoftCallId", sa.String(), nullable=True),
    ):
        if not _has_column("Enquiry", column.name):
            op.add_column("Enquiry", column)
    if not _has_index("Enquiry", "Enquiry_zoftRecordId_uidx"):
        op.create_index("Enquiry_zoftRecordId_uidx", "Enquiry", ["zoftRecordId"], unique=True)
    if not _has_index("Enquiry", "Enquiry_zoftCallId_idx"):
        op.create_index("Enquiry_zoftCallId_idx", "Enquiry", ["zoftCallId"])

    if not _has_table("VoiceCall"):
        op.create_table(
            "VoiceCall",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("zoftCallId", sa.String(), nullable=False),
            sa.Column("ultravoxCallId", sa.String(), nullable=True),
            sa.Column("twilioCallSid", sa.String(), nullable=True),
            sa.Column("direction", sa.String(), nullable=False),
            sa.Column("agentId", sa.String(), nullable=True),
            sa.Column("agentVersionId", sa.String(), nullable=True),
            sa.Column("fromNumber", sa.String(), nullable=True),
            sa.Column("toNumber", sa.String(), nullable=True),
            sa.Column("customerName", sa.String(), nullable=True),
            sa.Column("startedAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("durationSec", sa.Integer(), nullable=True),
            sa.Column("billedSec", sa.Integer(), nullable=True),
            sa.Column("status", sa.String(), nullable=True),
            sa.Column("carrierStatus", sa.String(), nullable=True),
            sa.Column("aiStatus", sa.String(), nullable=True),
            sa.Column("telephonyProvider", sa.String(), nullable=True),
            sa.Column("handledBy", sa.String(), nullable=True),
            sa.Column("callbackCount", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("shortSummary", sa.Text(), nullable=True),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("transcript", sa.Text(), nullable=True),
            sa.Column("sentiment", sa.Text(), nullable=True),
            sa.Column("enquiryId", sa.String(), sa.ForeignKey("Enquiry.id"), nullable=True),
            sa.Column("guestId", sa.String(), sa.ForeignKey("Guest.id"), nullable=True),
            sa.Column("recordingState", sa.String(), nullable=False, server_default="PENDING"),
            sa.Column("recordingFilename", sa.String(), nullable=True),
            sa.Column("recordingMime", sa.String(), nullable=True),
            sa.Column("recordingBytes", sa.Integer(), nullable=True),
            sa.Column("recordingAttempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("recordingError", sa.Text(), nullable=True),
            sa.Column("zoftUpdatedAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("zoftRecord", JSONB(), nullable=True),
            sa.Column("createdAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updatedAt", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("VoiceCall_zoftCallId_uidx", "VoiceCall", ["zoftCallId"], unique=True)
        op.create_index("VoiceCall_ultravoxCallId_idx", "VoiceCall", ["ultravoxCallId"])
        op.create_index("VoiceCall_twilioCallSid_idx", "VoiceCall", ["twilioCallSid"])
        op.create_index("VoiceCall_startedAt_idx", "VoiceCall", ["startedAt"])
        op.create_index("VoiceCall_enquiryId_idx", "VoiceCall", ["enquiryId"])
        op.create_index("VoiceCall_guestId_idx", "VoiceCall", ["guestId"])
        op.create_index("VoiceCall_fromNumber_idx", "VoiceCall", ["fromNumber"])
        op.create_index("VoiceCall_recordingState_idx", "VoiceCall", ["recordingState"])
        op.create_index("VoiceCall_agentId_idx", "VoiceCall", ["agentId"])

    if not _has_table("VoiceCallLeg"):
        op.create_table(
            "VoiceCallLeg",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("zoftLegId", sa.String(), nullable=False),
            sa.Column("callId", sa.String(), sa.ForeignKey("VoiceCall.id"), nullable=False),
            sa.Column("kind", sa.String(), nullable=True),
            sa.Column("provider", sa.String(), nullable=True),
            sa.Column("staffName", sa.String(), nullable=True),
            sa.Column("fromNumber", sa.String(), nullable=True),
            sa.Column("toNumber", sa.String(), nullable=True),
            sa.Column("status", sa.String(), nullable=True),
            sa.Column("startedAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("answeredAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("endedAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("durationSec", sa.Integer(), nullable=True),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("shortSummary", sa.Text(), nullable=True),
            sa.Column("transcript", JSONB(), nullable=True),
            sa.Column("recordingUrl", sa.String(), nullable=True),
            sa.Column("recordingState", sa.String(), nullable=False, server_default="NONE"),
            sa.Column("recordingFilename", sa.String(), nullable=True),
            sa.Column("recordingMime", sa.String(), nullable=True),
            sa.Column("recordingBytes", sa.Integer(), nullable=True),
            sa.Column("recordingAttempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("recordingError", sa.Text(), nullable=True),
            sa.Column("createdAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updatedAt", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("VoiceCallLeg_zoftLegId_uidx", "VoiceCallLeg", ["zoftLegId"], unique=True)
        op.create_index("VoiceCallLeg_callId_idx", "VoiceCallLeg", ["callId"])
        op.create_index("VoiceCallLeg_recordingState_idx", "VoiceCallLeg", ["recordingState"])

    if not _has_table("SyncState"):
        op.create_table(
            "SyncState",
            sa.Column("name", sa.String(), primary_key=True),
            sa.Column("lastRunAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("lastSuccessAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("lastError", sa.Text(), nullable=True),
            sa.Column("lastResult", JSONB(), nullable=True),
            sa.Column("updatedAt", sa.DateTime(timezone=True), nullable=True),
        )

    if not _has_table("SyncRun"):
        op.create_table(
            "SyncRun",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("job", sa.String(), nullable=False),
            sa.Column("startedAt", sa.DateTime(timezone=True), nullable=False),
            sa.Column("finishedAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("triggeredByUserId", sa.String(), sa.ForeignKey("User.id"), nullable=True),
            sa.Column("result", JSONB(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
        )
        op.create_index("SyncRun_startedAt_idx", "SyncRun", ["startedAt"])
        op.create_index("SyncRun_job_idx", "SyncRun", ["job"])

    if not _has_table("EmailOutbox"):
        op.create_table(
            "EmailOutbox",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("intendedTo", sa.String(), nullable=True),
            sa.Column("toEmail", sa.String(), nullable=True),
            sa.Column("subject", sa.String(), nullable=False),
            sa.Column("html", sa.Text(), nullable=False),
            sa.Column("status", sa.String(), nullable=False, server_default="PENDING"),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("providerMessageId", sa.String(), nullable=True),
            sa.Column("relatedType", sa.String(), nullable=True),
            sa.Column("relatedId", sa.String(), nullable=True),
            sa.Column("idempotencyKey", sa.String(), nullable=False),
            sa.Column("createdByUserId", sa.String(), sa.ForeignKey("User.id"), nullable=True),
            sa.Column("sentAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("createdAt", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updatedAt", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("EmailOutbox_idempotencyKey_uidx", "EmailOutbox", ["idempotencyKey"], unique=True)
        op.create_index("EmailOutbox_status_idx", "EmailOutbox", ["status"])
        op.create_index("EmailOutbox_related_idx", "EmailOutbox", ["relatedType", "relatedId"])
        op.create_index("EmailOutbox_createdAt_idx", "EmailOutbox", ["createdAt"])


def downgrade() -> None:
    if _has_table("EmailOutbox"):
        op.drop_table("EmailOutbox")
    if _has_table("SyncRun"):
        op.drop_table("SyncRun")
    if _has_table("SyncState"):
        op.drop_table("SyncState")
    if _has_table("VoiceCallLeg"):
        op.drop_table("VoiceCallLeg")
    if _has_table("VoiceCall"):
        op.drop_table("VoiceCall")
    for name in ("Enquiry_zoftCallId_idx", "Enquiry_zoftRecordId_uidx"):
        if _has_index("Enquiry", name):
            op.drop_index(name, table_name="Enquiry")
    for column in ("zoftCallId", "zoftRecordId", "foodPreference"):
        if _has_column("Enquiry", column):
            op.drop_column("Enquiry", column)
