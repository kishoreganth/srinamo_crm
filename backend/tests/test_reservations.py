"""The AI assistant's availability checks and unpaid reservation holds (routers/agent.py,
services/reservations.py), and how staff convert or release them.

These run against the dev database, so each test uses its own far-future dates and removes
the holds, blocks, enquiries and bookings it made.
"""

import asyncio
import random
import uuid
from datetime import date, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

KEY = "k" * 48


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
    yield


@pytest.fixture
async def made():
    """Collects what a test created and removes it afterwards."""
    from app.database import async_session
    from app.models import Booking, Enquiry, InventoryBlock

    bag = {"enquiries": set(), "blocks": set(), "bookings": set()}
    yield bag
    async with async_session() as db:
        if bag["enquiries"]:
            await db.execute(delete(InventoryBlock).where(InventoryBlock.enquiryId.in_(bag["enquiries"])))
        if bag["blocks"]:
            await db.execute(delete(InventoryBlock).where(InventoryBlock.id.in_(bag["blocks"])))
        for booking_id in bag["bookings"]:
            booking = await db.get(Booking, booking_id)
            if booking:
                booking.status = "CANCELLED"
        if bag["enquiries"]:
            for enquiry in (await db.execute(select(Enquiry).where(Enquiry.id.in_(bag["enquiries"])))).scalars():
                enquiry.status = "LOST"
                enquiry.notes = (enquiry.notes or "") + "\n[test reservation, cleaned up]"
        await db.commit()


def _day() -> date:
    """A date 13 to 17 months out, far from real bookings and from other test runs."""
    return date.today() + timedelta(days=random.randint(400, 520))


async def _ask(client, path, body, key=KEY):
    headers = {"x-srinamo-agent-key": key} if key is not None else {}
    return await client.post(f"/api/agent/{path}", json=body, headers=headers)


async def _reserve(client, made, day, people="2", call=None, **extra):
    body = {"what_for": "Farm stay", "check_in": day.isoformat(), "nights": "2", "adults": people, "children": "0",
            "name": "Res Test", "phone": f"9198{uuid.uuid4().int % 10**8:08d}", "call": call or {}, **extra}
    res = await _ask(client, "reservations", body)
    assert res.status_code == 200, res.text
    data = res.json()
    if data.get("enquiryId"):
        made["enquiries"].add(data["enquiryId"])
    return data


async def _login(client) -> dict:
    res = await client.post("/api/auth/login", json={"email": "admin@srinamo.com", "password": "admin123"})
    if res.status_code != 200:
        pytest.skip("seeded admin login is not available")
    return {"Authorization": f"Bearer {res.json()['accessToken']}"}


def test_pick_rooms_prefers_one_snug_room_then_big_rooms():
    from types import SimpleNamespace as NS

    from app.services.reservations import pick_rooms

    def room(n, cap):
        return NS(roomNumber=n, roomType=NS(maxOccupancy=cap))

    rooms = [room("D1", 4), room("D2", 4), room("F8", 8), room("F12", 12)]
    assert [r.roomNumber for r in pick_rooms(rooms, 2)] == ["D1"]
    assert [r.roomNumber for r in pick_rooms(rooms, 7)] == ["F8"]
    assert [r.roomNumber for r in pick_rooms(rooms, 15)] == ["F12", "D1"]
    assert pick_rooms(rooms, 29) is None
    assert [r.roomNumber for r in pick_rooms(rooms, 28)] == ["F12", "F8", "D1", "D2"]


async def test_key_and_switch(client, monkeypatch):
    from app.config import get_settings

    day = _day().isoformat()
    assert (await _ask(client, "availability", {"check_in": day, "nights": "1", "adults": "2"}, key=None)).status_code == 401
    assert (await _ask(client, "availability", {"check_in": day, "nights": "1", "adults": "2"}, key="x" * 48)).status_code == 401
    monkeypatch.setattr(get_settings(), "AGENT_API_ENABLED", False)
    assert (await _ask(client, "availability", {"check_in": day, "nights": "1", "adults": "2"})).status_code == 503


async def test_availability_answers_the_assistant_can_use(client, made):
    from app.database import async_session
    from app.models import InventoryBlock
    from datetime import datetime

    day = _day()
    ok = (await _ask(client, "availability", {"what_for": "Farm stay", "check_in": day.isoformat(), "nights": "two 2", "adults": "4", "children": "1"})).json()
    assert ok["available"] is True and ok["message"].startswith("AVAILABLE") and "2 nights" in ok["message"]

    past = (await _ask(client, "availability", {"check_in": "2020-01-01", "nights": "1", "adults": "2"})).json()
    assert past["ok"] is False and "past" in past["message"]
    nobody = (await _ask(client, "availability", {"check_in": day.isoformat(), "nights": "1", "adults": "0"})).json()
    assert nobody["ok"] is False and "how many people" in nobody["message"]

    # The whole resort closed that night: not available, with nearby dates offered instead.
    async with async_session() as db:
        block = InventoryBlock(roomId=None, start=datetime.combine(day, datetime.min.time()),
                               end=datetime.combine(day + timedelta(days=1), datetime.min.time()), source="MANUAL", notes="TEST closed")
        db.add(block)
        await db.commit()
        made["blocks"].add(block.id)
    full = (await _ask(client, "availability", {"check_in": day.isoformat(), "nights": "1", "adults": "2"})).json()
    assert full["available"] is False and full["message"].startswith("NOT AVAILABLE") and "Every room is taken" in full["message"]
    assert full["maxPeople"] == 0
    assert full["alternatives"] and all(a["checkIn"] != day.isoformat() for a in full["alternatives"])
    day_visit = (await _ask(client, "availability", {"what_for": "Day outing", "check_in": (day + timedelta(days=3)).isoformat(), "adults": "6"})).json()
    assert day_visit["available"] is True and "day visit" in day_visit["message"]
    # A day group that does not fit the free rooms (none, that closed day): the team is asked to check.
    crowd = (await _ask(client, "availability", {"what_for": "Day outing", "check_in": day.isoformat(), "adults": "12"})).json()
    assert crowd["available"] is False and "day outing this large" in crowd["message"] and "save_enquiry" in crowd["message"]
    stay_crowd = (await _ask(client, "availability", {"what_for": "Farm stay", "check_in": day.isoformat(), "nights": "1", "adults": "12"})).json()
    assert stay_crowd["available"] is False and "day outing this large" not in stay_crowd["message"]


async def test_reserve_holds_rooms_once_per_call_and_blocks_staff(client, made):
    from app.database import async_session
    from app.models import EmailOutbox, Enquiry

    day = _day()
    call = {"ultravoxCallId": f"test-{uuid.uuid4()}", "callerNumber": "+91 98765 00001"}
    first = await _reserve(client, made, day, people="6", call=call, food_preference="Veg", phone="")
    assert first["reserved"] is True and first["message"].startswith("RESERVED (not confirmed, unpaid)")
    assert "9 8 7 6 5 0 0 0 0 1" in first["message"]  # no number given on a call: the caller ID
    again = await _reserve(client, made, day, people="6", call=call, phone="")
    assert again["message"].startswith("ALREADY RESERVED") and again["roomsHeld"] == first["roomsHeld"]

    headers = await _login(client)
    enquiry = (await client.get(f"/api/enquiries/{first['enquiryId']}", headers=headers)).json()
    assert enquiry["status"] == "FOLLOW_UP" and enquiry["source"] == "AI_CALL" and enquiry["phone"] == "919876500001"
    assert enquiry["hold"] and len(enquiry["hold"]["rooms"]) == first["roomsHeld"]
    assert enquiry["preferredCheckIn"].startswith(day.isoformat()) and enquiry["foodPreference"] == "Veg"

    # Staff cannot book a held room for those dates.
    room_id = enquiry["hold"]["roomIds"][0]
    packages = (await client.get("/api/packages", headers=headers)).json()
    guest = await client.post("/api/guests", headers=headers, json={"firstName": "Res", "lastName": "Test", "phone": f"9197{uuid.uuid4().int % 10**8:08d}"})
    booking = {"guestId": guest.json()["id"], "roomId": room_id, "packageId": packages[0]["id"], "adults": 2,
               "checkIn": day.isoformat(), "checkOut": (day + timedelta(days=1)).isoformat(), "source": "PHONE"}
    refused = await client.post("/api/bookings", headers=headers, json=booking)
    assert refused.status_code == 409 and "blocked" in refused.text

    # Other details on the same call without replaces_earlier: a second booking. Nothing moves, the first stays held.
    second = await _reserve(client, made, day + timedelta(days=7), people="2", call=call)
    assert second["reserved"] is False and second["secondBooking"] is True
    assert second["message"].startswith("NOT RESERVED, SECOND BOOKING") and "save_enquiry" in second["message"]
    still = (await client.get(f"/api/enquiries/{first['enquiryId']}", headers=headers)).json()
    assert still["preferredCheckIn"].startswith(day.isoformat()) and len(still["hold"]["rooms"]) == first["roomsHeld"]

    # Changing plans on the same call (the assistant says so) moves the hold instead of adding one.
    moved = await _reserve(client, made, day + timedelta(days=7), people="2", call=call, replaces_earlier="yes")
    assert moved["reserved"] is True and moved["enquiryId"] == first["enquiryId"]
    # The answer says the earlier hold is gone, so the assistant never tells the caller both are held.
    assert "REPLACES the reservation made earlier in this call" in moved["message"]
    assert day.strftime("%a %d %b %Y") in moved["replaced"] and "6 adults" in moved["replaced"]
    assert "replaced" not in again and "REPLACES" not in again["message"]
    enquiry = (await client.get(f"/api/enquiries/{first['enquiryId']}", headers=headers)).json()
    assert enquiry["preferredCheckIn"].startswith((day + timedelta(days=7)).isoformat()) and len(enquiry["hold"]["rooms"]) == 1
    freed = await client.post("/api/bookings", headers=headers, json=booking)  # the old dates are free again
    assert freed.status_code in (200, 201), freed.text
    made["bookings"].add(freed.json()["id"])

    async with async_session() as db:
        emails = (await db.execute(select(EmailOutbox.kind).where(EmailOutbox.relatedId == first["enquiryId"]))).scalars().all()
        assert emails.count("reservation-alert") == 2  # one per distinct reservation, not per repeat
        count = (await db.execute(select(Enquiry).where(Enquiry.zoftCallId == call["ultravoxCallId"]))).scalars().all()
        assert len(count) == 1


async def test_two_callers_racing_for_the_last_room(client, made):
    from app.database import async_session
    from app.models import InventoryBlock, Room
    from datetime import datetime

    day = _day()
    async with async_session() as db:
        rooms = (await db.execute(select(Room.id).order_by(Room.id))).scalars().all()
        start, end = datetime.combine(day, datetime.min.time()), datetime.combine(day + timedelta(days=2), datetime.min.time())
        for room_id in rooms[1:]:  # close every room but one
            block = InventoryBlock(roomId=room_id, start=start, end=end, source="MANUAL", notes="TEST race")
            db.add(block)
            await db.flush()
            made["blocks"].add(block.id)
        await db.commit()

    one, two = await asyncio.gather(
        _reserve(client, made, day, people="1", call={"ultravoxCallId": f"race-{uuid.uuid4()}"}),
        _reserve(client, made, day, people="1", call={"ultravoxCallId": f"race-{uuid.uuid4()}"}),
    )
    assert sorted([one["reserved"], two["reserved"]]) == [False, True]
    loser = one if not one["reserved"] else two
    assert loser["message"].startswith("NOT RESERVED")


async def test_convert_to_booking_replaces_the_hold_and_release_frees_rooms(client, made):
    day = _day()
    headers = await _login(client)
    held = await _reserve(client, made, day, people="2", call={"ultravoxCallId": f"conv-{uuid.uuid4()}"})
    enquiry = (await client.get(f"/api/enquiries/{held['enquiryId']}", headers=headers)).json()
    room_id = enquiry["hold"]["roomIds"][0]

    packages = (await client.get("/api/packages", headers=headers)).json()
    guest = await client.post("/api/guests", headers=headers, json={"firstName": "Res", "lastName": "Convert", "phone": f"9196{uuid.uuid4().int % 10**8:08d}"})
    booked = await client.post("/api/bookings", headers=headers, json={
        "guestId": guest.json()["id"], "roomId": room_id, "packageId": packages[0]["id"], "adults": 2,
        "checkIn": day.isoformat(), "checkOut": (day + timedelta(days=2)).isoformat(), "source": "PHONE",
        "enquiryId": held["enquiryId"],
    })
    assert booked.status_code in (200, 201), booked.text
    made["bookings"].add(booked.json()["id"])
    enquiry = (await client.get(f"/api/enquiries/{held['enquiryId']}", headers=headers)).json()
    assert enquiry["status"] == "CONVERTED" and enquiry["bookingId"] == booked.json()["id"] and enquiry["hold"] is None

    other = await _reserve(client, made, day + timedelta(days=10), people="2", call={"ultravoxCallId": f"rel-{uuid.uuid4()}"})
    released = await client.delete(f"/api/enquiries/{other['enquiryId']}/hold", headers=headers)
    assert released.status_code == 200 and released.json()["released"] == 1 and released.json()["hold"] is None


async def test_team_only_requests_and_missing_number(client, made):
    day = _day()
    wedding = await _reserve(client, made, day, what_for="Wedding")
    assert wedding["reserved"] is False and "save_enquiry" in wedding["message"]
    chat = await _reserve(client, made, day)  # no call id: a chat or a Zoft publish test
    assert chat["reserved"] is False and "phone call" in chat["message"]
    no_number = await _reserve(client, made, day, phone="", call={"ultravoxCallId": f"nonum-{uuid.uuid4()}"})
    assert no_number["reserved"] is False and "mobile number" in no_number["message"]


async def test_enquiry_saved_ping_pulls_in_the_background(client, monkeypatch):
    from app.routers import agent

    pulled = []

    async def fake_pull():
        pulled.append(True)

    monkeypatch.setattr(agent, "_pull_enquiries_now", fake_pull)
    assert (await client.post("/api/agent/enquiries/sync")).status_code == 401
    res = await client.post("/api/agent/enquiries/sync", headers={"x-srinamo-agent-key": KEY})
    assert res.status_code == 200 and res.json() == {"ok": True} and pulled == [True]


def test_room_plan_words_and_room_type_wishes():
    from types import SimpleNamespace as NS

    from app.services.reservations import plan_rooms, plan_text

    def room(n, kind, cap):
        return NS(roomNumber=n, roomType=NS(name=f"{kind} · {cap} guests", maxOccupancy=cap))

    rooms = [room(f"D{i}", "Deluxe", 4) for i in range(1, 6)] + [room("F8", "Family suite", 8), room("F10", "Family suite", 10), room("F12", "Family suite", 12)]
    picked, wish = plan_rooms(rooms, 28)
    assert wish == "" and plan_text(picked) == "one Family suite for 12, one Family suite for 10 and one Family suite for 8"
    picked, wish = plan_rooms(rooms, 28, "deluxe rooms")  # 7 Deluxe wanted, 5 exist: all 5 plus the snuggest suite
    assert wish == "partial" and plan_text(picked) == "one Family suite for 8 and 5 Deluxe rooms for 4 each"
    picked, wish = plan_rooms(rooms, 8, "Deluxe")
    assert wish == "all" and plan_text(picked) == "2 Deluxe rooms for 4 each"
    picked, wish = plan_rooms(rooms, 10, "family suite")
    assert wish == "all" and plan_text(picked) == "one Family suite for 10"
    picked, wish = plan_rooms(rooms, 3, "villa")
    assert wish == "none" and plan_text(picked) == "one Deluxe room for 4"
    assert plan_rooms(rooms, 61) == (None, "")


async def test_availability_describes_the_split_and_a_room_type_wish(client):
    day = _day()
    plain = (await _ask(client, "availability", {"check_in": day.isoformat(), "nights": "2", "adults": "3"})).json()
    assert plain["available"] and ", as " in plain["message"] and plain["plan"]
    asked = (await _ask(client, "availability", {"check_in": day.isoformat(), "nights": "2", "adults": "3", "room_type": "treehouse"})).json()
    assert asked["available"] and "There is no 'treehouse' room type here" in asked["message"]


def test_missed_call_alert_is_labelled_as_missed():
    from datetime import datetime, timezone

    from app.models import VoiceCall
    from app.services.email_templates import call_alert

    resort = {"name": "SriNamo Farms Resort", "phone": None, "email": "desk@example.com", "address": None, "map": ""}
    links = {"call": "https://crm.example/calls/1", "enquiry": None}
    silent = VoiceCall(zoftCallId="x", direction="inbound", fromNumber="919800000001", toNumber="918031131627",
                       startedAt=datetime.now(timezone.utc), durationSec=12, transcript="Agent: Hello, this is the assistant.")
    subject, html = call_alert(silent, None, resort, links)
    assert subject == "Missed call from +91 98000 00001" and "hung up without saying anything" in html
    talked = VoiceCall(zoftCallId="y", direction="inbound", fromNumber="919800000001", toNumber="918031131627",
                       startedAt=datetime.now(timezone.utc), durationSec=60, transcript="Agent: Hello.\nUser: I want a room.")
    subject, _ = call_alert(talked, None, resort, links)
    assert subject.startswith("Call back")


async def test_groups_below_the_minimum_are_turned_away_politely(client, made, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "AGENT_MIN_GUESTS", 10)
    day = _day()
    small = (await _ask(client, "availability", {"what_for": "Farm stay", "check_in": day.isoformat(), "nights": "1",
                                                 "adults": "4", "children": "2"})).json()
    assert small["ok"] is False and small["message"].startswith("NOT ACCEPTED")
    assert "10 or more" in small["message"] and "complimentary" in small["message"] and "for 6" in small["message"]
    held = await _reserve(client, made, day, people="8", call={"ultravoxCallId": f"small-{uuid.uuid4()}"})
    assert held["reserved"] is False and held["message"].startswith("NOT ACCEPTED")
    big = (await _ask(client, "availability", {"what_for": "Farm stay", "check_in": day.isoformat(), "nights": "1",
                                               "adults": "8", "children": "2"})).json()
    assert not big["message"].startswith("NOT ACCEPTED")


async def test_a_number_the_guest_asked_for_wins_and_caller_id_is_kept(client, made):
    day = _day()
    call = {"ultravoxCallId": f"other-{uuid.uuid4()}", "callerNumber": "+91 98765 00002"}
    held = await _reserve(client, made, day, people="10", call=call, phone="+91 98765 44444")
    assert held["reserved"] is True and "9 8 7 6 5 4 4 4 4 4" in held["message"]
    headers = await _login(client)
    enquiry = (await client.get(f"/api/enquiries/{held['enquiryId']}", headers=headers)).json()
    assert enquiry["phone"] == "919876544444" and enquiry["alternatePhone"] == "919876500002"

