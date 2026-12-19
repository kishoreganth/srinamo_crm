"""The AI assistant finding and changing a caller's own bookings (app/services/existing_bookings.py).

Runs only on a throw-away database (see conftest.py). Every test uses fresh made-up caller numbers.
"""
from __future__ import annotations

import random
import uuid
from datetime import date, timedelta
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import select

from test_reservations import KEY, _agent_on, _ask, _day, _login, client, made  # noqa: F401  (shared fixtures)


def _num() -> str:
    return f"98{uuid.uuid4().int % 10**8:08d}"


def _far_day() -> date:
    """Beyond the other tests' dates (400 to 520 days out), for tests that fill every room."""
    return date.today() + timedelta(days=random.randint(521, 546))


async def _hold(client, made, day, caller, adults=10, children=0, nights=2, name="Change Test"):
    body = {"what_for": "Farm stay", "check_in": day.isoformat(), "nights": str(nights), "adults": str(adults),
            "children": str(children), "name": name, "phone": "",
            "call": {"ultravoxCallId": f"chg-{uuid.uuid4()}", "callerNumber": caller}}
    data = (await _ask(client, "reservations", body)).json()
    assert data.get("reserved") is True, data
    made["enquiries"].add(data["enquiryId"])
    return data


async def _find(client, caller):
    return (await _ask(client, "bookings/find", {"call": {"callerNumber": caller}})).json()


async def _change(client, caller, **body):
    call = {"callerNumber": caller, "ultravoxCallId": f"chg-{uuid.uuid4()}"}
    res = await _ask(client, "bookings/change", {**body, "call": call})
    assert res.status_code == 200, res.text
    return res.json()


async def _enquiry(client, enquiry_id):
    headers = await _login(client)
    return (await client.get(f"/api/enquiries/{enquiry_id}", headers=headers)).json()


async def _free_room_id(day: date, nights: int) -> str:
    from app.database import async_session
    from app.services.reservations import free_rooms, make_stay

    async with async_session() as db:
        rooms = await free_rooms(db, make_stay(day, nights, False))
    assert rooms, "no free room for the test booking"
    return rooms[0].id


async def _guest_id_for(caller: str) -> str:
    from sqlalchemy import select

    from app.database import async_session
    from app.models import Guest
    from app.services.existing_bookings import _digits_col, last10

    async with async_session() as db:
        return (await db.execute(select(Guest.id).where(_digits_col(Guest.phone) == last10(caller), Guest.deletedAt.is_(None))
                                 .limit(1))).scalar_one()


async def _guest_first_name(guest_id: str) -> str:
    from app.database import async_session
    from app.models import Guest

    async with async_session() as db:
        return (await db.get(Guest, guest_id)).firstName


async def _confirmed(client, made, caller, day, nights=3, adults=4, phone_style="{}"):
    headers = await _login(client)
    packages = (await client.get("/api/packages", headers=headers)).json()
    guest = await client.post("/api/guests", headers=headers,
                              json={"firstName": "Meera", "lastName": "Booked", "phone": phone_style.format(caller)})
    if guest.status_code == 409:  # an earlier hold on this caller's call already added them as a guest
        guest_id = await _guest_id_for(caller)
    else:
        assert guest.status_code in (200, 201), guest.text
        guest_id = guest.json()["id"]
    body = {"guestId": guest_id, "roomId": await _free_room_id(day, nights), "packageId": packages[0]["id"],
            "adults": adults, "checkIn": day.isoformat(), "checkOut": (day + timedelta(days=nights)).isoformat(), "source": "PHONE"}
    booked = await client.post("/api/bookings", headers=headers, json=body)
    assert booked.status_code in (200, 201), booked.text
    made["bookings"].add(booked.json()["id"])
    return booked.json()


async def _block_all(made, day: date, nights: int, keep: list[str] = ()) -> None:
    """A plain block on every room except keep, from day for nights: the resort is full."""
    from datetime import datetime, time

    from app.database import async_session
    from app.models import InventoryBlock, Room

    async with async_session() as db:
        rooms = (await db.execute(select(Room.id))).scalars().all()
        for room_id in rooms:
            if room_id in keep:
                continue
            block = InventoryBlock(roomId=room_id, start=datetime.combine(day, time.min),
                                   end=datetime.combine(day + timedelta(days=nights), time.min), source="MANUAL",
                                   notes="test: resort full")
            db.add(block)
            await db.flush()
            made["blocks"].add(block.id)
        await db.commit()


async def _total_capacity() -> int:
    from app.database import async_session
    from app.models import Room

    async with async_session() as db:
        rooms = (await db.execute(select(Room).where(Room.status != "MAINTENANCE"))).scalars().all()
    return sum(int(r.roomType.maxOccupancy or 0) for r in rooms)


async def _requests_for(booking_id: str):
    from app.database import async_session
    from app.models import Enquiry

    async with async_session() as db:
        return (await db.execute(select(Enquiry).where(Enquiry.bookingId == booking_id))).scalars().all()


# ---------- finding ----------
async def test_nothing_is_found_without_a_caller_number(client):
    found = await _find(client, "")
    assert found["found"] == 0 and found["message"].startswith("NOT FOUND")
    changed = await _change(client, "", ref="anything", check_in=_day().isoformat())
    assert changed["changed"] is False and changed["message"].startswith("NOT FOUND")


async def test_a_caller_sees_only_their_own_upcoming_bookings(client, made):
    mine, theirs, day = _num(), _num(), _day()
    hold = await _hold(client, made, day, f"+91 {mine[:5]} {mine[5:]}")
    await _hold(client, made, day + timedelta(days=5), theirs)
    booking = await _confirmed(client, made, mine, day + timedelta(days=10), phone_style="+91-{}")

    found = await _find(client, f"91{mine}")  # a different spelling of the same number
    assert found["found"] == 2, found
    assert booking["bookingCode"] in found["refs"] and any(r.startswith("HOLD-") for r in found["refs"])
    assert found["refs"][0].startswith("HOLD-")  # soonest first
    # The booking's guest is the one the assistant added from the hold on this number (not a second "Meera").
    first = await _guest_first_name(await _guest_id_for(mine))
    assert first in found["message"] and "held, unpaid" in found["message"]
    assert theirs not in found["message"] and "0022" not in found["message"]  # no other caller, no room numbers

    assert (await _find(client, theirs))["found"] == 1
    none = await _find(client, _num())
    assert none["found"] == 0 and none["message"].startswith("NONE FOUND") and "Never say" in none["message"]
    assert hold["enquiryId"]


async def test_lost_converted_cancelled_and_past_bookings_are_not_listed(client, made):
    from app.database import async_session
    from app.models import Enquiry, EnquirySource, EnquiryStatus, EnquiryType, InventoryBlock, Room

    caller, day = _num(), _day()
    hold = await _hold(client, made, day, caller)
    headers = await _login(client)
    lost = await client.patch(f"/api/enquiries/{hold['enquiryId']}", headers=headers, json={"status": "LOST"})
    assert lost.status_code == 200, lost.text
    booking = await _confirmed(client, made, caller, day + timedelta(days=3))
    cancelled = await client.patch(f"/api/bookings/{booking['id']}/status", headers=headers, json={"status": "CANCELLED"})
    assert cancelled.status_code == 200, cancelled.text

    async with async_session() as db:  # a hold whose dates are over
        room = (await db.execute(select(Room).limit(1))).scalar_one()
        past = Enquiry(callerName="Past Hold", phone=f"91{caller}", enquiryType=EnquiryType.ROOM_STAY, source=EnquirySource.AI_CALL,
                       status=EnquiryStatus.FOLLOW_UP)
        db.add(past)
        await db.flush()
        start = date.today() - timedelta(days=9)
        from datetime import datetime, time
        db.add(InventoryBlock(roomId=room.id, start=datetime.combine(start, time.min), end=datetime.combine(start + timedelta(days=2), time.min),
                              source="HOLD", enquiryId=past.id))
        await db.commit()
        made["enquiries"].add(past.id)

    assert (await _find(client, caller))["found"] == 0


# ---------- unpaid holds ----------
async def test_moving_a_hold_moves_its_rooms_and_frees_the_old_dates(client, made):
    caller, day = _num(), _day()
    hold = await _hold(client, made, day, caller)
    ref = (await _find(client, caller))["refs"][0]
    new_day = day + timedelta(days=20)
    moved = await _change(client, caller, ref=ref, check_in=new_day.isoformat(), nights="3")
    assert moved["changed"] is True and moved["message"].startswith("CHANGED (still unpaid"), moved
    enquiry = await _enquiry(client, hold["enquiryId"])
    assert enquiry["preferredCheckIn"].startswith(new_day.isoformat()) and enquiry["preferredCheckOut"].startswith((new_day + timedelta(days=3)).isoformat())
    assert enquiry["hold"] and "Changed by the guest" in enquiry["notes"]
    found = await _find(client, caller)
    assert found["found"] == 1 and new_day.strftime("%d %b %Y") in found["message"]


async def test_a_shift_over_the_same_dates_can_reuse_its_own_rooms(client, made):
    caller, day = _num(), _far_day()
    hold = await _hold(client, made, day, caller)
    mine = (await _enquiry(client, hold["enquiryId"]))["hold"]["roomIds"]
    await _block_all(made, day, 4, keep=mine)  # every other room is taken: only this hold's rooms are left
    ref = (await _find(client, caller))["refs"][0]
    moved = await _change(client, caller, ref=ref, check_in=(day + timedelta(days=1)).isoformat())
    assert moved["changed"] is True, moved  # possible only because its own rooms count as free
    assert (await _enquiry(client, hold["enquiryId"]))["hold"]["roomIds"] == mine


async def test_a_change_that_does_not_fit_keeps_the_original_hold(client, made):
    me, day = _num(), _far_day()
    hold = await _hold(client, made, day, me, adults=10)
    before = (await _enquiry(client, hold["enquiryId"]))["hold"]["roomIds"]
    busy = day + timedelta(days=5)
    await _block_all(made, busy, 1)  # the resort is full that night
    ref = (await _find(client, me))["refs"][0]
    refused = await _change(client, me, ref=ref, check_in=busy.isoformat(), nights="1")
    assert refused["changed"] is False and refused["message"].startswith("NOT CHANGED"), refused
    after = await _enquiry(client, hold["enquiryId"])
    assert after["hold"]["roomIds"] == before and after["preferredCheckIn"].startswith(day.isoformat())


async def test_a_hold_cannot_drop_below_the_minimum_group(client, made, monkeypatch):
    from app.config import get_settings

    caller, day = _num(), _day()
    hold = await _hold(client, made, day, caller, adults=12)
    monkeypatch.setattr(get_settings(), "AGENT_MIN_GUESTS", 10)
    ref = (await _find(client, caller))["refs"][0]
    small = await _change(client, caller, ref=ref, adults="6")
    assert small["changed"] is False and small["message"].startswith("NOT ACCEPTED") and "12 adults" in small["message"]
    assert (await _enquiry(client, hold["enquiryId"]))["adults"] == 12


async def test_food_or_a_note_changes_nothing_else(client, made):
    caller, day = _num(), _day()
    hold = await _hold(client, made, day, caller)
    rooms_before = (await _enquiry(client, hold["enquiryId"]))["hold"]["roomIds"]
    ref = (await _find(client, caller))["refs"][0]
    food = await _change(client, caller, ref=ref, food_preference="Jain for everyone", details="Arriving by 11 am")
    assert food["changed"] is True, food
    enquiry = await _enquiry(client, hold["enquiryId"])
    assert enquiry["foodPreference"] == "Jain for everyone" and enquiry["hold"]["roomIds"] == rooms_before
    assert "Arriving by 11 am" in enquiry["notes"]


async def test_the_same_details_are_no_change(client, made):
    caller, day = _num(), _day()
    await _hold(client, made, day, caller)
    ref = (await _find(client, caller))["refs"][0]
    same = await _change(client, caller, ref=ref, check_in=day.isoformat(), nights="2", adults="10", children="0")
    assert same["changed"] is False and same["message"].startswith("NO CHANGE")


async def test_cancelling_a_hold_releases_the_rooms(client, made):
    caller, day = _num(), _day()
    hold = await _hold(client, made, day, caller)
    ref = (await _find(client, caller))["refs"][0]
    gone = await _change(client, caller, ref=ref, action="cancel")
    assert gone["cancelled"] is True and gone["message"].startswith("CANCELLED")
    enquiry = await _enquiry(client, hold["enquiryId"])
    assert enquiry["status"] == "LOST" and not enquiry["hold"]
    assert (await _find(client, caller))["found"] == 0


async def test_refs_must_belong_to_the_caller_and_dates_must_be_real(client, made):
    me, other, day = _num(), _num(), _day()
    await _hold(client, made, day, me)
    await _hold(client, made, day + timedelta(days=8), me)
    await _hold(client, made, day, other)
    theirs = (await _find(client, other))["refs"][0]
    which = await _change(client, me, check_in=(day + timedelta(days=2)).isoformat())  # two bookings, no ref
    assert which["message"].startswith("WHICH BOOKING") and which["changed"] is False
    stolen = await _change(client, me, ref=theirs, action="cancel")  # another caller's ref
    assert stolen["message"].startswith("WHICH BOOKING") and stolen["changed"] is False
    assert (await _find(client, other))["found"] == 1  # untouched
    mine = (await _find(client, me))["refs"][0]
    past = await _change(client, me, ref=mine, check_in=(date.today() - timedelta(days=3)).isoformat())
    assert past["changed"] is False and "in the past" in past["message"]
    spaced = await _change(client, me, ref=mine.lower().replace("-", " "), food_preference="Vegetarian")
    assert spaced["changed"] is True  # refs are read leniently


# ---------- confirmed bookings ----------
async def test_changing_a_confirmed_booking_becomes_a_request_for_the_team(client, made):
    caller, day = _num(), _day()
    booking = await _confirmed(client, made, caller, day)
    new_day = day + timedelta(days=14)
    asked = await _change(client, caller, ref=booking["bookingCode"], check_in=new_day.isoformat())
    assert asked["requested"] is True and asked["message"].startswith("REQUESTED"), asked
    requests = await _requests_for(booking["id"])
    for r in requests:
        made["enquiries"].add(r.id)
    assert len(requests) == 1 and requests[0].status.value == "FOLLOW_UP" and "move to" in requests[0].notes

    headers = await _login(client)
    unchanged = (await client.get(f"/api/bookings/{booking['id']}", headers=headers)).json()
    assert unchanged["checkIn"] == booking["checkIn"] and unchanged["status"] == "CONFIRMED"

    again = await _change(client, caller, ref=booking["bookingCode"], action="cancel")
    assert again["requested"] is True and "cancel" in again["message"]
    requests = await _requests_for(booking["id"])
    assert len(requests) == 1 and requests[0].notes.count("Change request from the guest") == 2  # one open request per booking
    assert (await client.get(f"/api/bookings/{booking['id']}", headers=headers)).json()["status"] == "CONFIRMED"


async def test_food_on_a_confirmed_booking_is_noted_at_once(client, made):
    caller, day = _num(), _day()
    booking = await _confirmed(client, made, caller, day)
    noted = await _change(client, caller, ref=booking["bookingCode"], food_preference="Jain for 2")
    assert noted["changed"] is True and noted["message"].startswith("UPDATED"), noted
    headers = await _login(client)
    saved = (await client.get(f"/api/bookings/{booking['id']}", headers=headers)).json()
    assert "Jain for 2" in (saved.get("specialRequests") or "")
    assert not await _requests_for(booking["id"])  # a note is not a change request


async def test_every_change_emails_the_resort(client, made):
    from app.database import async_session
    from app.models import EmailOutbox

    caller, day = _num(), _day()
    hold = await _hold(client, made, day, caller)
    ref = (await _find(client, caller))["refs"][0]
    await _change(client, caller, ref=ref, adults="14")
    await _change(client, caller, ref=ref, action="cancel")
    async with async_session() as db:
        rows = (await db.execute(select(EmailOutbox).where(EmailOutbox.relatedId == hold["enquiryId"],
                                                           EmailOutbox.kind == "booking-change"))).scalars().all()
    subjects = sorted(r.subject for r in rows)
    assert len(rows) == 2, subjects
    assert any(s.startswith("Reservation changed:") and "(payment pending)" in s for s in subjects)
    assert any(s.startswith("Reservation cancelled by the guest:") for s in subjects)


def test_change_email_subjects():
    from datetime import datetime, timezone

    from app.services.email_templates import booking_change_alert
    from app.services.reservations import make_stay

    stay = make_stay(date(2027, 1, 15), 2, False)
    item = NS(name="Arjun Rao", phone="919876543210", ref="SNF-20270101-001", kind="booking", stay=stay, adults=10, children=2)
    resort = {"name": "SriNamo Farms", "phone": None, "email": "desk@example.com", "address": None, "map": ""}
    subject, html = booking_change_alert("change-request", item, "was", "move to Sat 16 Jan", "move to Sat 16 Jan", resort, {"open": "http://x"})
    assert subject.startswith("Change request: Arjun Rao") and "SNF-20270101-001" in subject and "Nothing is changed yet" in html
    subject, _ = booking_change_alert("cancel-request", item, "was", "cancel", "cancel", resort, {})
    assert subject.startswith("Cancellation request: Arjun Rao")
    subject, _ = booking_change_alert("booking-note", item, "was", "", "food: Jain", resort, {})
    assert subject == "Guest note for booking SNF-20270101-001: Arjun Rao"
    hold = NS(name="Arjun Rao", phone="919876543210", ref="HOLD-ABC123", kind="hold", stay=stay, adults=12, children=0)
    subject, _ = booking_change_alert("hold-changed", hold, "was", "now", "now", resort, {})
    assert subject.startswith("Reservation changed: Arjun Rao") and subject.endswith("(payment pending)")
    assert datetime.now(timezone.utc)


async def test_a_hold_whose_arrival_has_passed_can_still_be_moved(client, made):
    # 2026-12-09 call: a reservation for 8 to 11 Dec, moved on 9 Dec to 18 to 21 Dec, went to the team as a
    # request. An unpaid hold is never checked in, so it changes directly like any other hold.
    from datetime import datetime, time

    from app.database import async_session
    from app.models import Enquiry, EnquirySource, EnquiryStatus, EnquiryType, InventoryBlock
    from app.services.reservations import free_rooms, make_stay

    caller = _num()
    start = date.today() - timedelta(days=1)
    async with async_session() as db:
        room = (await free_rooms(db, make_stay(start, 3, False)))[0]
        late = Enquiry(callerName="Late Arrival", phone=f"91{caller}", enquiryType=EnquiryType.ROOM_STAY,
                       source=EnquirySource.AI_CALL, status=EnquiryStatus.FOLLOW_UP, adults=4, children=0)
        db.add(late)
        await db.flush()
        db.add(InventoryBlock(roomId=room.id, start=datetime.combine(start, time.min),
                              end=datetime.combine(start + timedelta(days=3), time.min), source="HOLD", enquiryId=late.id))
        await db.commit()
        made["enquiries"].add(late.id)

    found = await _find(client, caller)
    assert found["found"] == 1, found
    new_day = _day()
    moved = await _change(client, caller, ref=found["refs"][0], check_in=new_day.isoformat(), nights="3")
    assert moved["changed"] is True and moved["message"].startswith("CHANGED"), moved
    enquiry = await _enquiry(client, late.id)
    assert enquiry["preferredCheckIn"].startswith(new_day.isoformat()) and enquiry["hold"]
    assert not await _requests_for_enquiry_caller(caller)


async def _requests_for_enquiry_caller(caller: str):
    from app.database import async_session
    from app.models import Enquiry

    async with async_session() as db:
        return (await db.execute(select(Enquiry).where(Enquiry.phone.like(f"%{caller}"),
                                                       Enquiry.notes.like("Change request from the guest%")))).scalars().all()

