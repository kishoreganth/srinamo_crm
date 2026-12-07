"""Admin email log: every email the CRM sent or skipped, with resend and a test send."""
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.dependencies import require_admin
from app.models import EmailOutbox
from app.services.audit import record_audit
from app.services.email import configured, dispatch, enqueue_email, valid_email

router = APIRouter(prefix="/api/emails", tags=["Emails"])


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _row(row: EmailOutbox) -> dict:
    return {
        "id": row.id, "kind": row.kind, "intendedTo": row.intendedTo, "toEmail": row.toEmail, "subject": row.subject,
        "status": row.status, "error": row.error, "attempts": row.attempts, "relatedType": row.relatedType,
        "relatedId": row.relatedId, "createdAt": _iso(row.createdAt), "sentAt": _iso(row.sentAt),
    }


@router.get("/status")
async def email_status(user=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    from app.services.email_templates import resort_info

    s = get_settings()
    resort = await resort_info(db)
    return {
        "enabled": bool(s.EMAIL_ENABLED),
        "configured": configured(),
        "testMode": bool(valid_email(s.EMAIL_TEST_RECIPIENT)),
        "callAlertsTo": valid_email(resort.get("email")),
        "senderName": s.EMAIL_SENDER_NAME,
    }


@router.get("")
async def list_emails(
    kind: Optional[str] = None,
    status: Optional[str] = None,
    relatedId: Optional[str] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=100),
    user=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(EmailOutbox).order_by(EmailOutbox.createdAt.desc())
    if kind and kind != "ALL":
        stmt = stmt.where(EmailOutbox.kind == kind)
    if status and status != "ALL":
        stmt = stmt.where(EmailOutbox.status == status)
    if relatedId:
        stmt = stmt.where(EmailOutbox.relatedId == relatedId)
    total = (await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))).scalar() or 0
    rows = (await db.execute(stmt.offset((page - 1) * limit).limit(limit))).scalars().all()
    return {"data": [_row(r) for r in rows], "total": total, "page": page, "limit": limit}


@router.get("/{id}/preview", response_class=HTMLResponse)
async def preview_email(id: str, user=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    row = await db.get(EmailOutbox, id)
    if not row:
        raise HTTPException(404, "Email not found")
    # Shown in a sandboxed iframe; the HTML is the CRM's own template with escaped values.
    return HTMLResponse(row.html, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})


@router.post("/{id}/resend")
async def resend_email(id: str, user=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Send a failed or skipped email again, as a new row (the original stays in the log)."""
    row = await db.get(EmailOutbox, id)
    if not row:
        raise HTTPException(404, "Email not found")
    if row.status not in ("FAILED", "SKIPPED"):
        raise HTTPException(400, "Only failed or skipped emails can be sent again")
    again = await enqueue_email(
        db, kind=row.kind, to=row.intendedTo, subject=row.subject.split("] ", 1)[-1] if row.subject.startswith("[TEST") else row.subject,
        html=row.html, idempotency_key=f"{row.idempotencyKey}:resend:{int(datetime.now(timezone.utc).timestamp() * 1000)}",
        related_type=row.relatedType, related_id=row.relatedId, user_id=user.id,
    )
    await record_audit(db, user_id=user.id, action="EMAIL_RESEND", entity="EmailOutbox", entity_id=again.id, detail=f"Again: {row.id}")
    await db.commit()
    again = await dispatch(db, again)
    return _row(again)


class TestBody(BaseModel):
    to: Optional[str] = None


@router.post("/test")
async def send_test(body: TestBody, user=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """A short test email: to the address given, else the resort email in Settings."""
    from app.services.email_templates import _layout, resort_info

    resort = await resort_info(db)
    to = valid_email(body.to) or valid_email(resort.get("email"))
    if not to:
        raise HTTPException(400, "Enter an email address, or set the resort email in Settings")
    html = _layout(resort, "Test email", '<p style="font-size:15px;line-height:1.6;margin:0">This is a test email from the '
                   "SriNamo CRM. If you can read this, guest and staff emails will reach you.</p>")
    row = await enqueue_email(db, kind="test", to=to, subject=f"Test email from {resort['name']}", html=html,
                              idempotency_key=f"email:test:{user.id}:{int(datetime.now(timezone.utc).timestamp() * 1000)}",
                              related_type="USER", related_id=user.id, user_id=user.id)
    await db.commit()
    row = await dispatch(db, row)
    return _row(row)
