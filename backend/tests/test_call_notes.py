"""Per-call notes from the AI assistant (services/call_notes.py): a new caller who gives their name
becomes a guest, and a call that ends without a reservation or a saved enquiry becomes an enquiry.

Writes guests, calls, notes and enquiries into the database it runs against: run it only on a
throw-away database (tests/conftest.py refuses any other).
"""
import random
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.models import AgentCallNote, EnquiryType

KEY = "k" * 48


# ---- pure helpers ------------------------------------------------------------------------------

@pytest.mark.parametrize("raw, want", [
    ("Ankit Agarwal", ("Ankit", "Agarwal")),
    ("  ankit   kumar agarwal ", ("Ankit", "Kumar Agarwal")),
    ("Mr. Sharma", ("Sharma", "")),
    ("Dr Priya R. Nair", ("Priya", "R. Nair")),
    ("Mr.", ("", "")),
    ("", ("", "")),
    ("Ravi <script>", ("Ravi", "Script")),
])
def test_split_name(raw, want):
    from app.services.call_notes import split_name

    assert split_name(raw) == want


def _note(**kw) -> AgentCallNote:
    base = dict(callId="c", existingBooking=False)
    return AgentCallNote(**{**base, **kw})


def test_skip_reasons():
    from app.services.call_notes import OUTCOME_EXISTING, OUTCOME_NOTHING, OUTCOME_SMALL, skip_reason

    assert skip_reason(_note(adults=4, answer="NOT ACCEPTED: SriNamo Farms takes bookings for groups of 10")) == OUTCOME_SMALL
    assert skip_reason(_note(existingBooking=True)) == OUTCOME_EXISTING
    assert skip_reason(_note()) == OUTCOME_NOTHING
    assert skip_reason(_note(name="Ankit Agarwal")) is None  # a name alone is worth a call back
    assert skip_reason(_note(adults=12, stayText="Sat 26 Dec 2026", answer="AVAILABLE: there is room")) is None
    # They asked about their booking and then checked new dates as well: the new dates count.
    assert skip_reason(_note(existingBooking=True, adults=12, stayText="Sat 26 Dec 2026")) is None


def test_enquiry_fields_from_note():
    from app.models import VoiceCall
    from app.services.call_notes import enquiry_fields_from_note

    day = datetime(2026, 12, 20, tzinfo=timezone.utc)
    n = _note(callId="uv-9", callerNumber="919876500001", whatFor="Farm stay", checkIn=day, checkOut=day + timedelta(days=1),
              dayOuting=False, stayText="Sun 20 Dec 2026 to Mon 21 Dec 2026 (1 night)", adults=12, children=0,
              answer="AVAILABLE: there is room for 12 adults for Sun 20 Dec 2026. Nothing is reserved yet.",
              name="Ankit Agarwal", food="Jain", language="English")
    call = VoiceCall(zoftCallId="z9", direction="inbound", ultravoxCallId="uv-9", summary="Asked about a farm stay, did not book.",
                     startedAt=day, durationSec=150)
    f = enquiry_fields_from_note(n, call)
    assert f["callerName"] == "Ankit Agarwal" and f["phone"] == "919876500001"
    assert f["enquiryType"] == EnquiryType.ROOM_STAY
    assert f["preferredCheckIn"] == day and f["adults"] == 12 and f["children"] == 0 and f["foodPreference"] == "Jain"
    assert f["zoftCallId"] == "uv-9" and f["durationSeconds"] == 150
    assert "Checked: Farm stay, Sun 20 Dec 2026 to Mon 21 Dec 2026 (1 night), 12 adults, 0 children" in f["notes"]
    assert "Answer the assistant got: AVAILABLE: there is room for 12 adults for Sun 20 Dec 2026." in f["notes"]
    assert "Nothing is reserved yet" not in f["notes"]  # only the first sentence
    assert "Call summary: Asked about a farm stay" in f["notes"]

    unnamed = enquiry_fields_from_note(_note(callId="uv-8", adults=10, dayOuting=True), None)
    assert unnamed["callerName"] == "Caller" and unnamed["enquiryType"] == EnquiryType.DAY_OUTING


# ---- through the API and the database ----------------------------------------------------------

@pytest.fixture
async def client():
    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


@pytest.fixture(autouse=True)
def _agent_on(monkeypatch):
    from app.config import get_settings
    from app.services.safety import _buckets

    _buckets.clear()
    settings = get_settings()
    monkeypatch.setattr(settings, "AGENT_API_ENABLED", True)
    monkeypatch.setattr(settings, "AGENT_API_KEY", KEY)
    monkeypatch.setattr(settings, "EMAIL_ENABLED", False)
    monkeypatch.setattr(settings, "AGENT_MIN_GUESTS", 10)
    yield


def _num() -> str:
    return f"98{random.randint(10**7, 10**8 - 1)}"


def _day() -> date:
    return date.today() + timedelta(days=random.randint(400, 520))


def _ctx(number: str, call_id: str | None = None) -> dict:
    return {"ultravoxCallId": call_id or f"uv-{uuid.uuid4()}", "callerNumber": f"+91{number}", "direction": "inbound"}


async def _ask(client, path, body):
    res = await client.post(f"/api/agent/{path}", json=body, headers={"x-srinamo-agent-key": KEY})
    assert res.status_code == 200, res.text
    return res.json()


async def _guests(number: str):
    from app.database import async_session
    from app.models import Guest
    from app.services.existing_bookings import _digits_col

    async with async_session() as db:
        return (await db.execute(select(Guest).where(_digits_col(Guest.phone) == number, Guest.deletedAt.is_(None)))).scalars().all()


async def _row(call_id: str) -> AgentCallNote | None:
    from app.database import async_session

    async with async_session() as db:
        return (await db.execute(select(AgentCallNote).where(AgentCallNote.callId == call_id))).scalar_one_or_none()


async def test_a_new_caller_who_gives_their_name_becomes_a_guest(client):
    number = _num()
    call = _ctx(number)
    answer = await _ask(client, "guests", {"guest": "ankit agarwal", "language": "Tamil", "call": call})
    assert answer["saved"] and answer["message"].startswith("SAVED")
    [guest] = await _guests(number)
    assert (guest.firstName, guest.lastName, guest.phone) == ("Ankit", "Agarwal", f"91{number}")
    assert guest.source.value == "PHONE" and guest.preferredLanguage == "ta" and "AI assistant" in guest.notes

    # The same call corrects the name: the guest added on this call follows.
    await _ask(client, "guests", {"guest": "Ankit Kumar Agarwal", "call": call})
    [guest] = await _guests(number)
    assert (guest.firstName, guest.lastName) == ("Ankit", "Kumar Agarwal")
    assert (await _row(call["ultravoxCallId"])).guestId == guest.id

    # Another call from the same number with another name never changes the guest, nor adds one.
    again = await _ask(client, "guests", {"name": "Somebody Else", "call": _ctx(number)})
    assert again["message"] == answer["message"]  # the caller learns nothing about who is on file
    [guest] = await _guests(number)
    assert guest.firstName == "Ankit"


async def test_no_guest_without_a_caller_number_or_a_name(client):
    chat = await _ask(client, "guests", {"name": "Web Visitor", "call": {}})
    assert not chat["saved"] and chat["message"].startswith("NOT SAVED")
    number = _num()
    empty = await _ask(client, "guests", {"guest": "  ", "call": _ctx(number)})
    assert not empty["saved"] and "full name" in empty["message"]
    assert await _guests(number) == []


async def test_room_checks_are_noted_per_call(client):
    number, day = _num(), _day()
    call = _ctx(number)
    body = {"what_for": "Farm stay", "check_in": day.isoformat(), "nights": "1", "adults": "12", "children": "0", "call": call}
    await _ask(client, "availability", body)
    row = await _row(call["ultravoxCallId"])
    assert row.adults == 12 and row.children == 0 and row.whatFor == "Farm stay" and row.dayOuting is False
    assert row.checkIn.date() == day and row.callerNumber == f"91{number}"
    assert row.answer.split(":")[0] in ("AVAILABLE", "AVAILABLE, BUT", "NOT AVAILABLE")

    # The latest request wins: a smaller group refused, then a date the CRM cannot read.
    await _ask(client, "availability", {**body, "adults": "4"})
    assert (await _row(call["ultravoxCallId"])).answer.startswith("NOT ACCEPTED")
    await _ask(client, "availability", {**body, "check_in": "next full moon"})
    row = await _row(call["ultravoxCallId"])
    assert row.checkIn is None and "next full moon" in row.stayText and row.answer.startswith("NOT CHECKED")

    # No call id (a website chat or Zoft's publish tests): nothing is kept.
    await _ask(client, "availability", {**body, "call": {}})


async def _call(call_id: str, number: str, *, ended_ago=timedelta(minutes=5), status="completed", direction="inbound"):
    from app.database import async_session
    from app.models import VoiceCall

    now = datetime.now(timezone.utc)
    async with async_session() as db:
        call = VoiceCall(zoftCallId=f"z-{uuid.uuid4()}", direction=direction, ultravoxCallId=call_id, fromNumber=f"+91{number}",
                         status=status, startedAt=now - ended_ago - timedelta(minutes=2), durationSec=120,
                         zoftUpdatedAt=now - ended_ago, summary="The caller asked about a stay and did not book.",
                         recordingState="NONE")  # never waits for a recording copy (it would crowd other tests' calls)
        db.add(call)
        await db.commit()
        return call.id


async def _run():
    from app.database import async_session
    from app.services.call_notes import make_missing_enquiries

    async with async_session() as db:
        return await make_missing_enquiries(db)


async def _enquiry_for(call_row_id: str):
    from app.database import async_session
    from app.models import Enquiry, VoiceCall

    async with async_session() as db:
        call = await db.get(VoiceCall, call_row_id)
        return call, (await db.get(Enquiry, call.enquiryId) if call.enquiryId else None)


async def test_a_call_that_did_not_book_becomes_an_enquiry(client):
    number, day = _num(), _day()
    call = _ctx(number)
    await _ask(client, "availability", {"what_for": "Farm stay", "check_in": day.isoformat(), "nights": "1",
                                        "adults": "12", "children": "0", "call": call})
    await _ask(client, "guests", {"guest": "Ankit Agarwal", "call": call})
    row_id = await _call(call["ultravoxCallId"], number)

    assert (await _run())["enquiriesMadeFromCalls"] >= 1
    vc, enquiry = await _enquiry_for(row_id)
    assert enquiry is not None and enquiry.status.value == "NEW" and enquiry.source.value == "AI_CALL"
    assert enquiry.callerName == "Ankit Agarwal" and enquiry.phone == f"91{number}"
    assert enquiry.enquiryType == EnquiryType.ROOM_STAY and enquiry.adults == 12 and enquiry.preferredCheckIn.date() == day
    assert enquiry.zoftCallId == call["ultravoxCallId"] and "Made by the CRM after the call" in enquiry.notes
    [guest] = await _guests(number)
    assert enquiry.guestId == guest.id and vc.guestId == guest.id
    row = await _row(call["ultravoxCallId"])
    assert row.enquiryId == enquiry.id and row.outcome == "enquiry made"

    await _run()  # a second run makes nothing new
    _, same = await _enquiry_for(row_id)
    assert same.id == enquiry.id


async def test_a_name_heard_only_on_the_hold_attempt_still_makes_the_guest(client):
    """No save_guest on the call, but reserve_stay was refused (second booking, CRM fault…): the
    name the assistant sent with it still names the enquiry and adds the guest."""
    number = _num()
    call = _ctx(number)
    await _ask(client, "reservations", {"what_for": "Wedding", "check_in": _day().isoformat(), "adults": "150",
                                        "name": "Sunita Verma", "call": call})
    row_id = await _call(call["ultravoxCallId"], number)
    await _run()
    _, enquiry = await _enquiry_for(row_id)
    assert enquiry.callerName == "Sunita Verma" and enquiry.enquiryType == EnquiryType.EVENT
    [guest] = await _guests(number)
    assert enquiry.guestId == guest.id


async def test_calls_that_should_not_become_enquiries(client):
    from app.services.call_notes import OUTCOME_EXISTING, OUTCOME_NOT_INBOUND, OUTCOME_NOTHING, OUTCOME_SMALL

    day = _day()
    stay = {"what_for": "Farm stay", "check_in": day.isoformat(), "nights": "1", "children": "0"}
    cases = {}
    # A group under the minimum.
    n = _num(); c = _ctx(n)
    await _ask(client, "availability", {**stay, "adults": "4", "call": c})
    cases[OUTCOME_SMALL] = await _call(c["ultravoxCallId"], n)
    # Only about a booking they already have.
    n = _num(); c = _ctx(n)
    await _ask(client, "bookings/find", {"call": c})
    cases[OUTCOME_EXISTING] = await _call(c["ultravoxCallId"], n)
    # A note with nothing in it (a request whose fields were all empty).
    n = _num(); c = _ctx(n)
    await _ask(client, "availability", {"call": c})
    cases[OUTCOME_NOTHING] = await _call(c["ultravoxCallId"], n)
    # An outgoing call.
    n = _num(); c = _ctx(n)
    await _ask(client, "availability", {**stay, "adults": "12", "call": c})
    cases[OUTCOME_NOT_INBOUND] = await _call(c["ultravoxCallId"], n, direction="outbound")

    await _run()
    for outcome, row_id in cases.items():
        call, enquiry = await _enquiry_for(row_id)
        assert enquiry is None, outcome
        assert (await _row(call.ultravoxCallId)).outcome == outcome


async def test_waits_for_the_call_to_end_and_for_a_saved_enquiry(client):
    number = _num()
    call = _ctx(number)
    await _ask(client, "availability", {"what_for": "Day outing", "check_in": _day().isoformat(), "adults": "20", "call": call})
    live = await _call(call["ultravoxCallId"], number, status="in-progress", ended_ago=timedelta(seconds=5))
    await _run()
    assert (await _enquiry_for(live))[1] is None
    assert (await _row(call["ultravoxCallId"])).outcome is None  # looked at again next time

    number2 = _num()
    call2 = _ctx(number2)
    await _ask(client, "availability", {"what_for": "Day outing", "check_in": _day().isoformat(), "adults": "20", "call": call2})
    just = await _call(call2["ultravoxCallId"], number2, ended_ago=timedelta(seconds=10))
    await _run()
    assert (await _enquiry_for(just))[1] is None  # under a minute: a saved enquiry may still be arriving


async def test_a_reserved_call_gets_no_second_enquiry_and_the_caller_becomes_a_guest(client):
    number, day = _num(), _day()
    call = _ctx(number)
    stay = {"what_for": "Farm stay", "check_in": day.isoformat(), "nights": "1", "adults": "10", "children": "0"}
    await _ask(client, "availability", {**stay, "call": call})
    held = await _ask(client, "reservations", {**stay, "name": "Meera Iyer", "food_preference": "Vegetarian", "call": call})
    assert held["reserved"], held
    row_id = await _call(call["ultravoxCallId"], number)
    await _run()
    vc, enquiry = await _enquiry_for(row_id)
    assert enquiry is not None and enquiry.id == held["enquiryId"]
    assert (await _row(call["ultravoxCallId"])).outcome == "the call already has an enquiry"
    [guest] = await _guests(number)
    assert (guest.firstName, guest.lastName) == ("Meera", "Iyer") and enquiry.guestId == guest.id

    from app.database import async_session
    from app.services.reservations import release_holds

    async with async_session() as db:
        await release_holds(db, held["enquiryId"])
        await db.commit()


async def test_an_enquiry_saved_later_replaces_the_crm_guess(client):
    """The CRM made an enquiry from the call; the assistant's own saved enquiry for the same call
    arrives afterwards (a slow pull): one enquiry, with the details read back to the caller."""
    from app.database import async_session
    from app.services.zoft_sync import sync_enquiries

    number = _num()
    call = _ctx(number)
    await _ask(client, "availability", {"what_for": "Farm stay", "check_in": _day().isoformat(), "nights": "2",
                                        "adults": "12", "call": call})
    row_id = await _call(call["ultravoxCallId"], number)
    await _run()
    _, made = await _enquiry_for(row_id)
    assert made.callerName == "Caller"

    row = {"id": uuid.uuid4().hex, "created": "2026-12-19T07:17:09.647Z", "cells": {f"f{i}": {"fieldName": k, "value": v} for i, (k, v) in enumerate({
        "Name": "Ravi Kumar", "Phone": f"+91{number}", "What for": "Farm stay", "Adults": 14, "Children": 2,
        "Came from": "Phone call", "Call ID": call["ultravoxCallId"], "Food preference": "Jain"}.items())}}

    class Fake:
        async def enquiry_rows(self, known):
            return [row]

    async with async_session() as db:
        result = await sync_enquiries(db, Fake())
    assert result["enquiriesCreated"] == 0
    _, same = await _enquiry_for(row_id)
    assert same.id == made.id and same.zoftRecordId == row["id"]
    assert (same.callerName, same.adults, same.children, same.foodPreference) == ("Ravi Kumar", 14, 2, "Jain")
    assert "Also saved as an enquiry by the assistant" in same.notes
