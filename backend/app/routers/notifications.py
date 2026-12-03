from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import require_admin
from app.serialize import row_to_dict
from app.services.outbox import dispatch_after_commit, enqueue_message

router = APIRouter(prefix="/api/notifications", tags=["Notifications"])


@router.post("/test-whatsapp")
async def test_whatsapp(
    phone: str = Query(..., min_length=10),
    language: str = Query("en"),
    user=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Send a sample booking confirmation through the same outbox path as a real one.

    It respects WHATSAPP_ENABLED and gets an outbox row, so the result says
    what really happened: SENT (Meta accepted it), SKIPPED (WhatsApp is off),
    or PENDING/FAILED with the error.
    """
    msg = await enqueue_message(
        db,
        template_key="booking-confirmed",
        to_phone=phone,
        values={
            "guestName": "Test",
            "bookingCode": "SNF-TEST",
            "checkInText": "Mon, 01 Jan 2027",
            "checkOutText": "Tue, 02 Jan 2027",
            "roomNumber": "TEST",
            "totalText": "₹1",
            "mapUrl": "https://example.com",
        },
        language=language,
        related_type="TEST",
        related_id=user.id,
        user_id=user.id,
        force=True,
    )
    await db.commit()
    msg = await dispatch_after_commit(db, msg)
    status = msg.status.value if hasattr(msg.status, "value") else str(msg.status)
    errors = {
        "SKIPPED": "Not sent: WhatsApp is off (WHATSAPP_ENABLED=false)",
        "PENDING": f"Not sent yet: {msg.error or 'n8n did not answer'}. The worker will retry.",
        "FAILED": f"Failed: {msg.error or 'unknown error'}",
    }
    return {
        "success": status == "SENT",
        "status": status,
        "error": errors.get(status),
        "message": row_to_dict(msg),
    }
