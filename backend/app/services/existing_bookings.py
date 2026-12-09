"""A caller's existing bookings, found by the number they are calling from, and the changes the AI
assistant may make to them.

Who: only the caller ID the phone server sends (callContext.callerNumber), matched on the last ten
digits of the guest's phone (confirmed bookings) or of the enquiry's phone or alternate phone (unpaid
holds). A number typed in a chat never looks anything up, so a caller only ever hears about bookings
made with their own number.

What the assistant may do:
- Unpaid holds (rooms the assistant held, not yet paid): change the dates, the nights, the people or
  the kind of room (rooms are planned again under lock: if nothing fits, the old hold stays exactly as
  it was), change the food or add details, or cancel (rooms released, enquiry marked Lost).
- Confirmed bookings: food and requests are added to the booking's special requests at once. A change
  of dates, people or rooms, or a cancellation, becomes a change request for the team: an enquiry linked
  to the booking, due today, and an email. Payment, prices and refunds stay with staff.
Every answer is a sentence for the assistant to act on; staff are emailed about every change.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import (
    Booking, BookingRoom, BookingStatus, Enquiry, EnquirySource, EnquiryStatus, EnquiryType, Guest,
    InventoryBlock, Room,
)
from app.services.audit import record_audit
from app.services.reservations import (
    HOLD, IST, Stay, StayError, _people_text, _spoken, check_availability, free_rooms,
    holds_for, make_stay, parse_stay, plan_rooms, plan_text, release_holds, today,
)

OPEN_ENQUIRY = (EnquiryStatus.NEW, EnquiryStatus.FOLLOW_UP, EnquiryStatus.QUOTED)
LIVE_BOOKING = (BookingStatus.CONFIRMED, BookingStatus.CHECKED_IN)
REQUEST_MARK = "Change request from the guest"


def last10(raw: str | None) -> str:
    digits = re.sub(r"\D", "", raw or "")
    return digits[-10:] if len(digits) >= 10 else ""


def _digits_col(col):
    """The last ten digits of a phone column, for matching '+91 98765 43210' to '9876543210'."""
    return func.right(func.regexp_replace(func.coalesce(col, ""), r"\D", "", "g"), 10)


def _day(value: datetime | None) -> date | None:
    if value is None:
        return None
    return value.date() if value.tzinfo is None else value.astimezone(IST).date()


@dataclass
class Item:
    ref: str
    kind: str  # "hold" or "booking"
    name: str
    stay: Stay
    adults: int
    children: int
    rooms: list[Room]
    food: str | None
    phone: str
    enquiry: Enquiry | None = None
    booking: Booking | None = None
    checked_in: bool = False
    extra: dict = field(default_factory=dict)

    def describe(self) -> str:
        people = _people_text(self.adults, self.children)
        rooms = plan_text(self.rooms) if self.rooms else "rooms to be allocated"
        food = f", {self.food} food" if self.food else ""
        if self.kind == "hold":
            return f"rooms held, unpaid and not yet confirmed, for {self.name}: {self.stay.text}, {people}, {rooms}{food}"
        state = "confirmed booking, staying now" if self.checked_in else "confirmed booking"
        return f"{state} for {self.name}: {self.stay.text}, {people}, {rooms}{food}"


def hold_ref(enquiry_id: str) -> str:
    return "HOLD-" + re.sub(r"[^0-9a-f]", "", enquiry_id.lower())[:6].upper()


def _stay_from(first: date | None, last: date | None, day_outing: bool) -> Stay:
    first = first or today()
    nights = max((last - first).days, 0) if last else 0
    return make_stay(first, nights or 1, False) if not day_outing else make_stay(first, 0, True)


async def find_items(db: AsyncSession, caller_number: str) -> list[Item]:
    """Upcoming unpaid holds and confirmed bookings made with this number, soonest first."""
    key = last10(caller_number)
    if not key:
        return []
    items: list[Item] = []
    start_of_today = datetime.combine(today(), datetime.min.time())

    enquiries = (await db.execute(select(Enquiry).where(
        Enquiry.status.in_(OPEN_ENQUIRY),
        (_digits_col(Enquiry.phone) == key) | (_digits_col(Enquiry.alternatePhone) == key),
    ))).scalars().all()
    held = await holds_for(db, [e.id for e in enquiries])
    for e in enquiries:
        blocks = held.get(e.id) or []
        if not blocks:
            continue
        first = min(_day(b.start) for b in blocks)
        last = max(_day(b.end) for b in blocks)
        day_outing = e.enquiryType == EnquiryType.DAY_OUTING
        if (last or first) < today():
            continue
        stay = _stay_from(first, last if not day_outing else None, day_outing)
        items.append(Item(ref=hold_ref(e.id), kind="hold", name=e.callerName or "the guest", stay=stay,
                          adults=e.adults or 0, children=e.children or 0, rooms=[b.room for b in blocks if b.room],
                          food=e.foodPreference, phone=e.phone or "", enquiry=e))

    bookings = (await db.execute(select(Booking).join(Guest, Guest.id == Booking.guestId).where(
        Booking.deletedAt.is_(None), Guest.deletedAt.is_(None), Booking.status.in_(LIVE_BOOKING),
        Booking.checkOut >= start_of_today.replace(tzinfo=IST), _digits_col(Guest.phone) == key,
    ))).scalars().all()
    for b in bookings:
        guest = await db.get(Guest, b.guestId)
        extra = (await db.execute(select(BookingRoom).where(BookingRoom.bookingId == b.id))).scalars().all()
        rooms = [b.room] + [x.room for x in extra if x.room and x.roomId != b.roomId]
        first, last = _day(b.checkIn), _day(b.checkOut)
        day_outing = bool(b.packageId) and first == last
        stay = _stay_from(first, None if day_outing else last, day_outing)
        name = " ".join(x for x in (guest.firstName, guest.lastName) if x).strip() if guest else "the guest"
        items.append(Item(ref=b.bookingCode, kind="booking", name=name, stay=stay, adults=b.adults or 0,
                          children=b.children or 0, rooms=[r for r in rooms if r], food=None,
                          phone=guest.phone if guest else "", booking=b, checked_in=b.status == BookingStatus.CHECKED_IN))
    items.sort(key=lambda i: (i.stay.first_day, i.ref))
    return items


def _norm_ref(ref: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (ref or "").upper())


def resolve(items: list[Item], ref: str) -> Item | None:
    want = _norm_ref(ref)
    if not want:
        return items[0] if len(items) == 1 else None
    for item in items:
        if _norm_ref(item.ref) == want:
            return item
    return None


def find_answer(items: list[Item], has_caller: bool) -> dict:
    if not has_caller:
        return {"ok": False, "found": 0, "message": (
            "NOT FOUND: bookings can only be found on a phone call, by the number the guest is calling from. "
            "Take an enquiry with save_enquiry so the team can help them."
        )}
    if not items:
        return {"ok": True, "found": 0, "message": (
            "NONE FOUND: there is no upcoming booking or reservation under the number they are calling from. "
            "Never say whether anyone else has a booking. If they booked with another number, take an enquiry "
            "with save_enquiry (details: the name and dates they booked under) so the team can call them back."
        )}
    lines = [f"ref {i.ref}: {i.describe()}" for i in items]
    which = "Read it back" if len(items) == 1 else "Read them back briefly (name and dates) and ask which one they mean"
    return {"ok": True, "found": len(items), "refs": [i.ref for i in items], "message": (
        f"FOUND {len(items)} under the number they are calling from: " + "; ".join(lines) + ". "
        f"{which}, then ask what they would like to change. Use change_booking with the ref. Unpaid holds can be "
        "changed or cancelled now. For a confirmed booking, food and requests are noted at once; other changes "
        "and cancellations go to the team, who will call to confirm, and payment and refunds stay with the team. "
        "Never read out refs, room numbers or prices."
    )}


# ---------- changes ----------
def _count(value) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    m = re.search(r"\d+", str(value))
    return int(m.group()) if m else None


def _stamp() -> str:
    return datetime.now(IST).strftime("%d %b %Y, %I:%M %p")


async def _alert(db: AsyncSession, *, kind: str, item: Item, before: str, after: str, what: str, enquiry_id: str | None) -> None:
    """Email the resort about the change. Failures are logged by the outbox; the change itself stands."""
    try:
        from app.services.crm_emails import queue_booking_change_alert
        await queue_booking_change_alert(db, kind=kind, item=item, before=before, after=after, what=what, enquiry_id=enquiry_id)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception("could not queue the booking change email for %s", item.ref)
        await db.rollback()


async def change(
    db: AsyncSession, *, caller_number: str, ref: str, action: str = "change", check_in: str = "", nights=None,
    adults=None, children=None, room_type: str = "", food: str = "", details: str = "", call_id: str = "",
) -> dict:
    if not last10(caller_number):
        return {"ok": False, "changed": False, "message": (
            "NOT FOUND: bookings can only be changed on a phone call from the number they were made with. "
            "Take an enquiry with save_enquiry so the team can help."
        )}
    items = await find_items(db, caller_number)
    if not items:
        return {**find_answer(items, True), "changed": False}
    item = resolve(items, ref)
    if item is None:
        return {"ok": False, "changed": False, "message": (
            "WHICH BOOKING: more than one booking matches, or that ref is not one of this caller's. "
            + find_answer(items, True)["message"]
        )}
    action = (action or "change").strip().lower()
    wants_cancel = action in ("cancel", "cancellation", "delete", "remove")
    new_adults, new_children = _count(adults), _count(children)
    if check_in or _count(nights) is not None:
        first = (check_in or "").strip() or item.stay.first_day.isoformat()
        try:
            new_stay = parse_stay(first, _count(nights) if _count(nights) is not None else (item.stay.nights or None),
                                  day_outing=item.stay.day_outing)
        except StayError as exc:
            return {"ok": False, "changed": False, "message": f"NOT CHANGED: {exc}. Ask the caller and try again."}
    else:
        new_stay = item.stay
    people_changed = (new_adults is not None and new_adults != item.adults) or (new_children is not None and new_children != item.children)
    adults_after = new_adults if new_adults is not None else item.adults
    children_after = new_children if new_children is not None else item.children
    rooms_changed = new_stay != item.stay or people_changed or bool((room_type or "").strip())
    notes_only = bool((food or "").strip() or (details or "").strip())
    if not wants_cancel and not rooms_changed and not notes_only:
        return {"ok": True, "changed": False, "message": (
            "NO CHANGE: what you sent is the same as the booking. Ask the caller what they would like to change."
        )}
    # Unpaid holds always change directly: they can never be checked in, so one whose arrival date has
    # passed is a late or missed arrival, not a stay in progress, and moving it is as safe as any change.
    if item.kind == "hold":
        return await _change_hold(db, item, wants_cancel, rooms_changed, new_stay, adults_after, children_after,
                                  room_type, food, details, call_id)
    return await _change_booking(db, item, wants_cancel, rooms_changed, new_stay, adults_after, children_after,
                                 room_type, food, details, call_id)


async def _change_hold(db, item: Item, cancel: bool, rooms_changed: bool, stay: Stay, adults: int, children: int,
                       room_type: str, food: str, details: str, call_id: str) -> dict:
    # Lock the enquiry and look again: staff converting it to a booking at this moment hold the same lock,
    # so a change never lands on a reservation that has just become a booking.
    e = (await db.execute(select(Enquiry).where(Enquiry.id == item.enquiry.id).with_for_update()
                          .execution_options(populate_existing=True))).scalar_one()
    if e.status not in OPEN_ENQUIRY or not (await holds_for(db, [e.id])).get(e.id):
        await db.rollback()
        return {"ok": False, "changed": False, "message": (
            "NOT CHANGED: the team has just updated this reservation. Tell the caller the team will call them "
            "about the change, and take an enquiry with save_enquiry with what they wanted."
        )}
    before = item.describe()
    if cancel:
        await release_holds(db, e.id)
        e.status = EnquiryStatus.LOST
        e.notes = f"Cancelled by the guest on a phone call with the AI assistant ({_stamp()}). Rooms released.\n\n" + (e.notes or "")
        await record_audit(db, user_id=None, action="CANCEL", entity="Reservation", entity_id=e.id,
                           detail=f"Guest cancelled the unpaid hold by phone ({before})" + (f" (call {call_id})" if call_id else ""))
        await db.commit()
        await _alert(db, kind="hold-cancelled", item=item, before=before, after="", what="cancelled", enquiry_id=e.id)
        return {"ok": True, "changed": True, "cancelled": True, "message": (
            f"CANCELLED: the rooms held for {item.name} for {item.stay.text} are released. Nothing was paid. "
            "Tell the caller the reservation is cancelled."
        )}

    minimum = get_settings().AGENT_MIN_GUESTS
    if rooms_changed and minimum and 0 < adults + children < minimum:
        return {"ok": False, "changed": False, "message": (
            f"NOT ACCEPTED: the resort takes bookings for groups of {minimum} or more people; the change would make "
            f"it {adults + children}. The reservation stays as it was ({item.stay.text}, {_people_text(item.adults, item.children)}). "
            "Tell the caller this politely."
        )}
    changes: list[str] = []
    if rooms_changed:
        # Free this hold's rooms and plan again under lock: if nothing fits, roll back and the old hold stays.
        await release_holds(db, e.id)
        await db.flush()
        rooms = await free_rooms(db, stay, lock=True)
        picked, _wish = plan_rooms(rooms, adults + children, room_type)
        if not picked:
            await db.rollback()
            answer = await check_availability(db, stay, adults, children, room_type)
            reason = answer["message"].split(": ", 1)[1] if ": " in answer["message"] else answer["message"]
            return {"ok": False, "changed": False, "message": (
                f"NOT CHANGED: {reason} The reservation stays exactly as it was ({item.stay.text}, "
                f"{_people_text(item.adults, item.children)}). Tell the caller, and offer the dates above if any."
            )}
        for room in picked:
            db.add(InventoryBlock(roomId=room.id, start=stay.start, end=stay.end, source=HOLD, expiresAt=None, enquiryId=e.id,
                                  notes=f"Unpaid reservation: {e.callerName}, {adults + children} people (AI phone call, changed)"))
        e.preferredCheckIn, e.preferredCheckOut = stay.enquiry_check_in, stay.enquiry_check_out
        e.adults, e.children = adults, children
        item = Item(ref=item.ref, kind="hold", name=item.name, stay=stay, adults=adults, children=children,
                    rooms=picked, food=item.food, phone=item.phone, enquiry=e)
        changes.append(f"now {stay.text}, {_people_text(adults, children)}, {plan_text(picked)}")
    if (food or "").strip():
        e.foodPreference = food.strip()[:500]
        item.food = e.foodPreference
        changes.append(f"food: {e.foodPreference}")
    if (details or "").strip():
        changes.append(f"note: {details.strip()[:500]}")
    e.nextFollowUpAt = datetime.now(timezone.utc)
    e.notes = (f"Changed by the guest on a phone call with the AI assistant ({_stamp()}): " + "; ".join(changes)
               + f". Before: {before}.\n\n" + (e.notes or ""))
    await record_audit(db, user_id=None, action="UPDATE", entity="Reservation", entity_id=e.id,
                       detail="Guest changed the unpaid hold by phone: " + "; ".join(changes) + (f" (call {call_id})" if call_id else ""))
    await db.commit()
    await _alert(db, kind="hold-changed", item=item, before=before, after=item.describe(), what="; ".join(changes), enquiry_id=e.id)
    return {"ok": True, "changed": True, "message": (
        f"CHANGED (still unpaid, not confirmed): {item.describe()}. Tell the caller what changed, that the booking "
        f"is confirmed only after payment, and that the team will call them on {_spoken(e.phone or '')} to confirm "
        "the price and take payment. Do not quote prices or take payment details."
    )}


async def _change_booking(db, item: Item, cancel: bool, rooms_changed: bool, stay: Stay, adults: int, children: int,
                          room_type: str, food: str, details: str, call_id: str) -> dict:
    """A confirmed booking: notes are added at once; anything that touches rooms, dates, people or money
    becomes a change request for the team."""
    b, e = item.booking, item.enquiry
    before = item.describe()
    asked: list[str] = []
    if cancel:
        asked.append("cancel the booking")
    if rooms_changed and not cancel:
        if stay != item.stay:
            asked.append(f"move to {stay.text}")
        if adults != item.adults or children != item.children:
            asked.append(f"change to {_people_text(adults, children)}")
        if (room_type or "").strip():
            asked.append(f"room wish: {room_type.strip()[:60]}")
    noted: list[str] = []
    if (food or "").strip():
        noted.append(f"food: {food.strip()[:300]}")
    if (details or "").strip():
        noted.append(f"note: {details.strip()[:500]}")

    if noted and b is not None:
        line = f"[{_stamp()}, guest by phone, AI assistant] " + "; ".join(noted)
        b.specialRequests = (b.specialRequests + "\n" if b.specialRequests else "") + line
        await record_audit(db, user_id=None, action="UPDATE", entity="Booking", entity_id=b.id,
                           detail="Guest added by phone: " + "; ".join(noted) + (f" (call {call_id})" if call_id else ""))
    elif noted and e is not None:
        if (food or "").strip():
            e.foodPreference = food.strip()[:500]
        e.notes = f"Guest added by phone ({_stamp()}): " + "; ".join(noted) + "\n\n" + (e.notes or "")

    request_id = None
    if asked:
        request_id = await _change_request(db, item, asked, stay, adults, children)
    await db.commit()

    if asked:
        kind = "cancel-request" if cancel else "change-request"
        await _alert(db, kind=kind, item=item, before=before, after="; ".join(asked), what="; ".join(asked + noted), enquiry_id=request_id)
        note_part = f" Also noted on the booking: {'; '.join(noted)}." if noted else ""
        return {"ok": True, "changed": False, "requested": True, "message": (
            f"REQUESTED: passed to the team: {'; '.join(asked)}.{note_part} The booking stays as it is until the team "
            f"confirms; they will call the guest on {_spoken(item.phone)}. Tell the caller this. Do not promise the change, "
            "a refund or a price."
        )}
    await _alert(db, kind="booking-note", item=item, before=before, after="", what="; ".join(noted), enquiry_id=None)
    return {"ok": True, "changed": True, "message": (
        f"UPDATED: noted on {item.name}'s booking: {'; '.join(noted)}. Tell the caller it is noted for their stay."
    )}


async def _change_request(db, item: Item, asked: list[str], stay: Stay, adults: int, children: int) -> str:
    """One open change-request enquiry per booking: a second request on another call is added to it."""
    b = item.booking
    line = f"{REQUEST_MARK} by phone (AI assistant, {_stamp()}): " + "; ".join(asked) + f". Current: {item.describe()}."
    existing = None
    if b is not None:
        existing = (await db.execute(select(Enquiry).where(
            Enquiry.bookingId == b.id, Enquiry.status.in_(OPEN_ENQUIRY), Enquiry.notes.like(f"{REQUEST_MARK}%"),
        ).limit(1))).scalar_one_or_none()
    if existing:
        existing.notes = line + "\n\n" + (existing.notes or "")
        existing.nextFollowUpAt = datetime.now(timezone.utc)
        existing.status = EnquiryStatus.FOLLOW_UP
        await record_audit(db, user_id=None, action="UPDATE", entity="Enquiry", entity_id=existing.id, detail=line[:500])
        return existing.id
    req = Enquiry(
        callerName=item.name, phone=item.phone or None,
        enquiryType=EnquiryType.DAY_OUTING if item.stay.day_outing else EnquiryType.ROOM_STAY,
        source=EnquirySource.AI_CALL, status=EnquiryStatus.FOLLOW_UP, nextFollowUpAt=datetime.now(timezone.utc),
        preferredCheckIn=stay.enquiry_check_in, preferredCheckOut=stay.enquiry_check_out, adults=adults, children=children,
        bookingId=b.id if b is not None else None, guestId=b.guestId if b is not None else None,
        notes=line + (f"\nBooking {b.bookingCode}." if b is not None else f"\nHeld rooms: {item.ref}."),
        takenByUserId=None, callAt=datetime.now(timezone.utc),
    )
    db.add(req)
    await db.flush()
    await record_audit(db, user_id=None, action="CREATE", entity="Enquiry", entity_id=req.id, detail=line[:500])
    return req.id
