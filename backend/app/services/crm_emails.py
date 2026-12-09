"""When the CRM emails: booking confirmations (on booking), day-before reminders (worker, 09:00 and
17:00 IST) and new-call alerts to the resort (after each Zoft sync). Email trouble never breaks the
action that triggered it: failures are logged on the EmailOutbox row and retried by the worker."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Booking, EmailOutbox, Enquiry, VoiceCall
from app.services.email import dispatch, enqueue_email

CALL_ALERT_LOOKBACK = timedelta(hours=6)   # never alert for old calls the first sync brings in
CALL_ALERT_WAIT = timedelta(minutes=1)     # the enquiry is pushed to the CRM as it is saved; the 2-minute pull is the backup


async def queue_booking_email(db: AsyncSession, booking_id: str, kind: str, *, user_id: str | None = None,
                              force: bool = False) -> EmailOutbox | None:
    """Queue and send the booking confirmation or check-in reminder for one booking."""
    from app.services.email_templates import booking_confirmation, booking_context, checkin_reminder, resort_info

    ctx = await booking_context(db, booking_id)
    if not ctx:
        return None
    resort = await resort_info(db)
    subject, html = (booking_confirmation if kind == "booking-confirmation" else checkin_reminder)(ctx, resort)
    key = f"email:{kind}:{booking_id}"
    if force:
        key += f":{int(datetime.now(timezone.utc).timestamp() * 1000)}"
    row = await enqueue_email(db, kind=kind, to=ctx["email"], subject=subject, html=html, idempotency_key=key,
                              related_type="BOOKING", related_id=booking_id, user_id=user_id)
    await db.commit()
    return await dispatch(db, row)


async def queue_checkin_reminders(db: AsyncSession, today=None) -> int:
    """Reminders for confirmed stays that start tomorrow (resort calendar day). Safe to run twice a day."""
    from app.services.templates import IST

    today = today or datetime.now(IST).date()
    tomorrow = today + timedelta(days=1)
    # A wide window, then the exact calendar day in IST (stay dates are midnight of their day).
    around = datetime.combine(tomorrow, time.min, tzinfo=timezone.utc)
    rows = (await db.execute(select(Booking.id, Booking.checkIn).where(
        Booking.status == "CONFIRMED", Booking.deletedAt.is_(None),
        Booking.checkIn >= around - timedelta(days=1), Booking.checkIn < around + timedelta(days=2),
    ))).all()
    queued = 0
    for booking_id, check_in in rows:
        if check_in.astimezone(IST).date() != tomorrow:
            continue
        already = (await db.execute(select(EmailOutbox.id).where(
            EmailOutbox.idempotencyKey == f"email:checkin-reminder:{booking_id}"))).scalar_one_or_none()
        if already:
            continue  # the 09:00 run sent it; the 17:00 run only catches late bookings
        row = await queue_booking_email(db, booking_id, "checkin-reminder")
        queued += row is not None
    return queued


async def queue_call_alerts(db: AsyncSession) -> int:
    """Email the resort about each call that just ended (once per call), so staff can call back."""
    from app.services.email_templates import call_alert, resort_info
    from app.services.reservations import hold_summary, holds_for
    from app.services.zoft_sync import call_ended

    settings = get_settings()
    now = datetime.now(timezone.utc)
    stmt = select(VoiceCall).where(VoiceCall.startedAt >= now - CALL_ALERT_LOOKBACK, VoiceCall.direction != "outbound")
    if not settings.ZOFT_SYNC_TEST_CALLS:
        stmt = stmt.where(VoiceCall.direction != "playground")
    calls = (await db.execute(stmt)).scalars().all()
    if not calls:
        return 0
    keys = {f"email:call-alert:{c.id}": c for c in calls}
    done = set((await db.execute(select(EmailOutbox.idempotencyKey).where(EmailOutbox.idempotencyKey.in_(list(keys))))).scalars())
    resort = await resort_info(db)
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    queued: list[EmailOutbox] = []
    for key, call in keys.items():
        if key in done or not call_ended(call, now):
            continue
        enquiry = await db.get(Enquiry, call.enquiryId) if call.enquiryId else None
        touched = call.zoftUpdatedAt or call.startedAt
        if not enquiry and touched and now - touched < CALL_ALERT_WAIT:
            continue  # the enquiry saved on this call may still be on its way
        links = {"call": f"{base}/calls/{call.id}", "enquiry": f"{base}/enquiries/{enquiry.id}" if enquiry else None}
        hold = hold_summary((await holds_for(db, [enquiry.id])).get(enquiry.id, [])) if enquiry else None
        subject, html = call_alert(call, enquiry, resort, links, hold)
        queued.append(await enqueue_email(db, kind="call-alert", to=resort.get("email"), subject=subject, html=html,
                                          idempotency_key=key, related_type="VoiceCall", related_id=call.id))
    await db.commit()
    for row in queued:
        await dispatch(db, row)
    return len(queued)


async def queue_reservation_alert(db: AsyncSession, enquiry_id: str) -> EmailOutbox | None:
    """Email the resort the moment the AI assistant holds rooms for a caller. One email per
    reservation; a change of dates or party on the same call sends a fresh one."""
    from app.services.email_templates import reservation_alert, resort_info
    from app.services.reservations import hold_summary, holds_for

    enquiry = await db.get(Enquiry, enquiry_id)
    hold = hold_summary((await holds_for(db, [enquiry_id])).get(enquiry_id, [])) if enquiry else None
    if not enquiry or not hold:
        return None
    resort = await resort_info(db)
    base = get_settings().PUBLIC_BASE_URL.rstrip("/")
    subject, html = reservation_alert(enquiry, hold, resort, {"enquiry": f"{base}/enquiries/{enquiry.id}"})
    day = enquiry.preferredCheckIn.date().isoformat() if enquiry.preferredCheckIn else "-"
    key = f"email:reservation:{enquiry.id}:{day}:{enquiry.adults}:{enquiry.children}:{len(hold['rooms'])}"
    row = await enqueue_email(db, kind="reservation-alert", to=resort.get("email"), subject=subject, html=html,
                              idempotency_key=key, related_type="Enquiry", related_id=enquiry.id)
    await db.commit()
    return await dispatch(db, row)


async def queue_booking_change_alert(db: AsyncSession, *, kind: str, item, before: str, after: str, what: str,
                                     enquiry_id: str | None) -> EmailOutbox | None:
    """Email the resort when a guest changes, cancels or adds a note to a booking on a call with the AI assistant."""
    from app.services.email_templates import booking_change_alert, resort_info

    resort = await resort_info(db)
    base = get_settings().PUBLIC_BASE_URL.rstrip("/")
    link = f"{base}/enquiries/{enquiry_id}" if enquiry_id else (f"{base}/bookings/{item.booking.id}" if getattr(item, "booking", None) else "")
    subject, html = booking_change_alert(kind, item, before, after, what, resort, {"open": link})
    key = f"email:booking-change:{kind}:{item.ref}:{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"
    row = await enqueue_email(db, kind="booking-change", to=resort.get("email"), subject=subject, html=html,
                              idempotency_key=key, related_type="Enquiry" if enquiry_id else "Booking",
                              related_id=enquiry_id or getattr(getattr(item, "booking", None), "id", None))
    await db.commit()
    return await dispatch(db, row)

