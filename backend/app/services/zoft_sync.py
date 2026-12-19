"""Pull the Zoft AI assistant's enquiries, calls, transcripts and recordings into the CRM.

Runs from the worker (enquiries every 2 minutes, calls and recordings every 5) and from the
admin "Sync now" button. Safe to run again at any time: rows are matched on Zoft ids, nothing
is deleted, and a second run of the same job waits its turn behind a Postgres advisory lock.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import (
    CallDirection,
    Enquiry,
    EnquirySource,
    EnquiryStatus,
    EnquiryType,
    Guest,
    SyncRun,
    SyncState,
    VoiceCall,
    VoiceCallLeg,
)
from app.services.audit import record_audit
from app.services.phone import normalize_phone
from app.services.zoft import ZoftClient, ZoftError, cells

# Fixed advisory-lock keys, one per job, so a slow recording copy never blocks new enquiries.
LOCKS = {"zoft_enquiries": 730_118_001, "zoft_calls": 730_118_002}
RECORDINGS_PER_RUN = 5
ZOFT_HISTORY_WINDOW = 200  # Zoft's call list returns the latest 200 calls per assistant
SYNC_RUN_KEEP_DAYS = 180
MAX_RECORDING_ATTEMPTS = 8  # about 40 minutes of 5-minute runs
ENDED = re.compile(r"completed|ended|hangup|hang-up|failed|busy|no-answer|canceled|cancelled", re.I)
NO_AUDIO = re.compile(r"failed|busy|no-answer|canceled|cancelled", re.I)
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

WHAT_FOR = {
    "farm stay": EnquiryType.ROOM_STAY,
    "day outing": EnquiryType.DAY_OUTING,
    "wedding": EnquiryType.EVENT,
    "event": EnquiryType.EVENT,
    "party": EnquiryType.EVENT,
    "corporate retreat": EnquiryType.EVENT,
    "other": EnquiryType.OTHER,
}


# ---- pure helpers (unit-tested) ------------------------------------------------------------------

def parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _count(value: Any) -> int | None:
    digits = re.sub(r"[^0-9]", "", _text(value))
    return int(digits) if digits else None


def enquiry_fields(row: dict) -> dict:
    """CRM Enquiry columns for one row of the Zoft table "Enquiries and booking requests"."""
    c = cells(row)
    what_for = _text(c.get("What for"))
    kind = WHAT_FOR.get(what_for.lower(), EnquiryType.OTHER)
    came_from = _text(c.get("Came from"))
    source = EnquirySource.AI_CALL if came_from.lower().startswith("phone") else EnquirySource.AI_CHAT

    check_in = None
    wanted = _text(c.get("Date wanted"))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", wanted):
        try:
            check_in = datetime.fromisoformat(wanted).replace(tzinfo=timezone.utc)
        except ValueError:
            check_in = None
    days = _count(c.get("Number of days"))
    check_out = None
    if check_in and days:
        # The CRM counts 10 Dec to 12 Dec as 2 days; a one-day outing starts and ends the same day.
        check_out = check_in if kind == EnquiryType.DAY_OUTING and days <= 1 else check_in + timedelta(days=days)

    adults = _count(c.get("Adults"))
    children = _count(c.get("Children"))
    if adults is None and children is None:
        adults = _count(c.get("Number of guests"))
    email = _text(c.get("Email"))

    extras = []
    if what_for:
        extras.append(f"What for: {what_for}")
    if days:
        extras.append(f"Days asked: {days}")
    language = _text(c.get("Language"))
    if language:
        extras.append(f"Language: {language}")
    extras.append(f"Taken by the Zoft AI assistant ({came_from.lower() or 'unknown channel'}).")
    details = _text(c.get("Details"))
    notes = "\n".join([details, *extras] if details else extras)

    return {
        "callerName": (_text(c.get("Name")) or "Caller")[:200],
        "phone": normalize_phone(_text(c.get("Phone"))),
        "email": email if EMAIL.match(email) else None,
        "enquiryType": kind,
        "source": source,
        "preferredCheckIn": check_in,
        "preferredCheckOut": check_out,
        "adults": adults if adults is not None else 1,
        "children": children or 0,
        "foodPreference": _text(c.get("Food preference")) or None,
        "notes": notes,
        "callAt": parse_time(row.get("created")),
        "zoftRecordId": str(row["id"]),
        "zoftCallId": _text(c.get("Call ID")) or None,
    }


def zoft_record(raw: dict) -> dict:
    """Zoft's call record kept for audits, minus the transcript (stored on its own), internal ids,
    costs and short-lived links."""
    drop = {"conversation", "ownerUserId", "recordedAudioUrl", "legacyId"}
    hidden = re.compile(r"cost|price|url|token|secret", re.I)
    out = {k: v for k, v in raw.items() if k not in drop}
    data = raw.get("collectedData")
    if isinstance(data, str) and data.strip():
        try:
            data = json.loads(data)
        except ValueError:
            data = None
    if isinstance(data, dict):
        out["collectedData"] = {k: v for k, v in data.items() if not hidden.search(k)}
    else:
        out.pop("collectedData", None)
    return out


def call_fields(raw: dict, agent_id: str | None = None) -> dict:
    """VoiceCall columns for one Zoft call-history row. Cost fields are left behind."""
    def opt(key: str) -> str | None:
        return _text(raw.get(key)) or None

    def whole(key: str) -> int | None:
        value = raw.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    number = lambda key: normalize_phone(opt(key)) or None  # noqa: E731
    return {
        "zoftCallId": str(raw["id"]),
        "ultravoxCallId": opt("ultravoxCallId"),
        "twilioCallSid": opt("twilioCallSid"),
        "direction": opt("direction") or "unknown",
        "agentId": opt("agentId") or agent_id,
        "agentVersionId": opt("agentVersionId"),
        "fromNumber": number("fromNumber"),
        "toNumber": number("toNumber"),
        "customerName": opt("customerName"),
        "startedAt": parse_time(raw.get("createdAt")),
        "durationSec": whole("durationInSec"),
        "billedSec": whole("billedSec"),
        "status": opt("twilioCallStatus") or opt("uvCallStatus"),
        "carrierStatus": opt("twilioCallStatus"),
        "aiStatus": opt("uvCallStatus"),
        "telephonyProvider": opt("telephonyProvider"),
        "handledBy": opt("handledBy"),
        "callbackCount": int(raw.get("callbackCount") or 0),
        "shortSummary": opt("shortSummary"),
        "summary": opt("summary"),
        "transcript": opt("conversation"),
        "sentiment": opt("sentimentReport"),
        "zoftUpdatedAt": parse_time(raw.get("updatedAt")),
        "zoftRecord": zoft_record(raw),
    }


def leg_fields(raw: dict) -> dict:
    """VoiceCallLeg columns for one Zoft call-back or Dialer leg."""
    def opt(key: str) -> str | None:
        return _text(raw.get(key)) or None

    transcript = raw.get("transcript")
    return {
        "zoftLegId": str(raw["id"]),
        "kind": opt("kind"),
        "provider": opt("provider"),
        "staffName": opt("userName"),
        "fromNumber": normalize_phone(opt("fromNumber")) or None,
        "toNumber": normalize_phone(opt("toNumber")) or None,
        "status": opt("status"),
        "startedAt": parse_time(raw.get("startedAt")),
        "answeredAt": parse_time(raw.get("answeredAt")),
        "endedAt": parse_time(raw.get("endedAt")),
        "durationSec": raw.get("durationSec") if isinstance(raw.get("durationSec"), int) else None,
        "summary": opt("summary"),
        "shortSummary": opt("shortSummary"),
        "transcript": transcript if isinstance(transcript, list) else [],
        "recordingUrl": opt("recordingUrl") if raw.get("hasRecording") or raw.get("recordingUrl") else None,
    }


_LINE = re.compile(r"^(agent|assistant|ai|user|caller|guest|customer)\s*:\s*(.*)$", re.I)


def _entries(text: str | None) -> list[dict] | None:
    if not text or not text.strip().startswith("["):
        return None
    try:
        entries = json.loads(text)
    except ValueError:
        return None
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else None


def _body(entry: dict) -> str:
    content = entry.get("content")
    return (content if isinstance(content, str) else ("" if content is None else json.dumps(content))).strip()


_HELD = {
    "phone_digits": "waiting for the caller to confirm the phone number",
    "phone_digits_slow": "waiting for the caller to confirm the phone number",
    "phone_partial": "waiting for the rest of the phone number",
    "name": "waiting for the caller to confirm the name",
    "email_style": "waiting for the caller to confirm the email",
    "email_styles_explain": "waiting for the caller to confirm the email",
    "email_letter": "waiting for the caller to confirm the email",
    "email_words": "waiting for the caller to confirm the email",
    "email_phrase": "waiting for the caller to confirm the email",
}


def _outcome(result: str | None) -> dict:
    """What happened to one tool call, from the reply the assistant got back."""
    if result is None:
        return {"status": "unknown", "note": "No reply before the call ended"}
    text = result.strip()
    if text.startswith("GUIDANCE"):
        topic = ""
        for line in text.splitlines()[1:]:
            if line.lower().startswith("topic:"):
                topic = line.split(":", 1)[1].strip()
                break
        if topic == "field_rejected":
            field = next((l.split(":", 1)[1].strip() for l in text.splitlines() if l.lower().startswith("field:")), "a value")
            return {"status": "held", "note": f"Not done: the caller said the {field} was wrong"}
        return {"status": "held", "note": "Not done: " + _HELD.get(topic, "waiting for the caller to confirm")}
    low = text.lower()
    if any(w in low for w in ("failed", "error", "not supported", "unknown platform tool", "do not read this message")):
        return {"status": "failed", "note": "The tool failed"}
    return {"status": "done", "note": "Done"}


def _tool_steps(entries: list[dict]) -> list[tuple[int, str, dict]]:
    """(index, body, outcome) for each tool call, paired with the reply that followed it."""
    steps = []
    for i, entry in enumerate(entries):
        if str(entry.get("role") or "").lower() != "tool_call":
            continue
        result = None
        for later in entries[i + 1:]:
            role = str(later.get("role") or "").lower()
            if role == "tool_call":
                break
            if role == "tool_result":
                result = _body(later)
                break
        steps.append((i, _body(entry), _outcome(result)))
    return steps


def _is_save(body: str) -> bool:
    return "what_for" in body and "date_wanted" in body


def transcript_turns(text: str | None) -> list[dict]:
    """Staff-readable turns from a Zoft transcript: [{who: agent|guest|note, text}].

    Zoft stores either JSON ([{role, content}], phone calls) or "Agent: …" / "User: …" lines.
    The system's opening cue and the tools' internal guidance are left out; a save attempt
    becomes a short note saying whether it went through.
    """
    if not text or not text.strip():
        return []
    turns: list[dict] = []
    entries = _entries(text)
    if entries is not None:
        saves = {i: outcome for i, body, outcome in _tool_steps(entries) if _is_save(body)}
        for i, entry in enumerate(entries):
            role = str(entry.get("role") or "").lower()
            body = _body(entry)
            if role in ("agent", "assistant") and body:
                turns.append({"who": "agent", "text": body})
            elif role == "user" and body and not body.startswith("(New Call)"):
                turns.append({"who": "guest", "text": body})
            elif i in saves:
                status = saves[i]["status"]
                note = {
                    "done": "The assistant saved the enquiry.",
                    "held": f"The assistant tried to save the enquiry. {saves[i]['note']}.",
                    "failed": "The assistant tried to save the enquiry, but it failed.",
                }.get(status, "The assistant tried to save the enquiry.")
                turns.append({"who": "note", "text": note})
        return turns
    for line in text.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        m = _LINE.match(line)
        if m:
            who = "agent" if m.group(1).lower() in ("agent", "assistant", "ai") else "guest"
            turns.append({"who": who, "text": m.group(2)})
        elif turns and turns[-1]["who"] != "note":
            turns[-1]["text"] += f" {line}"
        else:
            turns.append({"who": "note", "text": line})
    return turns


def transcript_actions(text: str | None) -> list[dict]:
    """What the assistant did with its tools during the call, in order:
    [{what, details, outcome: {status: done|held|failed|unknown, note}}].
    Only the assistant's own requests are shown; the tools' internal guidance is turned into a short note."""
    actions: list[dict] = []
    for _i, body, outcome in _tool_steps(_entries(text) or []):
        try:
            details = json.loads(body)
        except ValueError:
            details = body
        keys = set(details) if isinstance(details, dict) else set()
        if {"what_for", "date_wanted"} & keys or {"name", "number_of_days"} <= keys:
            what = "Saved the enquiry"
        elif keys and keys <= {"phone_number", "phone"}:
            what = "Checked the phone number"
        else:
            what = "Used a tool"
        actions.append({"what": what, "details": details, "outcome": outcome})
    return actions


def _what_for_kind(raw: str) -> EnquiryType:
    text = raw.strip().lower()
    if text in WHAT_FOR:
        return WHAT_FOR[text]
    if any(w in text for w in ("day", "outing", "picnic", "visit")):
        return EnquiryType.DAY_OUTING
    if any(w in text for w in ("stay", "night")):
        return EnquiryType.ROOM_STAY
    if any(w in text for w in ("wedding", "marriage", "party", "birthday", "corporate", "retreat", "event")):
        return EnquiryType.EVENT
    return EnquiryType.OTHER


def last_save_attempt(transcript: str | None) -> dict | None:
    """The details the assistant last tried to save on this call (saved or not)."""
    for action in reversed(transcript_actions(transcript)):
        if action["what"] == "Saved the enquiry" and isinstance(action["details"], dict):
            return action["details"]
    return None


def enquiry_fields_from_call(call: VoiceCall, attempt: dict | None, customer_number: str | None) -> dict:
    """CRM Enquiry columns for a call that has no saved enquiry, pre-filled from what the assistant heard.
    The call's caller ID wins over any number the assistant typed."""
    a = attempt or {}
    what_for = _text(a.get("what_for"))
    kind = _what_for_kind(what_for) if what_for else EnquiryType.OTHER
    check_in = None
    wanted = _text(a.get("date_wanted"))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", wanted):
        try:
            check_in = datetime.fromisoformat(wanted).replace(tzinfo=timezone.utc)
        except ValueError:
            check_in = None
    days = _count(a.get("number_of_days"))
    check_out = None
    if check_in and days:
        check_out = check_in if kind == EnquiryType.DAY_OUTING and days <= 1 else check_in + timedelta(days=days)
    adults = _count(a.get("adults"))
    children = _count(a.get("children"))
    if adults is None and children is None:
        adults = _count(a.get("number_of_guests"))
    email = _text(a.get("email"))
    lines = [_text(a.get("details"))] if _text(a.get("details")) else []
    if what_for:
        lines.append(f"What for: {what_for}")
    if wanted and not check_in:
        lines.append(f"Date the guest mentioned: {wanted}")
    if days:
        lines.append(f"Days asked: {days}")
    if _text(a.get("language")):
        lines.append(f"Language: {_text(a.get('language'))}")
    summary = call.summary or call.shortSummary
    if summary:
        lines.append(f"Call summary: {summary}")
    lines.append("Created by staff from the AI call: the assistant did not save it, so check the details." if attempt
                 else "Created by staff from the AI call: the assistant collected no details, see the transcript.")
    return {
        "callerName": (_text(a.get("name")) or call.customerName or "Caller")[:200],
        "phone": normalize_phone(customer_number or _text(a.get("phone"))),
        "email": email if EMAIL.match(email) else None,
        "enquiryType": kind,
        "source": EnquirySource.AI_CALL,
        "preferredCheckIn": check_in,
        "preferredCheckOut": check_out,
        "adults": adults if adults is not None else 1,
        "children": children or 0,
        "foodPreference": _text(a.get("food_preference")) or None,
        "notes": "\n".join(lines),
        "callAt": call.startedAt,
        "durationSeconds": call.durationSec,
        "zoftCallId": call.ultravoxCallId or call.twilioCallSid,
    }


def call_ended(call: VoiceCall, now: datetime) -> bool:
    if call.status and ENDED.search(call.status):
        return True
    # No final status yet: a call Zoft hasn't touched for 15 minutes is over.
    touched = call.zoftUpdatedAt or call.startedAt
    return bool(touched and now - touched > timedelta(minutes=15))


# ---- database work -------------------------------------------------------------------------------

async def _guest_for(db: AsyncSession, phone: str | None) -> str | None:
    if not phone:
        return None
    rows = (await db.execute(
        select(Guest.id).where(Guest.phone == phone, Guest.deletedAt.is_(None)).limit(2)
    )).scalars().all()
    return rows[0] if len(rows) == 1 else None


async def sync_enquiries(db: AsyncSession, client: ZoftClient) -> dict:
    known = set((await db.execute(select(Enquiry.zoftRecordId).where(Enquiry.zoftRecordId.is_not(None)))).scalars())
    rows = await client.enquiry_rows(known)
    created = 0
    for row in reversed(rows):  # oldest first, so the list reads in call order
        if not row.get("id") or row["id"] in known:
            continue
        fields = enquiry_fields(row)
        if fields["zoftCallId"]:
            # The assistant already made this call's enquiry when it held rooms (reservations.py):
            # adopt the Zoft row instead of adding a second enquiry for the same call.
            mine = (await db.execute(select(Enquiry).where(
                Enquiry.zoftCallId == fields["zoftCallId"], Enquiry.zoftRecordId.is_(None),
            ).limit(1))).scalar_one_or_none()
            if mine:
                mine.zoftRecordId = row["id"]
                from app.services.call_notes import adopt_saved_enquiry

                await adopt_saved_enquiry(db, mine, fields)
                if fields.get("notes"):
                    mine.notes = f"{mine.notes}\n\nAlso saved as an enquiry by the assistant:\n{fields['notes']}" if mine.notes else fields["notes"]
                known.add(row["id"])
                continue
        enquiry = Enquiry(
            **fields,
            callDirection=CallDirection.INCOMING,
            status=EnquiryStatus.NEW,
            nextFollowUpAt=datetime.now(timezone.utc),
            takenByUserId=None,
        )
        enquiry.guestId = await _guest_for(db, fields["phone"])
        if not enquiry.guestId and fields["source"] == EnquirySource.AI_CALL and fields["callerName"] != "Caller":
            # A caller whose number is not on the guest list yet becomes a guest (services/call_notes.py).
            from app.services.call_notes import ensure_guest

            enquiry.guestId = await ensure_guest(db, name=fields["callerName"], phone=fields["phone"],
                                                 call_id=fields["zoftCallId"] or "", language="")
        if fields["zoftCallId"]:
            call = (await db.execute(select(VoiceCall).where(or_(
                VoiceCall.ultravoxCallId == fields["zoftCallId"],
                VoiceCall.twilioCallSid == fields["zoftCallId"],
            )).limit(1))).scalar_one_or_none()
        else:
            call = None
        try:
            async with db.begin_nested():
                db.add(enquiry)
                await db.flush()
        except IntegrityError:
            continue  # another run saved it first
        if call:
            call.enquiryId = enquiry.id
            enquiry.durationSeconds = call.durationSec
            if not call.guestId:
                call.guestId = enquiry.guestId
        await record_audit(db, user_id=None, action="CREATE", entity="Enquiry", entity_id=enquiry.id,
                           detail=f"From the Zoft AI assistant (row {row['id']})")
        known.add(row["id"])
        created += 1
    await db.commit()
    return {"enquiriesCreated": created, "rowsRead": len(rows)}


async def _sync_legs(db: AsyncSession, client: ZoftClient, call: VoiceCall) -> int:
    """Copy this call's call-back / Dialer legs. Returns how many were new or changed."""
    changed = 0
    for raw in await client.legs(call.agentId or client.agents[0], call.zoftCallId):
        if not raw.get("id"):
            continue
        fields = leg_fields(raw)
        leg = (await db.execute(select(VoiceCallLeg).where(VoiceCallLeg.zoftLegId == fields["zoftLegId"]))).scalar_one_or_none()
        is_new = leg is None
        if is_new:
            leg = VoiceCallLeg(zoftLegId=fields["zoftLegId"], callId=call.id)
        before = {k: getattr(leg, k) for k in fields} if not is_new else None
        for key, value in fields.items():
            setattr(leg, key, value)
        if leg.recordingState in (None, "NONE") and leg.recordingUrl:
            leg.recordingState = "PENDING"
        if not is_new and before == {k: getattr(leg, k) for k in fields}:
            continue
        try:
            async with db.begin_nested():
                if is_new:
                    db.add(leg)
                await db.flush()
        except IntegrityError:
            continue
        changed += 1
        if is_new:
            who = leg.staffName or "staff"
            await record_audit(db, user_id=None, action="CREATE", entity="VoiceCall", entity_id=call.id,
                               detail=f"Call-back by {who} copied from Zoft ({leg.status or 'unknown status'})")
    return changed


async def sync_calls(db: AsyncSession, client: ZoftClient) -> dict:
    settings = get_settings()
    created = updated = legs_changed = 0
    seen: set[str] = set()
    full_windows: list[str] = []
    recent = datetime.now(timezone.utc) - timedelta(hours=2)
    for agent_id in client.agents:
        rows = await client.list_calls(agent_id)
        if len(rows) >= ZOFT_HISTORY_WINDOW:
            full_windows.append(agent_id)
        for raw in rows:
            if not raw.get("id"):
                continue
            fields = call_fields(raw, agent_id)
            if fields["direction"] == "playground" and not settings.ZOFT_SYNC_TEST_CALLS:
                continue
            seen.add(fields["zoftCallId"])
            call = (await db.execute(select(VoiceCall).where(VoiceCall.zoftCallId == fields["zoftCallId"]))).scalar_one_or_none()
            unchanged = bool(
                call and call.zoftUpdatedAt and fields["zoftUpdatedAt"] and call.zoftUpdatedAt >= fields["zoftUpdatedAt"]
                and (call.callbackCount or 0) == fields["callbackCount"]
                and call.zoftRecord is not None  # rows copied before the full record was kept are filled in once
            )
            if unchanged:
                # Legs change on their own (ringing → completed, recording ready): look again while they're new.
                if fields["callbackCount"]:
                    fresh = (await db.execute(select(func.count()).select_from(VoiceCallLeg).where(
                        VoiceCallLeg.callId == call.id, VoiceCallLeg.updatedAt >= recent))).scalar()
                    if fresh:
                        legs_changed += await _sync_legs(db, client, call)
                continue
            is_new = call is None
            if is_new:
                call = VoiceCall(zoftCallId=fields["zoftCallId"], direction=fields["direction"])
            for key, value in fields.items():
                setattr(call, key, value)
            if not call.enquiryId:
                ids = [i for i in (call.ultravoxCallId, call.twilioCallSid) if i]
                if ids:
                    enquiry = (await db.execute(select(Enquiry).where(Enquiry.zoftCallId.in_(ids)).limit(1))).scalar_one_or_none()
                    if enquiry:
                        call.enquiryId = enquiry.id
                        enquiry.durationSeconds = call.durationSec
                        call.guestId = call.guestId or enquiry.guestId
            if not call.guestId:
                call.guestId = await _guest_for(db, call.fromNumber)
            if call.status and NO_AUDIO.search(call.status) and not call.durationSec and call.recordingState == "PENDING":
                call.recordingState = "NONE"
            try:
                async with db.begin_nested():
                    if is_new:
                        db.add(call)
                    await db.flush()
            except IntegrityError:
                continue
            if is_new:
                created += 1
                await record_audit(db, user_id=None, action="CREATE", entity="VoiceCall", entity_id=call.id,
                                   detail=f"From Zoft (call {call.zoftCallId}, {call.direction})")
            else:
                updated += 1
            if call.callbackCount:
                legs_changed += await _sync_legs(db, client, call)
    await db.commit()
    present = set((await db.execute(select(VoiceCall.zoftCallId).where(VoiceCall.zoftCallId.in_(seen)))).scalars()) if seen else set()
    result = {
        "callsCreated": created,
        "callsUpdated": updated,
        "legsChanged": legs_changed,
        "callsSeen": len(seen),
        "callsMissing": len(seen - present),  # should always be 0
    }
    # Calls that ended with no reservation and no saved enquiry become enquiries (services/call_notes.py),
    # before the new-call email goes out, so the email links to the enquiry.
    from app.services.call_notes import make_missing_enquiries

    made = await make_missing_enquiries(db)
    result.update({k: v for k, v in made.items() if v})
    if full_windows:
        # Zoft only lists each assistant's latest 200 calls: older ones may have scrolled past unseen.
        result["warning"] = f"Zoft returned its full window of {ZOFT_HISTORY_WINDOW} calls for {len(full_windows)} assistant(s); calls older than that are not listed by Zoft"
    return result


async def _store(content: bytes):
    from app.services.recordings import store_synced_recording
    return await store_synced_recording(content)


async def copy_recordings(db: AsyncSession, client: ZoftClient, limit: int = RECORDINGS_PER_RUN) -> dict:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    waiting = (await db.execute(
        select(VoiceCall).where(VoiceCall.recordingState == "PENDING").order_by(VoiceCall.startedAt.desc()).limit(50)
    )).scalars().all()
    stored = tried = 0
    for call in waiting:
        if tried >= limit:
            break
        if not call_ended(call, now):
            continue
        tried += 1
        call.recordingAttempts = (call.recordingAttempts or 0) + 1
        try:
            url = await client.recording_url(call.agentId or client.agents[0], call.zoftCallId)
            if not url:
                call.recordingError = "Zoft has no recording for this call yet"
                if call.recordingAttempts >= MAX_RECORDING_ATTEMPTS:
                    call.recordingState = "NONE"
                await db.commit()
                continue
            content = await client.download(url, settings.ZOFT_RECORDING_MAX_BYTES)
            filename, mime, size = await _store(content)
        except (ZoftError, ValueError, OSError) as exc:
            call.recordingError = str(exc)[:500]
            if call.recordingAttempts >= MAX_RECORDING_ATTEMPTS:
                call.recordingState = "FAILED"
            await db.commit()
            continue
        call.recordingFilename, call.recordingMime, call.recordingBytes = filename, mime, size
        call.recordingState = "STORED"
        call.recordingError = None
        await record_audit(db, user_id=None, action="UPLOAD", entity="VoiceCall", entity_id=call.id,
                           detail=f"Recording copied from Zoft ({mime}, {size} bytes)")
        await db.commit()
        stored += 1

    legs = (await db.execute(
        select(VoiceCallLeg).where(VoiceCallLeg.recordingState == "PENDING", VoiceCallLeg.recordingUrl.is_not(None))
        .order_by(VoiceCallLeg.createdAt.desc()).limit(limit)
    )).scalars().all()
    for leg in legs:
        leg.recordingAttempts = (leg.recordingAttempts or 0) + 1
        try:
            content = await client.download(leg.recordingUrl, settings.ZOFT_RECORDING_MAX_BYTES)
            filename, mime, size = await _store(content)
        except (ZoftError, ValueError, OSError) as exc:
            leg.recordingError = str(exc)[:500]
            if leg.recordingAttempts >= MAX_RECORDING_ATTEMPTS:
                leg.recordingState = "FAILED"
            await db.commit()
            continue
        leg.recordingFilename, leg.recordingMime, leg.recordingBytes = filename, mime, size
        leg.recordingState = "STORED"
        leg.recordingError = None
        await record_audit(db, user_id=None, action="UPLOAD", entity="VoiceCall", entity_id=leg.callId,
                           detail=f"Call-back recording copied from Zoft ({mime}, {size} bytes)")
        await db.commit()
        stored += 1
    left = (await db.execute(select(func.count()).select_from(VoiceCall).where(VoiceCall.recordingState == "PENDING"))).scalar() or 0
    left += (await db.execute(select(func.count()).select_from(VoiceCallLeg).where(VoiceCallLeg.recordingState == "PENDING"))).scalar() or 0
    return {"recordingsStored": stored, "recordingsWaiting": left}


async def _save_state(db: AsyncSession, name: str, result: dict, error: str | None) -> None:
    now = datetime.now(timezone.utc)
    state = await db.get(SyncState, name)
    if not state:
        state = SyncState(name=name)
        db.add(state)
    state.lastRunAt = now
    state.lastResult = result
    state.lastError = error
    if not error:
        state.lastSuccessAt = now
    await db.commit()


def _did_something(result: dict) -> bool:
    keys = ("enquiriesCreated", "callsCreated", "callsUpdated", "legsChanged", "recordingsStored", "callsMissing",
            "callAlertsQueued", "callAlertError")
    return any(result.get(k) for k in keys) or "warning" in result


async def _save_run(db: AsyncSession, job: str, started: datetime, result: dict, error: str | None, user_id: str | None) -> None:
    """Keep a row for each run that changed something, failed, warned or was started by hand."""
    if error or user_id or _did_something(result):
        db.add(SyncRun(job=job, startedAt=started, finishedAt=datetime.now(timezone.utc),
                       triggeredByUserId=user_id, result=result, error=error))
    cutoff = datetime.now(timezone.utc) - timedelta(days=SYNC_RUN_KEEP_DAYS)
    await db.execute(delete(SyncRun).where(SyncRun.startedAt < cutoff))
    await db.commit()


async def run_job(db: AsyncSession, job: str, *, client: ZoftClient | None = None, user_id: str | None = None) -> dict:
    """Run one sync job ('zoft_enquiries' or 'zoft_calls'). Returns what it did, or why it didn't run."""
    settings = get_settings()
    if not settings.ZOFT_SYNC_ENABLED and user_id is None:
        return {"skipped": "ZOFT_SYNC_ENABLED is false"}
    key = LOCKS[job]
    async with db.bind.connect() as lock_conn:
        got = (await lock_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key})).scalar()
        if not got:
            return {"skipped": "already running"}
        try:
            started = datetime.now(timezone.utc)
            result: dict = {}
            error = None
            try:
                own = client is None
                zc = client or ZoftClient()
                try:
                    if job == "zoft_enquiries":
                        result.update(await sync_enquiries(db, zc))
                    else:
                        result.update(await sync_calls(db, zc))
                        result.update(await copy_recordings(db, zc))
                finally:
                    if own:
                        await zc.__aexit__(None, None, None)
            except ZoftError as exc:
                await db.rollback()
                error = str(exc)[:500]
            except Exception as exc:  # shown on the admin status card instead of only in worker logs
                await db.rollback()
                error = f"{exc.__class__.__name__}: {exc}"[:500]
            if user_id:
                await record_audit(db, user_id=user_id, action="SYNC_NOW", entity="SyncState", entity_id=job,
                                   detail=error or json.dumps(result))
            if not error:
                try:
                    from app.services.crm_emails import queue_call_alerts
                    alerts = await queue_call_alerts(db)
                    if alerts:
                        result["callAlertsQueued"] = alerts
                except Exception as exc:  # an email problem must not mark the sync as failed
                    await db.rollback()
                    result["callAlertError"] = f"{exc.__class__.__name__}: {exc}"[:300]
            await _save_state(db, job, result, error)
            await _save_run(db, job, started, result, error, user_id)
            return {**result, **({"error": error} if error else {})}
        finally:
            await lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
            await lock_conn.commit()
