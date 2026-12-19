"""The Zoft AI assistant's live calls into the CRM during a call: room availability, unpaid
reservation holds (app/services/reservations.py), the caller's own existing bookings, found by the
number they are calling from (app/services/existing_bookings.py), and the caller's name, which adds
a new number to the guest list (app/services/call_notes.py).

Every request on a phone call is also noted per call (app/services/call_notes.py), so a call that
ends without a reservation or a saved enquiry still becomes an enquiry with what was checked.

Reached only with AGENT_API_KEY in the x-srinamo-agent-key header, and only when
AGENT_API_ENABLED. Answers are written for the assistant to act on: outcomes the caller can do
something about (no room, a past date, no mobile number) are 200 with ok=false and a message;
only a wrong key, the API being off or a fault is an HTTP error. The Zoft tools send every value
as text, so numbers are read leniently.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import re

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.services.reservations import StayError, check_availability, parse_stay, reserve
from app.services.safety import client_ip, rate_limit

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/agent", tags=["AI assistant"])

# Venue bookings are arranged by the team, never held by the assistant.
TEAM_ONLY = re.compile(r"wedding|event|party|function|reception|conference", re.I)


async def require_agent(request: Request) -> None:
    settings = get_settings()
    if not settings.AGENT_API_ENABLED or not settings.AGENT_API_KEY:
        raise HTTPException(503, "The AI assistant API is switched off")
    got = request.headers.get("x-srinamo-agent-key", "")
    if not hmac.compare_digest(got.encode(), settings.AGENT_API_KEY.encode()):
        raise HTTPException(401, "Wrong or missing assistant key")
    await rate_limit(f"agent:{client_ip(request)}", 120, 60)


class CallContext(BaseModel):
    model_config = ConfigDict(extra="ignore")
    ultravoxCallId: str = ""
    twilioCallSid: str = ""
    callerNumber: str = ""
    direction: str = ""


class StayBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    what_for: str = ""
    check_in: str = ""
    nights: str | int | None = None
    check_out: str = ""
    adults: str | int | None = None
    children: str | int | None = None
    room_type: str = ""  # a type the caller asked for, e.g. "Deluxe"; empty = best fit
    call: CallContext = CallContext()


class ReserveBody(StayBody):
    name: str = ""
    phone: str = ""
    email: str = ""
    food_preference: str = ""
    details: str = ""
    language: str = ""
    replaces_earlier: str = ""  # "yes" only when the caller changed a reservation already held on this call


def _count(value) -> int:
    if value is None:
        return 0
    if isinstance(value, int):
        return max(value, 0)
    match = re.search(r"\d+", str(value))
    return int(match.group()) if match else 0


async def _below_minimum(db: AsyncSession, body: StayBody) -> dict | None:
    """The resort's smallest group (AGENT_MIN_GUESTS): a smaller party gets a polite answer for the
    assistant to pass on, and nothing is checked or held. None when the group is big enough."""
    minimum = get_settings().AGENT_MIN_GUESTS
    people = _count(body.adults) + _count(body.children)
    if minimum <= 0 or people <= 0 or people >= minimum:
        return None
    from app.models import ResortProfile

    row = await db.get(ResortProfile, "default")
    free_age = row.childFreeAge if row is not None and row.childFreeAge is not None else 5
    resort = (row.name if row is not None and row.name else "") or "The resort"
    return {"ok": False, "available": False, "reserved": False, "people": people, "message": (
        f"NOT ACCEPTED: {resort} takes bookings for groups of {minimum} or more people; this request is for "
        f"{people}. Children under {free_age} are complimentary. Tell the caller this politely and professionally. "
        f"Do not offer other dates or reserve. If they say more people will come, check again with the new number."
    )}


def _stay(body: StayBody):
    day = "day" in body.what_for.lower() and "stay" not in body.what_for.lower()
    nights = _count(body.nights) if body.nights not in (None, "") else None
    return parse_stay(body.check_in, nights, body.check_out or None, day_outing=day)


def _given(value) -> int | None:
    return _count(value) if value not in (None, "") else None


async def _note(db: AsyncSession, body: StayBody, answer: dict | None = None, **extra) -> None:
    """Note this request against its call (no call id: a chat or a test, nothing is kept). No commit."""
    from app.services.call_notes import call_id_of, note

    call_id = call_id_of(body.call)
    if not call_id:
        return
    values = {"whatFor": body.what_for.strip()[:60] or None, "adults": _given(body.adults),
              "children": _given(body.children), "roomType": body.room_type.strip()[:60] or None}
    try:
        stay = _stay(body)
        values.update(checkIn=stay.enquiry_check_in, checkOut=stay.enquiry_check_out, dayOuting=stay.day_outing, stayText=stay.text)
    except StayError:
        said = " ".join(x for x in (body.check_in.strip(), f"{body.nights} nights" if body.nights not in (None, "") else "",
                                     body.check_out.strip()) if x)
        values.update(checkIn=None, checkOut=None, dayOuting=None,
                      stayText=f"date as the assistant sent it: {said}"[:200] if said else None)
    if answer is not None:
        values["answer"] = str(answer.get("message") or "")[:600] or None
    await note(db, call_id, body.call.callerNumber, **values, **extra)


@router.post("/availability", dependencies=[Depends(require_agent)])
async def availability(body: StayBody, db: AsyncSession = Depends(get_db)):
    answer = await _below_minimum(db, body)
    if not answer:
        try:
            stay = _stay(body)
            answer = await check_availability(db, stay, _count(body.adults), _count(body.children), body.room_type[:60])
            log.info("agent availability %s for %s people: %s", stay.text, answer.get("people"), answer["available"])
        except StayError as exc:
            answer = {"ok": False, "available": False, "message": f"NOT CHECKED: {exc}. Ask the caller and check again."}
    await db.rollback()  # nothing to keep from the check itself
    await _note(db, body, answer)
    await db.commit()
    return answer


@router.post("/reservations", dependencies=[Depends(require_agent)])
async def reservations(body: ReserveBody, db: AsyncSession = Depends(get_db)):
    answer = await _reserve(body, db)
    try:
        await _note(db, body, answer, name=body.name.strip()[:120] or None, food=body.food_preference.strip()[:500] or None,
                    details=body.details.strip()[:1000] or None, language=body.language.strip()[:40] or None)
        await db.commit()
    except Exception:  # the hold (or its refusal) stands; only the note is lost
        log.exception("could not note the reservation request")
        await db.rollback()
    return answer


async def _reserve(body: ReserveBody, db: AsyncSession) -> dict:
    if TEAM_ONLY.search(body.what_for or ""):
        return {"ok": False, "reserved": False, "message": (
            "NOT RESERVED: weddings, events and parties are arranged by the team, not held by phone. "
            "Take an enquiry with save_enquiry and tell the caller the team will call them back."
        )}
    small = await _below_minimum(db, body)
    if small:
        return small
    call_id = (body.call.ultravoxCallId or body.call.twilioCallSid or "").strip()[:200]
    if not call_id:
        # Holds only come from real calls. Chats and Zoft's publish tests (no call id) never hold rooms.
        return {"ok": False, "reserved": False, "message": (
            "NOT RESERVED: rooms can only be held during a phone call. Take an enquiry with save_enquiry "
            "and tell the person the team will contact them to book."
        )}
    kwargs = dict(
        adults=_count(body.adults), children=_count(body.children), name=body.name, phone=body.phone,
        email=body.email, food=body.food_preference, what_for=body.what_for, details=body.details,
        language=body.language, call_id=call_id, caller_number=body.call.callerNumber,
        channel="phone", room_type=body.room_type[:60], replaces_earlier=body.replaces_earlier,
    )
    for attempt in (1, 2):
        try:
            answer = await reserve(db, stay=_stay(body), **kwargs)
            break
        except StayError as exc:
            await db.rollback()
            return {"ok": False, "reserved": False, "message": f"NOT RESERVED: {exc}."}
        except DBAPIError as exc:  # a deadlock with a staff booking on the same rooms: try once more
            await db.rollback()
            if attempt == 2 or "deadlock" not in str(exc).lower():
                raise
    if answer.get("reserved") and answer.get("enquiryId"):
        log.info("agent reservation for enquiry %s (call %s)", answer["enquiryId"], call_id or "-")
        try:
            from app.services.crm_emails import queue_reservation_alert
            await queue_reservation_alert(db, answer["enquiryId"])
        except Exception:  # the hold stands; the email outbox logs and retries its own failures
            log.exception("could not queue the reservation alert for %s", answer["enquiryId"])
            await db.rollback()
    return answer


class FindBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    call: CallContext = CallContext()


class ChangeBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    ref: str = ""
    action: str = "change"  # change or cancel
    check_in: str = ""
    nights: str | int | None = None
    adults: str | int | None = None
    children: str | int | None = None
    room_type: str = ""
    food_preference: str = ""
    details: str = ""
    call: CallContext = CallContext()


@router.post("/bookings/find", dependencies=[Depends(require_agent)])
async def find_bookings(body: FindBody, db: AsyncSession = Depends(get_db)):
    """The caller's upcoming holds and bookings, found only by the number they are calling from."""
    from app.services.existing_bookings import find_answer, find_items, last10

    from app.services.call_notes import call_id_of, note

    caller = body.call.callerNumber
    items = await find_items(db, caller) if last10(caller) else []
    log.info("agent booking lookup for caller …%s: %d found", last10(caller)[-4:] or "none", len(items))
    answer = find_answer(items, bool(last10(caller)))
    await db.rollback()
    await note(db, call_id_of(body.call), caller, existingBooking=True)
    await db.commit()
    return answer


@router.post("/bookings/change", dependencies=[Depends(require_agent)])
async def change_booking(body: ChangeBody, db: AsyncSession = Depends(get_db)):
    """Change or cancel one of the caller's own bookings (see app/services/existing_bookings.py)."""
    from app.services.existing_bookings import change

    call_id = (body.call.ultravoxCallId or body.call.twilioCallSid or "").strip()[:200]
    for attempt in (1, 2):
        try:
            answer = await change(
                db, caller_number=body.call.callerNumber, ref=body.ref[:60], action=body.action[:20],
                check_in=body.check_in[:20], nights=body.nights, adults=body.adults, children=body.children,
                room_type=body.room_type[:60], food=body.food_preference[:500], details=body.details[:1000], call_id=call_id,
            )
            break
        except DBAPIError as exc:  # a deadlock with a staff booking on the same rooms: try once more
            await db.rollback()
            if attempt == 2 or "deadlock" not in str(exc).lower():
                raise
    log.info("agent booking change %s for ref %s: %s", body.action, body.ref or "-", answer["message"].split(":", 1)[0])
    from app.services.call_notes import note

    await note(db, call_id, body.call.callerNumber, existingBooking=True)
    await db.commit()
    return answer


class GuestBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    # The tool sends the name as "guest": the phone server holds tool fields called "name" until the
    # caller confirms them, and a quick tool call often arrives before the caller's words are
    # transcribed. The name is confirmed later in the booking or enquiry read-back instead, and a guest
    # added on this call follows any correction (services/call_notes.ensure_guest).
    guest: str = ""
    name: str = ""
    language: str = ""
    call: CallContext = CallContext()


@router.post("/guests", dependencies=[Depends(require_agent)])
async def save_guest(body: GuestBody, db: AsyncSession = Depends(get_db)):
    """The caller's name, as soon as they give it. A number not on the guest list becomes a guest;
    a number already there is left as it is. Only phone calls (the caller ID is the guest's number);
    the answer never says which, so a caller learns nothing about who else uses the number."""
    from app.services.call_notes import call_id_of, clean_name, ensure_guest, note, real_number

    call_id = call_id_of(body.call)
    name = clean_name(body.guest or body.name)
    if not call_id or not real_number(body.call.callerNumber):
        return {"ok": False, "saved": False, "message": (
            "NOT SAVED: there is no caller phone number here (a website chat or a test). "
            "Carry on with the conversation and do not mention this."
        )}
    if not name:
        return {"ok": False, "saved": False, "message": (
            "NOT SAVED: the name was empty. Ask for their full name, then call save_guest again."
        )}
    for attempt in (1, 2):
        try:
            await note(db, call_id, body.call.callerNumber, name=name, language=body.language.strip()[:40] or None)
            await db.flush()
            guest_id = await ensure_guest(db, name=name, phone=body.call.callerNumber, call_id=call_id, language=body.language)
            await db.commit()
            break
        except DBAPIError as exc:  # a deadlock with another request for the same caller: try once more
            await db.rollback()
            if attempt == 2 or "deadlock" not in str(exc).lower():
                raise
    log.info("agent guest name for call %s: guest %s", call_id, "kept or added" if guest_id else "not added")
    return {"ok": True, "saved": True, "message": (
        "SAVED: the name is noted. Carry on from where you were, without mentioning this to the caller."
    )}


async def _pull_enquiries_now() -> None:
    """Run the Zoft enquiry sync right away. If a run is already going (it may have started before
    the new row existed), wait briefly and try again, so the new enquiry is never left for the timer."""
    from app.database import async_session
    from app.services.zoft_sync import run_job

    for attempt in range(4):
        async with async_session() as db:
            result = await run_job(db, "zoft_enquiries")
        if result.get("skipped") != "already running":
            log.info("instant enquiry pull: %s", result)
            return
        await asyncio.sleep(2)
    log.warning("instant enquiry pull skipped: a sync kept running; the 2-minute pull will catch it")


@router.post("/enquiries/sync", dependencies=[Depends(require_agent)])
async def enquiry_saved(background: BackgroundTasks):
    """The assistant's save_enquiry flow calls this right after it writes the enquiry row in Zoft.
    The CRM then pulls new rows itself with its read-only key (nothing in the request is trusted),
    so the enquiry shows up in seconds. Answers at once; the timed pull stays as the backup."""
    background.add_task(_pull_enquiries_now)
    return {"ok": True}
