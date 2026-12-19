"""Room availability and unpaid reservation holds for the Zoft AI assistant.

During a call the assistant checks dates for a party. When the caller wants to book, it holds
rooms for them: one InventoryBlock per room (source HOLD, no expiry) linked to the call's
Enquiry. A hold blocks those rooms exactly like a booking does (allocate_room and the calendar
already honour blocks), and stays until staff release it or convert the enquiry to a booking,
which releases it in the same transaction. Nothing here takes or mentions payment amounts.

Hold blocks store stay dates exactly as bookings do (plain midnight of the resort calendar day,
no time zone), so the two always compare alike whatever the database time zone. A day outing runs
00:00 to 23:59 of its day, as the new-booking form sends it. Enquiry dates use UTC midnight, as the
Zoft enquiry sync writes them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    CallDirection, Enquiry, EnquirySource, EnquiryStatus, EnquiryType, InventoryBlock, ResortProfile, Room, RoomType,
)
from app.services.audit import record_audit
from app.services.inventory import blocked_room_ids
from app.services.phone import normalize_phone
from app.services.templates import IST

MAX_NIGHTS = 30
MAX_PEOPLE = 200
MAX_DAYS_AHEAD = 550
ALTERNATIVE_DAYS = 14
HOLD = "HOLD"


class StayError(ValueError):
    """Input the caller can fix: the message is said back to the assistant."""


@dataclass(frozen=True)
class Stay:
    day_outing: bool
    first_day: date
    nights: int
    start: datetime  # plain (no time zone), like Booking.checkIn
    end: datetime

    @property
    def enquiry_check_in(self) -> datetime:
        return self.start.replace(tzinfo=timezone.utc)

    @property
    def enquiry_check_out(self) -> datetime:
        return self.enquiry_check_in if self.day_outing else self.end.replace(tzinfo=timezone.utc)

    @property
    def text(self) -> str:
        first = self.first_day.strftime("%a %d %b %Y")
        if self.day_outing:
            return f"a day visit on {first}"
        last = (self.first_day + timedelta(days=self.nights)).strftime("%a %d %b %Y")
        return f"{first} to {last} ({self.nights} night{'s' if self.nights != 1 else ''})"

    def shifted(self, days: int) -> "Stay":
        return make_stay(self.first_day + timedelta(days=days), self.nights, self.day_outing)


def today() -> date:
    return datetime.now(IST).date()


def make_stay(first_day: date, nights: int, day_outing: bool) -> Stay:
    start = datetime.combine(first_day, time.min)
    if day_outing:
        return Stay(True, first_day, 0, start, start + timedelta(hours=23, minutes=59))
    return Stay(False, first_day, nights, start, start + timedelta(days=nights))


def parse_stay(check_in: str, nights: int | None = None, check_out: str | None = None, *, day_outing: bool = False) -> Stay:
    text = (check_in or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise StayError("the arrival date must be a calendar date like 2026-12-31")
    try:
        first = date.fromisoformat(text)
    except ValueError:
        raise StayError("the arrival date is not a real date")
    if first < today():
        raise StayError("the arrival date is in the past")
    if first > today() + timedelta(days=MAX_DAYS_AHEAD):
        raise StayError("the arrival date is too far ahead to book by phone")
    if day_outing:
        return make_stay(first, 0, True)
    if check_out and check_out.strip():
        try:
            last = date.fromisoformat(check_out.strip())
        except ValueError:
            raise StayError("the leaving date is not a real date")
        nights = (last - first).days
    if not nights or nights < 1:
        raise StayError("say how many nights (at least one) or the leaving date")
    if nights > MAX_NIGHTS:
        raise StayError(f"stays longer than {MAX_NIGHTS} nights need the team")
    return make_stay(first, nights, False)


def capacity(room: Room) -> int:
    return int(getattr(room.roomType, "maxOccupancy", 0) or 0)


def pick_rooms(rooms: list[Room], people: int) -> list[Room] | None:
    """Fewest, best-fitting rooms for the party: the smallest single room that fits, else the
    largest rooms until the rest fits one room. None when the free rooms cannot sleep everyone."""
    pool = sorted((r for r in rooms if capacity(r) > 0), key=lambda r: (-capacity(r), r.roomNumber))
    chosen: list[Room] = []
    remaining = people
    while remaining > 0 and pool:
        fits = [r for r in pool if capacity(r) >= remaining]
        if fits:
            chosen.append(min(fits, key=lambda r: (capacity(r), r.roomNumber)))
            return chosen
        chosen.append(pool.pop(0))
        remaining -= capacity(chosen[-1])
    return chosen if remaining <= 0 else None


def type_name(room: Room) -> str:
    """'Deluxe · 4 guests' → 'Deluxe'."""
    return (getattr(room.roomType, "name", "") or "Room").split("·")[0].strip() or "Room"


def _noun(kind: str) -> str:
    return kind if re.search(r"room|suite|cottage|villa|tent|dorm", kind, re.I) else f"{kind} room"


def plan_text(rooms: list[Room]) -> str:
    """How a party is split, in words for a caller: 'one Family suite for 12 and 2 Deluxe rooms for 4 each'."""
    groups: dict[tuple[str, int], int] = {}
    for room in rooms:
        key = (_noun(type_name(room)), capacity(room))
        groups[key] = groups.get(key, 0) + 1
    parts = []
    for (noun, cap), n in sorted(groups.items(), key=lambda kv: (-kv[0][1], kv[0][0])):
        plural = noun if noun.endswith("s") else f"{noun}s"
        parts.append(f"one {noun} for {cap}" if n == 1 else f"{n} {plural} for {cap} each")
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _pref_key(room_type: str) -> str:
    """What a caller asked for, as a word to find in room type names ('deluxe rooms' → 'deluxe')."""
    text = re.sub(r"\b(rooms?|please|a|an|the|type)\b", " ", (room_type or "").lower())
    return re.sub(r"\s+", " ", text).strip()


def plan_rooms(free: list[Room], people: int, room_type: str = "") -> tuple[list[Room] | None, str]:
    """Rooms for the party and how the room-type wish was met: '' (no wish), 'all' (every room of that
    type), 'partial' (every free room of that type plus others), 'none' (none of that type free)."""
    want = _pref_key(room_type)
    if not want:
        return pick_rooms(free, people), ""
    mine = [r for r in free if want in type_name(r).lower()]
    if not mine:
        return pick_rooms(free, people), "none"
    picked = pick_rooms(mine, people)
    if picked:
        return picked, "all"
    used = sorted(mine, key=lambda r: (-capacity(r), r.roomNumber))
    rest = pick_rooms([r for r in free if r not in mine], people - sum(capacity(r) for r in used))
    return (used + rest, "partial") if rest else (None, "partial")


async def free_rooms(db: AsyncSession, stay: Stay, *, lock: bool = False) -> list[Room]:
    """Rooms with no active booking or block over the stay. With lock=True the candidates are
    locked (in id order, so two calls never deadlock each other) and checked again afterwards:
    a booking or hold committed meanwhile is seen, and any later one waits for these locks and
    then sees ours, as allocate_room locks the room before it checks."""
    taken = await blocked_room_ids(db, stay.start, stay.end)
    stmt = select(Room).options(selectinload(Room.roomType)).order_by(Room.id)
    # Same rule as the booking form's room list (routers/rooms.py): a room under maintenance is
    # never offered, and for a stay starting today the room must be ready now.
    if stay.first_day <= today():
        stmt = stmt.where(Room.status.in_(["AVAILABLE", "INSPECTED"]))
    else:
        stmt = stmt.where(Room.status != "MAINTENANCE")
    if taken:
        stmt = stmt.where(Room.id.not_in(taken))
    if lock:
        stmt = stmt.with_for_update(of=Room)
    rooms = list((await db.execute(stmt)).scalars().all())
    if lock and rooms:
        taken = await blocked_room_ids(db, stay.start, stay.end)
        rooms = [r for r in rooms if r.id not in taken]
    return rooms


async def _alternatives(db: AsyncSession, stay: Stay, people: int, limit: int = 2) -> list[Stay]:
    found: list[Stay] = []
    for shift in range(1, ALTERNATIVE_DAYS + 1):
        for days in (shift, -shift):
            other = stay.shifted(days)
            if other.first_day <= today():  # never offer a stay starting today: the team needs time to prepare
                continue
            if pick_rooms(await free_rooms(db, other), people):
                found.append(other)
                if len(found) >= limit:
                    return found
    return found


def _people(adults: int, children: int) -> int:
    people = int(adults or 0) + int(children or 0)
    if people < 1:
        raise StayError("say how many people are coming")
    if people > MAX_PEOPLE:
        raise StayError("groups this large need the team")
    return people


def _people_text(adults: int, children: int) -> str:
    text = f"{adults} adult{'s' if adults != 1 else ''}"
    if children:
        text += f" and {children} child{'ren' if children != 1 else ''}"
    return text


async def check_availability(db: AsyncSession, stay: Stay, adults: int, children: int, room_type: str = "") -> dict:
    people = _people(adults, children)
    free = await free_rooms(db, stay)
    picked, wish = plan_rooms(free, people, room_type)
    who = _people_text(adults, children)
    asked = _pref_key(room_type)
    known = sorted({type_name(r) for r in (await db.execute(select(Room).options(selectinload(Room.roomType)))).scalars()})
    if asked and not any(asked in k.lower() for k in known):
        note = f"There is no '{room_type.strip()}' room type here; the room types are {', '.join(known)}. "
        wish = ""
    else:
        note = ""
    tail = ("Nothing is reserved yet. If the caller wants to book, confirm their name, and ask whether to save the "
            "number they are calling from (say its last four digits) instead of asking for a number, then use "
            "reserve_stay with the same details. Do not give room numbers or prices: the team confirms the price.")
    if picked:
        if wish == "partial":
            mine = sum(1 for r in free if asked in type_name(r).lower())
            head = (f"AVAILABLE, BUT NOT ALL AS {asked.upper()}: only {mine} {asked} room{'s' if mine != 1 else ''} "
                    f"{'are' if mine != 1 else 'is'} free for {stay.text}. {who} would fit as {plan_text(picked)}. Ask if that works. ")
        elif wish == "none":
            head = (f"AVAILABLE, BUT NO {asked.upper()} ROOMS ARE FREE for {stay.text}. {who} would fit as "
                    f"{plan_text(picked)}. Ask if that works. ")
        else:
            head = f"AVAILABLE: there is room for {who} for {stay.text}, as {plan_text(picked)}. "
        return {
            "ok": True, "available": True, "roomsNeeded": len(picked), "people": people, "stay": stay.text,
            "plan": plan_text(picked), "message": note + head + tail,
        }
    most = sum(capacity(r) for r in free)
    alternatives = await _alternatives(db, stay, people)
    nearby = "; ".join(a.text for a in alternatives)
    return {
        "ok": True, "available": False, "people": people, "stay": stay.text, "maxPeople": most,
        "alternatives": [{"checkIn": a.first_day.isoformat(), "nights": a.nights, "text": a.text} for a in alternatives],
        "message": (
            note
            + f"NOT AVAILABLE: there is not enough room for {who} for {stay.text}. "
            + (f"On those dates the most the resort can host is {most} people, as {plan_text(free)}. " if most
               else "Every room is taken on those dates. ")
            + (f"Nearby dates with room for the whole group: {nearby}. Offer these. " if alternatives
               else "There is no room for the whole group in the two weeks around those dates either. ")
            + ("A day outing this large may still be possible without rooms for everyone: offer to take an enquiry "
               "with save_enquiry so the team can check. " if stay.day_outing else "")
            + "If the caller wants fewer people or other dates, check again with check_availability. "
            "If they still want the team to try, take an enquiry with save_enquiry."
        ),
    }


async def holds_for(db: AsyncSession, enquiry_ids: list[str]) -> dict[str, list[InventoryBlock]]:
    if not enquiry_ids:
        return {}
    rows = (await db.execute(
        select(InventoryBlock).options(selectinload(InventoryBlock.room).selectinload(Room.roomType))
        .where(InventoryBlock.enquiryId.in_(enquiry_ids), InventoryBlock.source == HOLD)
        .order_by(InventoryBlock.start)
    )).scalars().all()
    out: dict[str, list[InventoryBlock]] = {}
    for block in rows:
        out.setdefault(block.enquiryId, []).append(block)
    return out


def hold_summary(blocks: list[InventoryBlock]) -> dict | None:
    if not blocks:
        return None
    rooms = sorted({(b.room.roomNumber, getattr(b.room.roomType, "name", "")) for b in blocks if b.room})
    return {
        "rooms": [{"roomNumber": n, "roomType": t} for n, t in rooms],
        "roomIds": sorted({b.roomId for b in blocks if b.roomId}),
        "since": min((b.createdAt for b in blocks if b.createdAt), default=None).isoformat() if any(b.createdAt for b in blocks) else None,
        "notes": blocks[0].notes,
    }


async def release_holds(db: AsyncSession, enquiry_id: str) -> int:
    """Delete this enquiry's reservation holds (no commit)."""
    result = await db.execute(
        delete(InventoryBlock).where(InventoryBlock.enquiryId == enquiry_id, InventoryBlock.source == HOLD)
    )
    return result.rowcount or 0


async def _resort_numbers(db: AsyncSession) -> set[str]:
    row = await db.get(ResortProfile, "default")
    return {n for n in [normalize_phone(row.phone if row else "")] if n}


def _real_phone(raw: str | None) -> str:
    phone = normalize_phone(raw or "")
    return phone if 10 <= len(re.sub(r"\D", "", phone)) <= 15 else ""


async def reserve(
    db: AsyncSession, *, stay: Stay, adults: int, children: int, name: str, phone: str = "", email: str = "",
    food: str = "", what_for: str = "", details: str = "", language: str = "", call_id: str = "",
    caller_number: str = "", channel: str = "phone", room_type: str = "", replaces_earlier: str = "",
) -> dict:
    """Hold rooms for a caller, once per call. Commits. Returns what the assistant should say.

    A call holds one reservation. Different details on the same call move it only when the assistant says
    the caller changed that reservation (replaces_earlier "yes"); otherwise the first stays held and the
    answer says a second booking goes to the team as an enquiry. A guest who wanted two bookings is never
    left believing both are held while the first was quietly released."""
    people = _people(adults, children)
    name = re.sub(r"\s+", " ", (name or "").strip())[:120]
    if not name:
        raise StayError("the caller's name is missing")
    own = await _resort_numbers(db)
    caller = _real_phone(caller_number)
    caller = "" if caller in own else caller
    given = _real_phone(phone)
    given = "" if given in own else given
    # On a call the assistant sends phone only when the guest asked to be reached on another number, and
    # the phone server reads that number back digit by digit before the hold, so the guest's choice wins.
    # The caller ID is kept as the alternate number. With no number given, the caller ID is used.
    number = given or caller
    alternate = caller if given and caller and caller != given else None
    if not number:
        raise StayError("no mobile number for the caller: ask for it and call reserve_stay again")

    # One reservation per call: a repeat (or a change of plan) updates it instead of holding twice.
    # When it replaces a different earlier hold, the answer says so, so the caller is never told both are held.
    enquiry = None
    replaced = ""
    if call_id:
        enquiry = (await db.execute(select(Enquiry).where(Enquiry.zoftCallId == call_id).limit(1))).scalar_one_or_none()
    else:
        recent = datetime.now(timezone.utc) - timedelta(minutes=30)
        candidates = (await db.execute(select(Enquiry).where(
            Enquiry.phone == number, Enquiry.preferredCheckIn == stay.enquiry_check_in, Enquiry.createdAt >= recent.replace(tzinfo=None),
        ).limit(5))).scalars().all()
        held = await holds_for(db, [c.id for c in candidates])
        enquiry = next((c for c in candidates if held.get(c.id)), None)
    if enquiry:
        current = (await holds_for(db, [enquiry.id])).get(enquiry.id, [])
        same = (enquiry.preferredCheckIn == stay.enquiry_check_in and enquiry.preferredCheckOut == stay.enquiry_check_out
                and (enquiry.adults or 0) == int(adults or 0) and (enquiry.children or 0) == int(children or 0))
        if current and same:
            return _reserved_answer(stay, adults, children, name, number, [b.room for b in current if b.room], already=True)
        if current:
            replaced = _enquiry_stay_text(enquiry)
            if not _yes(replaces_earlier):
                return {
                    "ok": True, "reserved": False, "secondBooking": True, "stay": stay.text, "held": replaced,
                    "message": (
                        f"NOT RESERVED, SECOND BOOKING: this call already holds rooms for {replaced}, and that "
                        "reservation stays held. If the caller is changing that reservation (other dates, nights, people "
                        "or room), read the change back, and when they agree call reserve_stay again with the same details "
                        "and replaces_earlier \"yes\". If this is a second, separate booking, take an enquiry with "
                        "save_enquiry for it and tell them the team will call to arrange it; their first booking stays held."
                    ),
                }

    # Lock every free room (in id order, so two calls never deadlock), then decide on fresh data:
    # a staff booking or another call that committed meanwhile is seen, and one that comes after
    # waits for these locks and then sees our holds.
    if enquiry:
        await release_holds(db, enquiry.id)
        await db.flush()
    rooms = await free_rooms(db, stay, lock=True)
    picked, _wish = plan_rooms(rooms, people, room_type)
    if not picked:
        await db.rollback()
        answer = await check_availability(db, stay, adults, children, room_type)
        answer["message"] = "NOT RESERVED: " + answer["message"].split(": ", 1)[1]
        answer["reserved"] = False
        return answer

    kind = EnquiryType.DAY_OUTING if stay.day_outing else EnquiryType.ROOM_STAY
    room_text = ", ".join(f"{r.roomNumber} ({getattr(r.roomType, 'name', 'room')})" for r in picked)
    lines = [f"Reservation held by the Zoft AI assistant on a {channel} call: rooms {room_text}.",
             "Unpaid and not confirmed: call the guest to confirm the price and take payment, then convert to a booking."]
    for label, value in (("What for", what_for), ("Language", language), ("Details", details)):
        if (value or "").strip():
            lines.append(f"{label}: {value.strip()[:1000]}")
    notes = "\n".join(lines)
    clean_email = email.strip().lower() if re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", (email or "").strip()) else None

    from app.services.zoft_sync import _guest_for

    values = dict(
        callerName=name, phone=number, alternatePhone=alternate, enquiryType=kind,
        preferredCheckIn=stay.enquiry_check_in, preferredCheckOut=stay.enquiry_check_out,
        adults=int(adults or 0), children=int(children or 0), foodPreference=(food or "").strip()[:500] or None,
        status=EnquiryStatus.FOLLOW_UP, nextFollowUpAt=datetime.now(timezone.utc),
    )
    if enquiry:
        for key, value in values.items():
            setattr(enquiry, key, value)
        if clean_email:
            enquiry.email = clean_email
        enquiry.notes = notes + (f"\n\n{enquiry.notes}" if enquiry.notes and "Reservation held" not in enquiry.notes else "")
    else:
        enquiry = Enquiry(
            **values, email=clean_email, notes=notes,
            source=EnquirySource.AI_CALL if channel == "phone" else EnquirySource.AI_CHAT,
            callDirection=CallDirection.INCOMING, callAt=datetime.now(timezone.utc),
            zoftCallId=call_id or None, guestId=await _guest_for(db, number), takenByUserId=None,
        )
        db.add(enquiry)
        await db.flush()
    for room in picked:
        db.add(InventoryBlock(
            roomId=room.id, start=stay.start, end=stay.end, source=HOLD, expiresAt=None, enquiryId=enquiry.id,
            notes=f"Unpaid reservation: {name}, {people} people (AI phone call)",
        ))
    if channel == "phone" and not enquiry.guestId:
        # A caller whose number is not on the guest list yet becomes a guest (services/call_notes.py).
        from app.services.call_notes import ensure_guest

        enquiry.guestId = await ensure_guest(db, name=name, phone=number, call_id=call_id, language=language)
    await record_audit(db, user_id=None, action="CREATE", entity="Reservation", entity_id=enquiry.id,
                       detail=f"Zoft AI assistant held {room_text} for {name}, {stay.text}, {people} people"
                              + (f" (call {call_id})" if call_id else ""))
    await db.commit()
    answer = _reserved_answer(stay, adults, children, name, number, picked, replaced=replaced)
    return {**answer, "enquiryId": enquiry.id, **({"replaced": replaced} if replaced else {})}


def _spoken(number: str) -> str:
    digits = re.sub(r"\D", "", number)
    local = digits[2:] if digits.startswith("91") and len(digits) == 12 else digits
    return " ".join(local)


def _yes(value: str) -> bool:
    return (value or "").strip().lower().rstrip(".!") in {"yes", "y", "true", "1", "haan", "ha", "aam"}


def _enquiry_stay_text(enquiry: Enquiry) -> str:
    """The earlier reservation on this call, in words: "Thu 31 Dec 2026 to Sun 03 Jan 2027 (3 nights) for 20 adults"."""
    first = enquiry.preferredCheckIn.date() if enquiry.preferredCheckIn else None
    if not first:
        return "the earlier dates"
    day_outing = enquiry.enquiryType == EnquiryType.DAY_OUTING
    nights = max(1, (enquiry.preferredCheckOut.date() - first).days) if enquiry.preferredCheckOut and not day_outing else 1
    return f"{make_stay(first, nights, day_outing).text} for {_people_text(enquiry.adults or 0, enquiry.children or 0)}"


def _reserved_answer(stay: Stay, adults: int, children: int, name: str, number: str, rooms: list[Room],
                     already: bool = False, replaced: str = "") -> dict:
    head = "ALREADY RESERVED" if already else "RESERVED"
    moved = (f"This REPLACES the reservation made earlier in this call ({replaced}): that one is no longer held. "
             "Tell the caller their reservation is moved to these details. ") if replaced else ""
    return {
        "ok": True, "reserved": True, "roomsHeld": len(rooms), "stay": stay.text,
        "message": (
            f"{head} (not confirmed, unpaid): {plan_text(rooms)} held for {name}, "
            f"{_people_text(adults, children)}, {stay.text}. {moved}Tell the caller the rooms are held for them, that the "
            f"booking is confirmed only after payment, and that the team will call them on {_spoken(number)} "
            "to confirm the price and take payment. Do not take card, UPI or bank details, and do not quote prices."
        ),
    }
