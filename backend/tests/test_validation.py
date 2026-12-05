"""QA fix plan, steps 1-4: request limits, billing totals, crashes, permissions.

Each test names the QA item it covers (APP-n in the fix plan). Runs against the
seeded database, like test_api.py.
"""

import uuid
from datetime import date, timedelta

import pytest
from httpx import ASGITransport, AsyncClient

FUTURE = (date.today() + timedelta(days=400)).isoformat()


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


async def _auth(client, email, password):
    res = await client.post("/api/auth/login", json={"email": email, "password": password})
    if res.status_code != 200:
        pytest.skip(f"seeded login {email} is not available ({res.status_code})")
    return {"Authorization": f"Bearer {res.json()['accessToken']}"}


async def _admin(client):
    return await _auth(client, "admin@srinamo.com", "admin123")


async def _reception(client):
    return await _auth(client, "reception@srinamo.com", "reception123")


async def _room(client, admin):
    types = (await client.get("/api/room-types", headers=admin)).json()
    room_type = min(types, key=lambda t: t["maxOccupancy"])
    res = await client.post("/api/rooms", headers=admin, json={
        "roomTypeId": room_type["id"], "roomNumber": f"V{uuid.uuid4().hex[:6]}", "floor": 9,
    })
    assert res.status_code in (200, 201), res.text
    return res.json()["id"], int(room_type["maxOccupancy"])


async def _guest(client, headers):
    res = await client.post("/api/guests", headers=headers, json={
        "firstName": "Valid", "lastName": "Test", "phone": f"9197{uuid.uuid4().int % 10**8:08d}",
    })
    assert res.status_code in (200, 201), res.text
    return res.json()["id"]


async def _package(client, headers):
    rows = (await client.get("/api/packages", headers=headers)).json()
    return next(row for row in rows if row.get("isActive", True))


async def _booking(client, headers, room_id, *, adults=1, children=0, day=FUTURE, guest_id=None, extra=None):
    package = await _package(client, headers)
    body = {
        "guestId": guest_id or await _guest(client, headers),
        "roomId": room_id,
        "packageId": package["id"],
        "checkIn": f"{day}T10:00:00",
        "checkOut": f"{day}T18:00:00",
        "adults": adults,
        "children": children,
        "source": "WALK_IN",
    }
    body.update(extra or {})
    return await client.post("/api/bookings", headers=headers, json=body), package


# APP-1: payments
async def test_payment_amount_limits_and_overpayment(client):
    admin = await _admin(client)
    room_id, _ = await _room(client, admin)
    res, package = await _booking(client, admin, room_id)
    assert res.status_code in (200, 201), res.text
    booking_id = res.json()["id"]
    pay = lambda amount, **kw: client.post("/api/billing/payments", headers=admin, json={
        "bookingId": booking_id, "amount": amount, "method": "CASH", **kw})
    assert (await pay(-500)).status_code == 422
    assert (await pay(0)).status_code == 422
    over = await pay(float(package["pricePerPerson"]) + 1)
    assert over.status_code == 400 and "balance due" in over.text, over.text
    assert (await pay(float(package["pricePerPerson"]))).status_code in (200, 201)
    nothing = await pay(1)
    assert nothing.status_code == 400 and "Nothing is due" in nothing.text
    # An advance is capped by the bill too: the desk never collects more than is owed.
    advance = await pay(500, paymentType="ADVANCE")
    assert advance.status_code == 400 and "Nothing is due" in advance.text, advance.text


# APP-2 and APP-7: folio charges are positive and Booking.totalAmount follows the folio
async def test_folio_item_limits_and_total_sync(client):
    admin = await _admin(client)
    room_id, _ = await _room(client, admin)
    res, package = await _booking(client, admin, room_id)
    booking_id = res.json()["id"]
    item = lambda **kw: client.post(f"/api/billing/folio/{booking_id}/item", headers=admin, json={
        "description": "Extra", "category": "OTHER", "amount": 100, "quantity": 1, **kw})
    assert (await item(amount=-1000)).status_code == 422
    assert (await item(quantity=-5)).status_code == 422
    assert (await item(quantity=0)).status_code == 422
    assert (await item(description="   ")).status_code == 422
    assert (await item(quantity=2)).status_code in (200, 201)
    booking = (await client.get(f"/api/bookings/{booking_id}", headers=admin)).json()
    summary = (await client.get(f"/api/billing/summary/{booking_id}", headers=admin)).json()
    expected = float(package["pricePerPerson"]) + 200
    assert float(booking["totalAmount"]) == pytest.approx(expected)
    assert summary["totalCharges"] == pytest.approx(expected)


# APP-3: head counts and bed capacity (beds + extra bedding)
async def test_booking_head_count_and_capacity(client):
    admin = await _admin(client)
    room_id, beds = await _room(client, admin)
    res, _ = await _booking(client, admin, room_id, adults=-1)
    assert res.status_code == 422
    res, _ = await _booking(client, admin, room_id, adults=1, children=-5)
    assert res.status_code == 422
    res, _ = await _booking(client, admin, room_id, adults=0, children=0)
    assert res.status_code == 400
    res, _ = await _booking(client, admin, room_id, adults=beds + 2)
    assert res.status_code == 400 and "do not fit" in res.text, res.text
    amenities = (await client.get("/api/amenities", headers=admin)).json()
    bedding = next((a for a in amenities if a["name"] == "Extra bedding"), None)
    if bedding is None:
        pytest.skip("Extra bedding amenity is not seeded")
    res, _ = await _booking(client, admin, room_id, adults=beds + 2, extra={
        "amenitySelections": [{"amenityId": bedding["id"], "quantity": 2}]})
    assert res.status_code in (200, 201), res.text


# APP-4: past dates are admin-only
async def test_past_check_in_admin_only(client):
    admin = await _admin(client)
    reception = await _reception(client)
    room_id, _ = await _room(client, admin)
    past = (date.today() - timedelta(days=30)).isoformat()
    res, _ = await _booking(client, reception, room_id, day=past)
    assert res.status_code == 400 and "past" in res.text, res.text
    res, _ = await _booking(client, admin, room_id, day=past)
    assert res.status_code in (200, 201), res.text


# APP-5: check-in head count is checked against capacity and reprices the package
async def test_check_in_capacity_and_reprice(client):
    admin = await _admin(client)
    room_id, beds = await _room(client, admin)
    # Check-in is only allowed on or after the stay's start day.
    from app.validation import today_ist
    res, package = await _booking(client, admin, room_id, adults=1, day=today_ist().isoformat())
    assert res.status_code in (200, 201), res.text
    booking_id = res.json()["id"]
    too_many = await client.patch(f"/api/bookings/{booking_id}/status", headers=admin, json={
        "status": "CHECKED_IN", "actualAdults": beds + 1, "actualChildren": 0})
    assert too_many.status_code == 400 and "do not fit" in too_many.text, too_many.text
    ok = await client.patch(f"/api/bookings/{booking_id}/status", headers=admin, json={
        "status": "CHECKED_IN", "actualAdults": 2, "actualChildren": 0})
    assert ok.status_code == 200, ok.text
    folio = (await client.get(f"/api/billing/folio/{booking_id}", headers=admin)).json()
    package_line = next(i for i in folio["items"] if i["category"] == "PACKAGE")
    assert package_line["quantity"] == 2
    booking = (await client.get(f"/api/bookings/{booking_id}", headers=admin)).json()
    assert float(booking["totalAmount"]) == pytest.approx(float(package["pricePerPerson"]) * 2)


# APP-6: activity participants and booking state
async def test_activity_participants_and_booking_state(client):
    admin = await _admin(client)
    room_id, _ = await _room(client, admin)
    res, _ = await _booking(client, admin, room_id)
    booking = res.json()
    activity = (await client.get("/api/activities", headers=admin)).json()[0]
    book = lambda **kw: client.post("/api/activities/bookings", headers=admin, json={
        "activityId": activity["id"], "guestId": booking["guestId"], "bookingId": booking["id"],
        "scheduledDate": FUTURE, "participants": 1, **kw})
    assert (await book(participants=-3)).status_code == 422
    assert (await book(participants=0)).status_code == 422
    assert (await book(scheduledDate="")).status_code == 400
    assert (await book(guestId=await _guest(client, admin))).status_code == 400
    cancel = await client.patch(f"/api/bookings/{booking['id']}/status", headers=admin, json={"status": "CANCELLED"})
    assert cancel.status_code == 200, cancel.text
    closed = await book()
    assert closed.status_code == 400 and "confirmed or checked-in" in closed.text, closed.text


# APP-7: no invoice for a zero total (all guests under 5 pay nothing)
async def test_zero_total_is_not_invoiced(client):
    admin = await _admin(client)
    room_id, _ = await _room(client, admin)
    res, _ = await _booking(client, admin, room_id, adults=0, children=1)
    assert res.status_code in (200, 201), res.text
    assert float(res.json()["totalAmount"]) == 0
    inv = await client.post(f"/api/billing/invoices/{res.json()['id']}", headers=admin, json={"isGstInvoice": False})
    assert inv.status_code == 400 and "Nothing to invoice" in inv.text, inv.text


# APP-10: a missing or bad event date is a 400, not a 500
async def test_event_date_is_validated(client):
    admin = await _admin(client)
    for bad in ("", "tomorrow"):
        res = await client.post("/api/events", headers=admin, json={"type": "WEDDING", "eventDate": bad, "venue": "LAWN", "pax": 80})
        assert res.status_code == 400, res.text
    assert (await client.post("/api/events", headers=admin, json={"type": "WEDDING", "eventDate": FUTURE, "pax": 0})).status_code == 422


# APP-11: READY orders stay on the kitchen board until served
async def test_kitchen_keeps_ready_orders(client):
    admin = await _admin(client)
    menu = (await client.get("/api/restaurant/menu", headers=admin)).json()
    item = (menu.get("data") if isinstance(menu, dict) else menu)[0]
    bad = await client.post("/api/restaurant/orders", headers=admin, json={
        "orderType": "DINE_IN", "items": [{"menuItemId": item["id"], "quantity": -2}]})
    assert bad.status_code == 422
    empty = await client.post("/api/restaurant/orders", headers=admin, json={"orderType": "DINE_IN", "items": []})
    assert empty.status_code == 422
    order = await client.post("/api/restaurant/orders", headers=admin, json={
        "orderType": "DINE_IN", "items": [{"menuItemId": item["id"], "quantity": 1}]})
    assert order.status_code in (200, 201), order.text
    order_id = order.json()["id"]
    for status in ("PREPARING", "READY"):
        r = await client.patch(f"/api/restaurant/orders/{order_id}/status", headers=admin, json={"status": status})
        assert r.status_code == 200, r.text
    board = (await client.get("/api/restaurant/orders/kitchen", headers=admin)).json()
    assert any(o["id"] == order_id and o["status"] == "READY" for o in board)
    await client.patch(f"/api/restaurant/orders/{order_id}/status", headers=admin, json={"status": "SERVED"})
    board = (await client.get("/api/restaurant/orders/kitchen", headers=admin)).json()
    assert not any(o["id"] == order_id for o in board)


# APP-12: a lead needs a name and a phone
async def test_lead_requires_name_and_phone(client):
    admin = await _admin(client)
    base = {"name": "Lead Test", "phone": "9876500000", "occasion": "STAY", "source": "PHONE"}
    assert (await client.post("/api/leads", headers=admin, json={**base, "name": ""})).status_code == 422
    assert (await client.post("/api/leads", headers=admin, json={**base, "phone": "  "})).status_code == 422
    assert (await client.post("/api/leads", headers=admin, json={**base, "phone": "12"})).status_code == 400
    assert (await client.post("/api/leads", headers=admin, json={**base, "expectedValue": -5})).status_code == 422


# APP-13: a partner needs a name and a 0-100% commission
async def test_partner_name_and_commission(client):
    admin = await _admin(client)
    assert (await client.post("/api/partners", headers=admin, json={"name": ""})).status_code == 422
    assert (await client.post("/api/partners", headers=admin, json={"name": "P", "commissionRate": 250})).status_code == 422
    zero = await client.post("/api/partners", headers=admin, json={"name": f"Zero {uuid.uuid4().hex[:4]}", "commissionRate": 0})
    assert zero.status_code in (200, 201), zero.text
    assert float(zero.json()["commissionRate"]) == 0


# APP-14, 15, 16: reception cannot read partners or events, or refund
async def test_reception_permissions(client):
    admin = await _admin(client)
    reception = await _reception(client)
    assert (await client.get("/api/partners", headers=reception)).status_code == 403
    assert (await client.get("/api/events", headers=reception)).status_code == 403
    assert (await client.get("/api/partners", headers=admin)).status_code == 200
    room_id, _ = await _room(client, admin)
    res, package = await _booking(client, admin, room_id)
    booking_id = res.json()["id"]
    await client.post("/api/billing/payments", headers=admin, json={
        "bookingId": booking_id, "amount": float(package["pricePerPerson"]), "method": "CASH"})
    refund = {"bookingId": booking_id, "amount": 10, "method": "CASH"}
    assert (await client.post("/api/billing/refunds", headers=reception, json=refund)).status_code == 403
    assert (await client.post("/api/billing/refunds", headers=admin, json=refund)).status_code in (200, 201)


# APP-17: an admin cannot lock everyone out
async def test_admin_cannot_deactivate_self(client):
    admin = await _admin(client)
    me = (await client.get("/api/auth/me", headers=admin)).json()
    me = me.get("user", me)
    res = await client.patch(f"/api/users/{me['id']}/deactivate", headers=admin)
    assert res.status_code == 400 and "own account" in res.text, res.text
    demote = await client.patch(f"/api/users/{me['id']}", headers=admin, json={"role": "RECEPTIONIST"})
    others = [u for u in (await client.get("/api/users", headers=admin)).json()
              if u["role"] == "ADMIN" and u["isActive"] and u["id"] != me["id"]]
    if not others:
        assert demote.status_code == 400 and "last active admin" in demote.text, demote.text


# APP-18, 19: room search rejects inverted dates; today's room state only affects today
async def test_room_availability_dates_and_status(client):
    admin = await _admin(client)
    bad = await client.get("/api/rooms/available", headers=admin, params={"checkIn": "2027-01-10", "checkOut": "2027-01-05"})
    assert bad.status_code == 400
    room_id, _ = await _room(client, admin)
    r = await client.patch(f"/api/rooms/{room_id}/status", headers=admin, json={"status": "OCCUPIED"})
    assert r.status_code == 200, r.text
    today = date.today().isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    now = (await client.get("/api/rooms/available", headers=admin, params={"checkIn": today, "checkOut": tomorrow})).json()
    later = (await client.get("/api/rooms/available", headers=admin, params={"checkIn": FUTURE, "checkOut": f"{FUTURE}T23:00:00"})).json()
    assert room_id not in {r["id"] for r in now}
    assert room_id in {r["id"] for r in later}
