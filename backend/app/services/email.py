"""Emails from the CRM, sent through the Zoft "SriNamo CRM emails" flow.

enqueue_email() writes one EmailOutbox row per email (the idempotency key stops a second copy),
dispatch() sends it right away after the caller's commit, and the worker retries anything still
PENDING every 2 minutes (3 attempts). With EMAIL_TEST_RECIPIENT set, every email goes to that
inbox instead, with one small line at the bottom saying who it was meant for (the subject stays as a
real email's), so testing never reaches a real guest.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import EmailOutbox

MAX_ATTEMPTS = 3
# Tests swap in an httpx.MockTransport here; production leaves it None (real HTTP).
TRANSPORT: httpx.AsyncBaseTransport | None = None
KINDS = ("booking-confirmation", "checkin-reminder", "call-alert", "reservation-alert", "booking-change", "test")
_EMAIL = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


def valid_email(value: str | None) -> str | None:
    text = (value or "").strip().lower()
    return text if _EMAIL.match(text) else None


def configured() -> bool:
    s = get_settings()
    return bool(s.ZOFT_EMAIL_WEBHOOK_URL.strip() and s.ZOFT_EMAIL_SECRET.strip())


TEST_NOTE = "<!--srinamo-test-note-->"


def with_test_note(html: str, intended: str) -> str:
    """Test mode: one quiet line at the end of the email saying who it was meant for (once, even on a resend)."""
    from html import escape

    if TEST_NOTE in html:
        html = html.split(TEST_NOTE)[0] + html.split(TEST_NOTE)[-1]
    note = (f'{TEST_NOTE}<div style="text-align:center;font-family:Arial,sans-serif;font-size:11px;color:#9a8a6a;'
            f'padding:10px 16px">Test mode: this copy came to you instead of {escape(intended)}.</div>{TEST_NOTE}')
    return html.replace("</body>", note + "</body>", 1) if "</body>" in html else html + note


async def enqueue_email(
    db: AsyncSession,
    *,
    kind: str,
    to: str | None,
    subject: str,
    html: str,
    idempotency_key: str,
    related_type: str | None = None,
    related_id: str | None = None,
    user_id: str | None = None,
) -> EmailOutbox:
    """Queue one email. A second call with the same key returns the first row instead of a copy."""
    if kind not in KINDS:
        raise ValueError(f"unknown email kind {kind}")
    existing = (await db.execute(select(EmailOutbox).where(EmailOutbox.idempotencyKey == idempotency_key))).scalar_one_or_none()
    if existing:
        return existing
    settings = get_settings()
    intended = valid_email(to)
    test_inbox = valid_email(settings.EMAIL_TEST_RECIPIENT)
    status, reason = "PENDING", None
    if not settings.EMAIL_ENABLED:
        status, reason = "SKIPPED", "Emails are off (EMAIL_ENABLED=false)"
    elif not configured():
        status, reason = "SKIPPED", "The Zoft email flow is not set up (ZOFT_EMAIL_WEBHOOK_URL / ZOFT_EMAIL_SECRET)"
    elif not intended:
        status, reason = "SKIPPED", "No valid email address"
    send_to = test_inbox or intended
    if test_inbox and intended:
        html = with_test_note(html, intended)
    row = EmailOutbox(
        kind=kind, intendedTo=intended or (to or "").strip()[:200] or None, toEmail=send_to if status == "PENDING" else None,
        subject=subject[:200], html=html, status=status, error=reason, relatedType=related_type, relatedId=related_id,
        idempotencyKey=idempotency_key, createdByUserId=user_id,
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        return (await db.execute(select(EmailOutbox).where(EmailOutbox.idempotencyKey == idempotency_key))).scalar_one()
    return row


async def send(db: AsyncSession, row: EmailOutbox, *, transport: httpx.AsyncBaseTransport | None = None) -> EmailOutbox:
    """POST one PENDING email to the Zoft flow. SENT only when Zoft answers with Gmail's message id."""
    if row.status not in ("PENDING", "FAILED") or not row.toEmail:
        return row
    settings = get_settings()
    from app.services.audit import record_audit
    reply_to = None
    try:
        from app.models import ResortProfile
        profile = await db.get(ResortProfile, "default")
        reply_to = valid_email(getattr(profile, "email", None))
    except Exception:
        reply_to = None
    row.attempts = (row.attempts or 0) + 1
    body = {
        "to": row.toEmail, "kind": row.kind, "subject": row.subject, "html": row.html,
        "replyTo": reply_to or "", "senderName": settings.EMAIL_SENDER_NAME, "idempotencyKey": row.idempotencyKey,
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0), transport=transport or TRANSPORT) as client:
            resp = await client.post(settings.ZOFT_EMAIL_WEBHOOK_URL, json=body,
                                     headers={"x-srinamo-secret": settings.ZOFT_EMAIL_SECRET})
        data = {}
        try:
            data = resp.json()
        except ValueError:
            pass
        output = ((data or {}).get("data") or {}).get("output") if isinstance(data, dict) else None
        message_id = output.get("providerMessageId") if isinstance(output, dict) else None
        if resp.is_success and message_id:
            row.status, row.error, row.providerMessageId = "SENT", None, str(message_id)
            row.sentAt = datetime.now(timezone.utc)
        else:
            row.error = f"Zoft answered {resp.status_code}: {str((data or {}).get('message') or resp.text)[:300]}"
            row.status = "FAILED" if row.attempts >= MAX_ATTEMPTS else "PENDING"
    except httpx.HTTPError as exc:
        row.error = f"Zoft did not answer: {exc.__class__.__name__}"
        row.status = "FAILED" if row.attempts >= MAX_ATTEMPTS else "PENDING"
    if row.status in ("SENT", "FAILED"):
        await record_audit(db, user_id=row.createdByUserId, action="EMAIL_" + row.status, entity="EmailOutbox", entity_id=row.id,
                           detail=f"{row.kind} to {row.intendedTo}" + (f": {row.error}" if row.status == "FAILED" else ""))
    await db.commit()
    return row


async def dispatch(db: AsyncSession, row: EmailOutbox | None) -> EmailOutbox | None:
    """Send now (after the caller committed). Never raises: the worker retries what fails."""
    if row is None or row.status != "PENDING":
        return row
    try:
        return await send(db, row)
    except Exception:
        await db.rollback()
        return row


async def process_pending(db: AsyncSession, limit: int = 25) -> int:
    rows = (await db.execute(
        select(EmailOutbox).where(EmailOutbox.status == "PENDING").order_by(EmailOutbox.createdAt).limit(limit)
    )).scalars().all()
    sent = 0
    for row in rows:
        await send(db, row)
        sent += row.status == "SENT"
    return sent
