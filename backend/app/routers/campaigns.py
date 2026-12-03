"""Admin WhatsApp campaigns. The backend picks the audience, so consent and DND
are applied in one place; n8n receives one message per guest (template 'promo').

Rows are queued as PENDING and sent by the worker (process_pending_outbox, every
5 minutes), so a large list does not hold the request open.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.dependencies import require_admin
from app.models import Guest
from app.services.outbox import enqueue_message
from app.services.phone import normalize_phone
from app.services.templates import language_of
from app.validation import RequiredText

router = APIRouter(prefix="/api/campaigns", tags=["Campaigns"])


class PromoBody(BaseModel):
    title: RequiredText
    offer: RequiredText
    validFrom: date
    validTo: date
    dryRun: bool = True


def _valid_text(start: date, end: date) -> str:
    return f"{start.strftime('%d %b %Y')} to {end.strftime('%d %b %Y')}"


@router.post("/promo")
async def send_promo(body: PromoBody, user=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    if body.validTo < body.validFrom:
        raise HTTPException(400, "The offer ends before it starts")
    guests = (
        await db.execute(
            select(Guest).where(
                Guest.deletedAt.is_(None),
                Guest.whatsappConsent == True,  # noqa: E712
                Guest.dnd == False,  # noqa: E712
            )
        )
    ).scalars().all()
    eligible = [g for g in guests if normalize_phone(g.phone)]
    if body.dryRun:
        return {"dryRun": True, "recipients": len(eligible), "whatsappEnabled": get_settings().WHATSAPP_ENABLED}
    queued = 0
    for guest in eligible:
        await enqueue_message(
            db,
            template_key="promo",
            to_phone=guest.phone,
            values={
                "guestName": guest.firstName,
                "title": body.title,
                "offer": body.offer,
                "validText": _valid_text(body.validFrom, body.validTo),
            },
            language=language_of(guest),
            related_type="GUEST",
            related_id=guest.id,
            user_id=user.id,
        )
        queued += 1
    await db.commit()
    return {"dryRun": False, "recipients": queued, "whatsappEnabled": get_settings().WHATSAPP_ENABLED}
