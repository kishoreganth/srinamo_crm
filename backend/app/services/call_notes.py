"""What the Zoft AI assistant learned on each phone call (models.AgentCallNote), and what the CRM
does with it.

- note(): every assistant request during a call records the stay it checked, the answer it got,
  and the caller's name, food and language (routers/agent.py). It never breaks the assistant's answer.
- ensure_guest(): a caller who gave their name, calling from a number that is not on the guest list,
  becomes a guest. A number already on the list is never changed, except a guest the assistant added
  earlier on the same call (the caller corrected their name).
- make_missing_enquiries(): after a call ends, and once an enquiry saved on it has had time to arrive,
  a call with no reservation and no saved enquiry becomes a New enquiry from its notes, unless the
  caller gave no details, only asked about a booking they already have, or the group was under the
  resort's minimum (the resort does not take those). Runs with the call sync (zoft_sync.sync_calls).
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AgentCallNote,
    CallDirection,
    Enquiry,
    EnquirySource,
    EnquiryStatus,
    EnquiryType,
    Guest,
    GuestSource,
    ResortProfile,
    VoiceCall,
)
from app.services.audit import record_audit
from app.services.phone import normalize_phone

log = logging.getLogger(__name__)

# Calls that never reach the CRM's call list (tests, other assistants) stop being looked at after this.
NOTE_LOOKBACK = timedelta(days=2)
# The same wait as the new-call email: an enquiry saved at the end of the call arrives within seconds.
ENQUIRY_WAIT = timedelta(minutes=1)
IST = timezone(timedelta(hours=5, minutes=30))

_TITLE = re.compile(r"^(mr|mrs|ms|miss|dr|shri|sri|smt|kumari|sir|madam)\.?$", re.I)
_NOT_NAME = re.compile(r"[^\w\s'.-]", re.UNICODE)

OUTCOME_MADE = "enquiry made"
OUTCOME_HAS = "the call already has an enquiry"
OUTCOME_SMALL = "skipped: group under the resort's minimum"
OUTCOME_EXISTING = "skipped: only about a booking they already have"
OUTCOME_NOTHING = "skipped: no booking details or name given"
OUTCOME_NOT_INBOUND = "skipped: not an incoming call"


# ---- pure helpers (unit-tested) ------------------------------------------------------------------

def call_id_of(call) -> str:
    """The id a call's notes are kept under: the same one reservations use."""
    return ((getattr(call, "ultravoxCallId", "") or getattr(call, "twilioCallSid", "") or "").strip())[:200]


def real_number(raw: str | None) -> str:
    phone = normalize_phone(raw or "")
    return phone if 10 <= len(phone) <= 15 else ""


def clean_name(raw: str | None) -> str:
    name = _NOT_NAME.sub(" ", raw or "")
    return re.sub(r"\s+", " ", name).strip(" .-'")[:120]


def split_name(raw: str | None) -> tuple[str, str]:
    """('Ankit', 'Agarwal') from 'Ankit Agarwal'; titles are dropped ('Mr. Sharma' → ('Sharma', ''));
    an all-lowercase word gets a capital letter."""
    words = [w for w in clean_name(raw).split(" ") if w]
    while len(words) > 1 and _TITLE.match(words[0]):
        words = words[1:]
    if len(words) == 1 and _TITLE.match(words[0]):
        return "", ""
    words = [w[:1].upper() + w[1:] if w.islower() else w for w in words]
    if not words:
        return "", ""
    return words[0][:60], " ".join(words[1:])[:60]


def answer_kind(message: str | None) -> str:
    """'AVAILABLE', 'NOT ACCEPTED', 'NOT RESERVED, SECOND BOOKING' … from the CRM's answer."""
    head = (message or "").split(":", 1)[0].strip()
    return head if head and head.upper() == head else ""


def first_sentence(message: str | None, limit: int = 300) -> str:
    text_ = (message or "").strip()
    cut = re.search(r"(?<=[.!?])\s", text_)
    return (text_[:cut.start()] if cut else text_)[:limit]


def skip_reason(n: AgentCallNote) -> str | None:
    """Why this call should not become an enquiry, or None when it should."""
    if answer_kind(n.answer).startswith("NOT ACCEPTED"):
        return OUTCOME_SMALL
    has_stay = bool(n.checkIn or n.stayText or n.adults or n.children)
    if n.existingBooking and not has_stay:
        return OUTCOME_EXISTING
    if not (has_stay or n.whatFor or n.name):
        return OUTCOME_NOTHING
    return None


def _people(adults: int | None, children: int | None) -> str:
    parts = []
    if adults is not None:
        parts.append(f"{adults} adult{'s' if adults != 1 else ''}")
    if children is not None:
        parts.append(f"{children} child{'ren' if children != 1 else ''}")
    return ", ".join(parts)


def enquiry_fields_from_note(n: AgentCallNote, call: VoiceCall | None, guest_name: str = "") -> dict:
    """CRM Enquiry columns for a call that ended without a reservation or a saved enquiry."""
    from app.services.zoft_sync import _what_for_kind

    what = (n.whatFor or "").strip()
    kind = _what_for_kind(what) if what else EnquiryType.OTHER
    if kind == EnquiryType.OTHER and n.dayOuting is not None:
        kind = EnquiryType.DAY_OUTING if n.dayOuting else EnquiryType.ROOM_STAY
    lines = ["Made by the CRM after the call: the caller did not reserve and no enquiry was saved on the call. "
             "These are the details the assistant checked; confirm them when you call back."]
    checked = ", ".join(x for x in (what, n.stayText, _people(n.adults, n.children)) if x)
    if checked:
        lines.append(f"Checked: {checked}")
    if n.roomType:
        lines.append(f"Room asked for: {n.roomType}")
    if n.answer:
        lines.append(f"Answer the assistant got: {first_sentence(n.answer)}")
    if n.details:
        lines.append(f"Details: {n.details}")
    if n.language:
        lines.append(f"Language: {n.language}")
    summary = (call.summary or call.shortSummary) if call else None
    if summary:
        lines.append(f"Call summary: {summary}")
    name = n.name or (call.customerName if call else None) or guest_name or "Caller"
    return {
        "callerName": name[:200],
        "phone": real_number(n.callerNumber) or normalize_phone(call.fromNumber if call else ""),
        "enquiryType": kind,
        "source": EnquirySource.AI_CALL,
        "preferredCheckIn": n.checkIn,
        "preferredCheckOut": n.checkOut,
        "adults": n.adults if n.adults is not None else 1,
        "children": n.children or 0,
        "foodPreference": n.food or None,
        "notes": "\n".join(lines),
        "callAt": call.startedAt if call else None,
        "durationSeconds": call.durationSec if call else None,
        "zoftCallId": (call.ultravoxCallId or call.twilioCallSid) if call else n.callId,
    }


# ---- database work -------------------------------------------------------------------------------

async def note(db: AsyncSession, call_id: str, caller_number: str = "", **values) -> None:
    """Record what the assistant sent or heard on this call; only the given columns change. No commit.
    A failure is logged and never reaches the assistant."""
    if not call_id:
        return
    number = real_number(caller_number)
    if number:
        values["callerNumber"] = number
    now = datetime.now(timezone.utc)
    stmt = insert(AgentCallNote).values(id=str(uuid.uuid4()), callId=call_id, createdAt=now, updatedAt=now, **values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["callId"], set_={**{k: stmt.excluded[k] for k in values}, "updatedAt": now},
    )
    try:
        async with db.begin_nested():
            await db.execute(stmt)
    except Exception:
        log.exception("could not note the assistant's request for call %s", call_id)


async def _resort_numbers(db: AsyncSession) -> set[str]:
    row = await db.get(ResortProfile, "default")
    return {n for n in [normalize_phone(row.phone if row else "")] if n}


async def ensure_guest(db: AsyncSession, *, name: str, phone: str, call_id: str = "", language: str = "") -> str | None:
    """The guest for this number: an existing one (unchanged), or a new one with this name. No commit.
    None when there is no usable name or number (or it is the resort's own number)."""
    from app.services.existing_bookings import _digits_col, last10

    first, last = split_name(name)
    number = real_number(phone)
    if not first or not number or number in await _resort_numbers(db):
        return None
    ten = last10(number)
    # Two requests for one new number at once (a retry) must not add the guest twice.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"guest:{ten}"})
    row = None
    if call_id:
        row = (await db.execute(select(AgentCallNote).where(AgentCallNote.callId == call_id))).scalar_one_or_none()
    existing = (await db.execute(
        select(Guest).where(_digits_col(Guest.phone) == ten, Guest.deletedAt.is_(None)).order_by(Guest.createdAt).limit(1)
    )).scalar_one_or_none()
    if existing:
        if row is not None and row.guestId == existing.id and (existing.firstName, existing.lastName) != (first, last):
            # Added on this same call: the caller has since given or corrected their full name.
            existing.firstName, existing.lastName = first, last
        return existing.id
    when = datetime.now(IST).strftime("%d %b %Y")
    guest = Guest(
        firstName=first, lastName=last, phone=number, source=GuestSource.PHONE,
        preferredLanguage="ta" if "tamil" in (language or "").lower() else "en",
        notes=f"Added by the Zoft AI assistant from a phone call on {when}.",
    )
    db.add(guest)
    await db.flush()
    if row is not None:
        row.guestId = guest.id
    await record_audit(db, user_id=None, action="CREATE", entity="Guest", entity_id=guest.id,
                       detail="Added by the Zoft AI assistant from a phone call" + (f" (call {call_id})" if call_id else ""))
    log.info("assistant added guest %s for caller …%s", guest.id, ten[-4:])
    return guest.id


async def _guest_name(db: AsyncSession, guest_id: str | None) -> str:
    guest = await db.get(Guest, guest_id) if guest_id else None
    return f"{guest.firstName} {guest.lastName}".strip() if guest else ""


async def make_missing_enquiries(db: AsyncSession, now: datetime | None = None) -> dict:
    """Turn ended calls that have no reservation and no saved enquiry into New enquiries. Commits."""
    from app.services.zoft_sync import _guest_for, call_ended

    now = now or datetime.now(timezone.utc)
    notes = (await db.execute(select(AgentCallNote).where(
        AgentCallNote.outcome.is_(None), AgentCallNote.createdAt >= now - NOTE_LOOKBACK,
    ).order_by(AgentCallNote.createdAt))).scalars().all()
    made = skipped = 0
    for n in notes:
        call = (await db.execute(select(VoiceCall).where(
            (VoiceCall.ultravoxCallId == n.callId) | (VoiceCall.twilioCallSid == n.callId)
        ).limit(1))).scalar_one_or_none()
        if call is None or not call_ended(call, now):
            continue
        touched = call.zoftUpdatedAt or call.startedAt
        if touched and now - touched < ENQUIRY_WAIT:
            continue
        if call.direction != "inbound":
            n.outcome = OUTCOME_NOT_INBOUND
            skipped += 1
            continue
        ids = [i for i in {call.ultravoxCallId, call.twilioCallSid, n.callId} if i]
        has = call.enquiryId or (await db.execute(
            select(Enquiry.id).where(Enquiry.zoftCallId.in_(ids)).limit(1)
        )).scalar_one_or_none()
        if has:
            call.enquiryId = call.enquiryId or has
            n.outcome = OUTCOME_HAS
            continue
        reason = skip_reason(n)
        if reason:
            n.outcome = reason
            skipped += 1
            continue
        fields = enquiry_fields_from_note(n, call)
        guest_id = n.guestId or await _guest_for(db, fields["phone"])
        if not guest_id and n.name:
            guest_id = await ensure_guest(db, name=n.name, phone=fields["phone"], call_id=n.callId, language=n.language or "")
        if fields["callerName"] == "Caller" and guest_id:
            fields["callerName"] = (await _guest_name(db, guest_id)) or "Caller"
        enquiry = Enquiry(
            **fields, callDirection=CallDirection.INCOMING, status=EnquiryStatus.NEW,
            nextFollowUpAt=now, takenByUserId=None, guestId=guest_id,
        )
        try:
            async with db.begin_nested():
                db.add(enquiry)
                await db.flush()
        except IntegrityError:
            continue
        call.enquiryId = enquiry.id
        call.guestId = call.guestId or guest_id
        n.enquiryId = enquiry.id
        n.outcome = OUTCOME_MADE
        await record_audit(db, user_id=None, action="CREATE", entity="Enquiry", entity_id=enquiry.id,
                           detail=f"Made after call {call.zoftCallId}: no reservation and no enquiry saved on the call")
        made += 1
    await db.commit()
    return {"enquiriesMadeFromCalls": made, **({"callsNotMadeEnquiries": skipped} if skipped else {})}


async def adopt_saved_enquiry(db: AsyncSession, mine: Enquiry, fields: dict) -> bool:
    """An enquiry the assistant saved arrived for a call the CRM already made an enquiry for: the saved
    details (read back to the caller) replace the ones the CRM guessed. True when `mine` was made here."""
    made_here = (await db.execute(
        select(func.count()).select_from(AgentCallNote).where(AgentCallNote.enquiryId == mine.id)
    )).scalar()
    if not made_here:
        return False
    for key in ("callerName", "email", "enquiryType", "preferredCheckIn", "preferredCheckOut", "adults", "children", "foodPreference"):
        value = fields.get(key)
        if value in (None, "") or (key == "callerName" and value == "Caller"):
            continue
        setattr(mine, key, value)
    return True
