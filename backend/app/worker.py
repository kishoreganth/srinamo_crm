from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from arq.connections import RedisSettings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models import Booking, MessageOutbox


def _redis() -> RedisSettings:
    s = get_settings()
    return RedisSettings(host=s.REDIS_HOST, port=s.REDIS_PORT)


def _session_factory():
    s = get_settings()
    url = s.DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(url)
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def process_pending_outbox(ctx):
    from app.services.outbox import process_outbox_item
    factory = _session_factory()
    async with factory() as db:
        rows = (
            await db.execute(
                select(MessageOutbox).where(MessageOutbox.status == "PENDING").limit(50)
            )
        ).scalars().all()
        for row in rows:
            await process_outbox_item(db, row.id)


async def sync_ical_feeds(ctx):
    """Pull an OTA iCal URL into InventoryBlock every 15 minutes when ICAL_IMPORT_URL is set."""
    import httpx
    from app.routers.ical import _parse_ics_dt, _parse_ics_events
    from app.models import InventoryBlock

    settings = get_settings()
    url = (settings.ICAL_IMPORT_URL or "").strip()
    if not url:
        return
    factory = _session_factory()
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            ics = resp.text
    except Exception:
        return
    async with factory() as db:
        created = 0
        for ev in _parse_ics_events(ics):
            uid = ev.get("UID")
            start_s = ev.get("DTSTART")
            end_s = ev.get("DTEND")
            if not start_s or not end_s:
                continue
            if uid:
                existing = await db.execute(select(InventoryBlock).where(InventoryBlock.externalUid == uid))
                if existing.scalar_one_or_none():
                    continue
            db.add(InventoryBlock(
                start=_parse_ics_dt(start_s),
                end=_parse_ics_dt(end_s),
                source="OTA_AIRBNB",
                externalUid=uid,
                notes=ev.get("SUMMARY"),
            ))
            created += 1
        if created:
            await db.commit()


async def enqueue_prearrival(ctx):
    from app.services.outbox import enqueue_message, guest_can_message
    from app.services.templates import booking_params, language_of
    factory = _session_factory()
    now = datetime.now(timezone.utc)
    window_start = now + timedelta(hours=20)
    window_end = now + timedelta(hours=28)
    async with factory() as db:
        rows = (
            await db.execute(
                select(Booking)
                .options(selectinload(Booking.guest), selectinload(Booking.room))
                .where(
                    Booking.status == "CONFIRMED",
                    Booking.deletedAt.is_(None),
                    Booking.checkIn >= window_start,
                    Booking.checkIn < window_end,
                )
            )
        ).scalars().all()
        for booking in rows:
            guest = booking.guest
            phone, consent, dnd = guest_can_message(guest, guest.phone if guest else None)
            try:
                await enqueue_message(
                    db,
                    template_key="checkin-reminder",
                    to_phone=phone,
                    values=booking_params(booking, guest, booking.room),
                    language=language_of(guest),
                    related_type="BOOKING",
                    related_id=booking.id,
                    consent=consent,
                    dnd=dnd,
                )
            except Exception:
                continue
        await db.commit()


async def enqueue_birthdays(ctx):
    """Queue a birthday wish for each consenting guest whose birthday is today (IST)."""
    from sqlalchemy import extract
    from app.models import Guest
    from app.services.outbox import enqueue_message
    from app.services.templates import IST, guest_params, language_of

    today = datetime.now(IST).date()
    factory = _session_factory()
    async with factory() as db:
        guests = (
            await db.execute(
                select(Guest).where(
                    Guest.deletedAt.is_(None),
                    Guest.dateOfBirth.is_not(None),
                    Guest.whatsappConsent == True,  # noqa: E712
                    Guest.dnd == False,  # noqa: E712
                    extract("month", Guest.dateOfBirth) == today.month,
                    extract("day", Guest.dateOfBirth) == today.day,
                )
            )
        ).scalars().all()
        for guest in guests:
            try:
                await enqueue_message(
                    db,
                    template_key="birthday",
                    to_phone=guest.phone,
                    values=guest_params(guest),
                    language=language_of(guest),
                    related_type="GUEST",
                    related_id=guest.id,  # the outbox 12-hour key stops a second wish the same day
                )
            except Exception:
                continue
        await db.commit()


_zoft_factory = None


def _zoft_sessions():
    """One engine for the Zoft jobs: they run every few minutes, so a new pool per run would leak connections."""
    global _zoft_factory
    if _zoft_factory is None:
        _zoft_factory = _session_factory()
    return _zoft_factory


async def send_pending_emails(ctx):
    """Retry emails that could not be sent straight away (every 2 minutes, 3 attempts each)."""
    from app.services.email import process_pending
    async with _zoft_sessions()() as db:
        return {"sent": await process_pending(db)}


async def send_checkin_reminder_emails(ctx):
    """Email guests whose stay starts tomorrow (09:00 and 17:00 IST; each booking once)."""
    from app.services.crm_emails import queue_checkin_reminders
    async with _zoft_sessions()() as db:
        return {"queued": await queue_checkin_reminders(db)}


async def sync_zoft_enquiries(ctx):
    """New enquiries the Zoft AI assistant saved (every 2 minutes)."""
    from app.services.zoft_sync import run_job
    async with _zoft_sessions()() as db:
        return await run_job(db, "zoft_enquiries")


async def sync_zoft_calls(ctx):
    """The assistant's calls, transcripts and recordings (every 5 minutes)."""
    from app.services.zoft_sync import run_job
    async with _zoft_sessions()() as db:
        return await run_job(db, "zoft_calls")


class WorkerSettings:
    redis_settings = _redis()
    # Cron times below are IST, not the container's UTC clock.
    timezone = ZoneInfo("Asia/Kolkata")
    functions = [process_pending_outbox, enqueue_prearrival, enqueue_birthdays, sync_ical_feeds, sync_zoft_enquiries, sync_zoft_calls, send_pending_emails, send_checkin_reminder_emails]
    cron_jobs = [
        # every 5 minutes
        # arq cron format via cron()
    ]

    @staticmethod
    async def on_startup(ctx):
        pass


try:
    from arq.cron import cron
    WorkerSettings.cron_jobs = [
        cron(process_pending_outbox, minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55}),
        cron(enqueue_prearrival, hour={8}, minute={0}),
        cron(enqueue_birthdays, hour={8}, minute={0}),
        cron(sync_ical_feeds, minute={0, 15, 30, 45}),
        cron(sync_zoft_enquiries, minute=set(range(0, 60, 2)), run_at_startup=True),
        # Every minute: Zoft only has a 'last 200 calls' list (~9 KB a call), and the call-summary
        # email goes out after the run that sees the call ended. Overlapping runs skip (advisory lock).
        cron(sync_zoft_calls, minute=set(range(60)), timeout=900),
        cron(send_pending_emails, minute=set(range(1, 60, 2))),
        cron(send_checkin_reminder_emails, hour={9, 17}, minute={0}),
    ]
except Exception:
    pass
