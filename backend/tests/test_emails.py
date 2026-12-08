"""CRM emails through the Zoft flow: queueing, test-inbox redirect, sending, retries, booking
confirmation, day-before reminder, new-call alert and the admin email log.

The Zoft flow is faked with httpx.MockTransport. These tests write bookings, rooms and calls into the
database they run against: run them only on a throw-away database (see README).
"""
import json
import uuid
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from httpx import ASGITransport, AsyncClient


class FakeFlow:
    def __init__(self):
        self.sent: list[dict] = []
        self.fail = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["x-srinamo-secret"] == "s" * 48
        body = json.loads(request.content)
        if self.fail:
            return httpx.Response(500, json={"success": False, "message": "Request failed with status code 500"})
        self.sent.append(body)
        return httpx.Response(200, json={"success": True, "data": {"status": "SUCCEEDED", "output": {"ok": True, "providerMessageId": f"gm-{len(self.sent)}"}}})


@pytest.fixture
def flow(monkeypatch):
    from app.config import get_settings
    from app.services import email

    s = get_settings()
    for key, value in {
        "EMAIL_ENABLED": True, "ZOFT_EMAIL_WEBHOOK_URL": "https://zoft.test/api/webhooks/f/sync", "ZOFT_EMAIL_SECRET": "s" * 48,
        "EMAIL_TEST_RECIPIENT": "", "PUBLIC_BASE_URL": "https://crm.test", "ZOFT_SYNC_TEST_CALLS": False,
    }.items():
        monkeypatch.setattr(s, key, value)
    fake = FakeFlow()
    monkeypatch.setattr(email, "TRANSPORT", httpx.MockTransport(fake.handler))
    return fake


@pytest.fixture
async def client():
    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


@pytest.fixture(autouse=True)
def _clear_login_limit():
    from app.services.safety import _buckets
    _buckets.clear()
    yield


async def _auth(client, email, password) -> dict:
    res = await client.post("/api/auth/login", json={"email": email, "password": password})
    if res.status_code != 200:
        pytest.skip(f"seeded login {email} is not available ({res.status_code})")
    return {"Authorization": f"Bearer {res.json()['accessToken']}"}


# ---- queue and send ------------------------------------------------------------------------------

async def test_queue_skip_redirect_and_dedupe(flow, monkeypatch):
    from app.config import get_settings
    from app.database import async_session
    from app.services.email import dispatch, enqueue_email

    tag = uuid.uuid4().hex[:8]
    async with async_session() as db:
        no_address = await enqueue_email(db, kind="test", to="not an email", subject="x", html="<p>x</p>", idempotency_key=f"t:{tag}:a")
        assert no_address.status == "SKIPPED" and "No valid email" in no_address.error

        monkeypatch.setattr(get_settings(), "EMAIL_TEST_RECIPIENT", "inbox@test.example")
        row = await enqueue_email(db, kind="test", to="Guest@Example.com", subject="Hello", html="<p>x</p>", idempotency_key=f"t:{tag}:b")
        assert row.toEmail == "inbox@test.example" and row.intendedTo == "guest@example.com"
        assert row.subject == "Hello" and "instead of guest@example.com" in row.html  # real subject, note in the body
        same = await enqueue_email(db, kind="test", to="guest@example.com", subject="Hello", html="<p>x</p>", idempotency_key=f"t:{tag}:b")
        assert same.id == row.id  # one email per key
        await db.commit()
        row = await dispatch(db, row)
        assert row.status == "SENT" and row.providerMessageId == "gm-1" and row.sentAt is not None
        assert flow.sent[0]["to"] == "inbox@test.example" and flow.sent[0]["kind"] == "test"

        monkeypatch.setattr(get_settings(), "EMAIL_ENABLED", False)
        off = await enqueue_email(db, kind="test", to="guest@example.com", subject="x", html="<p>x</p>", idempotency_key=f"t:{tag}:c")
        assert off.status == "SKIPPED" and "EMAIL_ENABLED" in off.error
        await db.commit()


async def test_failure_retries_then_fails(flow):
    from app.database import async_session
    from app.services.email import enqueue_email, send

    flow.fail = True
    async with async_session() as db:
        row = await enqueue_email(db, kind="test", to="guest@example.com", subject="x", html="<p>x</p>", idempotency_key=f"t:{uuid.uuid4().hex}")
        await db.commit()
        for expected in ("PENDING", "PENDING", "FAILED"):
            row = await send(db, row)
            assert row.status == expected, row.error
        assert row.attempts == 3 and "500" in row.error


def test_templates_escape_guest_text():
    from types import SimpleNamespace
    from decimal import Decimal

    from app.services.email_templates import booking_confirmation

    ctx = {"guestName": "<script>x</script>", "code": "SNF-1", "checkIn": "Sat, 20 Dec 2026", "checkOut": "Mon, 22 Dec 2026",
           "days": 2, "adults": 2, "children": 1, "rooms": ["Cottage · 101"], "package": SimpleNamespace(name="Stay", includes="Meals <b>", startsAt="11:00 AM", endsAt="10:00 AM"),
           "addons": [], "total": Decimal("12000"), "paid": Decimal("2000"), "balance": Decimal("10000"), "requests": "veg & jain"}
    subject, html = booking_confirmation(ctx, {"name": "SriNamo Farms", "map": "https://maps.example", "phone": "+91 1", "email": None, "address": None})
    assert subject == "Your stay at SriNamo Farms is confirmed" and "SNF-1" in html
    assert "<script>" not in html and "&lt;script&gt;" in html and "veg &amp; jain" in html
    assert "₹12,000" in html and "Balance due" in html and "11:00 AM to 10:00 AM" in html


# ---- booking confirmation and day-before reminder ------------------------------------------------

async def _booking(client, headers, email: str | None, day: date) -> dict:
    packages = (await client.get("/api/packages", headers=headers)).json()
    types = (await client.get("/api/room-types", headers=headers)).json()
    room = await client.post("/api/rooms", headers=headers, json={"roomTypeId": types[0]["id"], "roomNumber": f"E{uuid.uuid4().hex[:6]}", "floor": 9})
    assert room.status_code in (200, 201), room.text
    guest = await client.post("/api/guests", headers=headers, json={
        "firstName": "Mail", "lastName": "Test", "phone": f"9197{uuid.uuid4().int % 10**8:08d}", **({"email": email} if email else {}),
    })
    assert guest.status_code in (200, 201), guest.text
    res = await client.post("/api/bookings", headers=headers, json={
        "guestId": guest.json()["id"], "roomId": room.json()["id"], "packageId": packages[0]["id"],
        "checkIn": f"{day.isoformat()}T00:00:00", "checkOut": f"{(day + timedelta(days=2)).isoformat()}T00:00:00",
        "adults": 2, "source": "WALK_IN",
    })
    assert res.status_code in (200, 201), res.text
    return res.json()


async def test_booking_sends_confirmation_and_reminder(client, flow):
    from sqlalchemy import select

    from app.database import async_session
    from app.models import EmailOutbox
    from app.services.crm_emails import queue_checkin_reminders

    admin = await _auth(client, "admin@srinamo.com", "admin123")
    day = date(2029, 1, 1) + timedelta(days=uuid.uuid4().int % 700)
    booking = await _booking(client, admin, f"mail-{uuid.uuid4().hex[:6]}@example.com", day)

    async with async_session() as db:
        rows = (await db.execute(select(EmailOutbox).where(EmailOutbox.relatedId == booking["id"]))).scalars().all()
        assert [(r.kind, r.status) for r in rows] == [("booking-confirmation", "SENT")]
        assert rows[0].subject.startswith("Your ") and "[TEST" not in rows[0].subject and booking["bookingCode"] in rows[0].html

        queued = await queue_checkin_reminders(db, today=day - timedelta(days=1))
        assert queued >= 1
        again = await queue_checkin_reminders(db, today=day - timedelta(days=1))  # the 17:00 run
        rows = (await db.execute(select(EmailOutbox).where(EmailOutbox.relatedId == booking["id"]))).scalars().all()
        assert sorted(r.kind for r in rows) == ["booking-confirmation", "checkin-reminder"]  # one reminder only
        reminder = next(r for r in rows if r.kind == "checkin-reminder")
        assert reminder.status == "SENT" and "photo ID" in reminder.html
        assert again >= 0


async def test_booking_without_email_is_logged_as_skipped(client, flow):
    from sqlalchemy import select

    from app.database import async_session
    from app.models import EmailOutbox

    admin = await _auth(client, "admin@srinamo.com", "admin123")
    booking = await _booking(client, admin, None, date(2031, 1, 1) + timedelta(days=uuid.uuid4().int % 300))
    async with async_session() as db:
        row = (await db.execute(select(EmailOutbox).where(EmailOutbox.relatedId == booking["id"]))).scalar_one()
        assert row.status == "SKIPPED" and "No valid email" in row.error


async def test_booking_survives_a_broken_email_flow(client, flow):
    flow.fail = True
    admin = await _auth(client, "admin@srinamo.com", "admin123")
    booking = await _booking(client, admin, "guest@example.com", date(2032, 1, 1) + timedelta(days=uuid.uuid4().int % 300))
    assert booking["id"] and booking["status"] == "CONFIRMED"


# ---- new-call alert ------------------------------------------------------------------------------

async def test_call_alert_waits_for_enquiry_then_sends_once(client, flow):
    from sqlalchemy import select

    from app.database import async_session
    from app.models import EmailOutbox, Enquiry, EnquirySource, EnquiryType, ResortProfile, VoiceCall
    from app.services.crm_emails import queue_call_alerts

    admin = await _auth(client, "admin@srinamo.com", "admin123")
    current = (await client.get("/api/settings/resort", headers=admin)).json()
    saved = await client.put("/api/settings/resort", headers=admin, json={**current, "name": current.get("name") or "SriNamo Farms", "email": "frontdesk@example.com"})
    assert saved.status_code == 200, saved.text
    try:
        await _alert_checks(flow)
    finally:  # other tests expect the resort profile as they left it
        await client.put("/api/settings/resort", headers=admin, json=current)


async def _alert_checks(flow):
    from sqlalchemy import select

    from app.database import async_session
    from app.models import EmailOutbox, Enquiry, EnquirySource, EnquiryType, VoiceCall
    from app.services.crm_emails import queue_call_alerts

    now = datetime.now(timezone.utc)
    tag = uuid.uuid4().hex[:8]
    async with async_session() as db:
        fresh = VoiceCall(zoftCallId=f"fresh-{tag}", direction="inbound", startedAt=now - timedelta(minutes=4),
                          zoftUpdatedAt=now - timedelta(seconds=30), durationSec=120, status="completed", recordingState="NONE")
        enquiry = Enquiry(callerName="Asha <b>", phone="919000000009", enquiryType=EnquiryType.ROOM_STAY, source=EnquirySource.AI_CALL,
                          callDirection="INCOMING", status="NEW", adults=3, children=1, foodPreference="Jain")
        db.add_all([fresh, enquiry])
        await db.flush()
        linked = VoiceCall(zoftCallId=f"linked-{tag}", direction="inbound", startedAt=now - timedelta(minutes=3),
                           zoftUpdatedAt=now - timedelta(minutes=1), durationSec=90, status="completed", enquiryId=enquiry.id,
                           shortSummary="Wants a stay", recordingState="NONE")
        old = VoiceCall(zoftCallId=f"old-{tag}", direction="inbound", startedAt=now - timedelta(days=2), status="completed", recordingState="NONE")
        out = VoiceCall(zoftCallId=f"out-{tag}", direction="outbound", startedAt=now - timedelta(minutes=30), status="completed", recordingState="NONE")
        db.add_all([linked, old, out])
        await db.commit()

        await queue_call_alerts(db)
        keys = set((await db.execute(select(EmailOutbox.idempotencyKey).where(EmailOutbox.kind == "call-alert"))).scalars())
        assert f"email:call-alert:{linked.id}" in keys          # has its enquiry: sent straight away
        assert f"email:call-alert:{fresh.id}" not in keys       # no enquiry yet, ended 30 seconds ago: wait
        assert f"email:call-alert:{old.id}" not in keys and f"email:call-alert:{out.id}" not in keys
        sent = (await db.execute(select(EmailOutbox).where(EmailOutbox.idempotencyKey == f"email:call-alert:{linked.id}"))).scalar_one()
        assert sent.status == "SENT" and sent.intendedTo == "frontdesk@example.com"
        assert "Asha &lt;b&gt;" in sent.html and "Jain" in sent.html and f"https://crm.test/calls/{linked.id}" in sent.html

        fresh.zoftUpdatedAt = now - timedelta(minutes=12)  # still no enquiry 12 minutes later: alert anyway
        await db.commit()
        await queue_call_alerts(db)
        await queue_call_alerts(db)
        rows = (await db.execute(select(EmailOutbox).where(EmailOutbox.idempotencyKey == f"email:call-alert:{fresh.id}"))).scalars().all()
        assert len(rows) == 1 and "Not shared yet" in rows[0].html


# ---- admin email log -----------------------------------------------------------------------------

async def test_email_log_admin_only_resend_and_test(client, flow):
    admin = await _auth(client, "admin@srinamo.com", "admin123")
    reception = await _auth(client, "reception@srinamo.com", "reception123")
    assert (await client.get("/api/emails", headers=reception)).status_code == 403
    assert (await client.post("/api/emails/test", headers=reception, json={})).status_code == 403

    status = (await client.get("/api/emails/status", headers=admin)).json()
    assert status["enabled"] and status["configured"]
    test = await client.post("/api/emails/test", headers=admin, json={"to": "owner@example.com"})
    assert test.status_code == 200 and test.json()["status"] == "SENT"

    flow.fail = True
    from app.database import async_session
    from app.services.email import enqueue_email, send
    async with async_session() as db:
        row = await enqueue_email(db, kind="test", to="owner@example.com", subject="x", html="<p>x</p>", idempotency_key=f"t:{uuid.uuid4().hex}")
        await db.commit()
        for _ in range(3):
            row = await send(db, row)
        failed_id = row.id
    flow.fail = False
    again = await client.post(f"/api/emails/{failed_id}/resend", headers=admin)
    assert again.status_code == 200 and again.json()["status"] == "SENT" and again.json()["id"] != failed_id
    listed = (await client.get("/api/emails", headers=admin, params={"status": "FAILED"})).json()
    assert any(r["id"] == failed_id for r in listed["data"])
    preview = await client.get(f"/api/emails/{failed_id}/preview", headers=admin)
    assert preview.status_code == 200 and "default-src 'none'" in preview.headers["content-security-policy"]


def test_subjects_read_like_real_emails():
    from datetime import datetime, timezone
    from types import SimpleNamespace as NS

    from app.models import EnquiryType, VoiceCall
    from app.services.email_templates import call_alert, date_range, phone_text, reservation_alert

    utc = timezone.utc
    assert phone_text("919876543210") == "+91 98765 43210" and phone_text("12513062944") == "+1 251 306 2944"
    assert date_range(datetime(2026, 12, 11, tzinfo=utc), datetime(2026, 12, 16, tzinfo=utc)) == "11–16 Dec"
    assert date_range(datetime(2026, 12, 30, tzinfo=utc), datetime(2027, 1, 2, tzinfo=utc)) == "30 Dec – 2 Jan"
    assert date_range(datetime(2026, 12, 12, tzinfo=utc), datetime(2026, 12, 12, tzinfo=utc)) == "Sat 12 Dec"

    resort = {"name": "SriNamo Farms Resort", "phone": None, "email": "desk@example.com", "address": None, "map": ""}
    enquiry = NS(id="e1", callerName="Michael Agarwal", phone="919876543210", enquiryType=EnquiryType.ROOM_STAY,
                 preferredCheckIn=datetime(2026, 12, 11, tzinfo=utc), preferredCheckOut=datetime(2026, 12, 16, tzinfo=utc),
                 adults=2, children=2, foodPreference="Jain", notes="")
    hold = {"rooms": [{"roomNumber": "0022", "roomType": "Deluxe · 4 guests"}]}
    subject, _ = reservation_alert(enquiry, hold, resort, {"enquiry": "https://crm/e/1"})
    assert subject == "New reservation: Michael Agarwal, 11–16 Dec, 4 guests (payment pending)"
    call = VoiceCall(zoftCallId="z", direction="inbound", fromNumber="919876543210", toNumber="918031131627",
                     startedAt=datetime.now(utc), durationSec=200, transcript="Agent: Hi.\nUser: Book a stay.")
    links = {"call": "https://crm/c/1", "enquiry": "https://crm/e/1"}
    assert call_alert(call, enquiry, resort, links, hold)[0] == "Call summary: Michael Agarwal's reservation, 11–16 Dec (payment pending)"
    assert call_alert(call, enquiry, resort, links)[0] == "New enquiry: Michael Agarwal, farm stay 11–16 Dec, 4 guests"
    retreat = NS(**{**vars(enquiry), "enquiryType": EnquiryType.EVENT, "notes": "What for: Corporate retreat\nLanguage: English"})
    assert call_alert(call, retreat, resort, links)[0] == "New enquiry: Michael Agarwal, corporate retreat 11–16 Dec, 4 guests"
    for subject in (call_alert(call, enquiry, resort, links)[0], call_alert(call, None, resort, links)[0]):
        assert "AI assistant" not in subject and "[TEST" not in subject and "–" != subject[-1]
