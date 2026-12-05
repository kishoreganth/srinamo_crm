"""Front-desk and admin scenarios against a running backend (127 checks).

Walks a real resort day through the API: enquiry -> guest, capacity, package
pricing per day, double booking, edits, check-in with ID, restaurant, activities,
payments, invoice, check-out, housekeeping, cancellation fees and refunds,
role limits, simultaneous bookings, revenue, extra-bed stock, admin pricing
settings and lead conversion.

It writes bookings, so run it ONLY on a fresh throw-away database with the
seeded 8 rooms, never on the live one:

    docker compose -p srinamo_test up -d
    docker compose -p srinamo_test exec backend python scripts/e2e_scenarios.py
"""
import asyncio
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

BASE = "http://127.0.0.1:3000/api"
IST = ZoneInfo("Asia/Kolkata")
TODAY = datetime.now(IST).date()
results = []


def rec(kind, name, detail=""):
    results.append((kind, name, detail))
    print(f"[{kind}] {name}" + (f" -- {detail}" if detail else ""), flush=True)


def check(cond, name, detail=""):
    rec("PASS" if cond else "FAIL", name, detail)
    return cond


def d(offset):
    return (TODAY + timedelta(days=offset)).isoformat()


async def login(c, email, pw):
    r = await c.post(f"{BASE}/auth/login", json={"email": email, "password": pw})
    r.raise_for_status()
    body = r.json()
    tok = body.get("accessToken") or body.get("access_token") or body.get("token")
    return {"Authorization": f"Bearer {tok}"}


async def main():
    async with httpx.AsyncClient(timeout=30, limits=httpx.Limits(max_keepalive_connections=0)) as c:
        A = await login(c, "admin@srinamo.com", "admin123")
        R = await login(c, "reception@srinamo.com", "reception123")

        async def get(path, h=R, **kw):
            return await c.get(BASE + path, headers=h, **kw)

        async def post(path, body=None, h=R, **kw):
            return await c.post(BASE + path, json=body, headers=h, **kw)

        async def patch(path, body, h=R):
            return await c.patch(BASE + path, json=body, headers=h)

        async def put(path, body, h=R):
            return await c.put(BASE + path, json=body, headers=h)

        rooms = (await get("/rooms")).json()
        rooms = rooms["data"] if isinstance(rooms, dict) else rooms
        by_no = {r["roomNumber"]: r for r in rooms}
        rec("INFO", "Rooms in DB", ", ".join(f"{r['roomNumber']}({r['roomType']['maxOccupancy'] if r.get('roomType') else '?'})" for r in rooms))
        packages = (await get("/packages")).json()
        pk = {p["name"]: p for p in packages}
        P_DAY = pk["07:30 to 17:00"]           # 2600 pp
        amen = {a["name"]: a for a in (await get("/amenities")).json()}
        menu = (await get("/restaurant/menu")).json()
        acts = {a["name"]: a for a in (await get("/activities")).json()}
        DLX1, DLX2, DLX3, DLX4, DLX5 = (by_no[n]["id"] for n in ["0022", "0033", "0044", "0055", "0066"])
        FAM8, FAM10, FAM12 = by_no["0011"]["id"], by_no["0111"]["id"], by_no["0112"]["id"]

        async def new_guest(first, phone, h=R):
            r = await post("/guests", {"firstName": first, "lastName": "Test", "phone": phone, "whatsappConsent": True}, h)
            assert r.status_code in (200, 201), r.text
            return r.json()["id"]

        async def book(guest, rooms_, ci, co, adults, children=0, pkg=P_DAY, amen_sel=None, h=R, source="PHONE"):
            body = {"guestId": guest, "roomId": rooms_[0], "roomIds": rooms_, "checkIn": ci, "checkOut": co,
                    "adults": adults, "children": children, "packageId": pkg["id"], "source": source,
                    "amenitySelections": amen_sel or []}
            return await post("/bookings", body, h)

        # ---------- 1. Phone enquiry -> guest ----------
        r = await post("/enquiries", {"callerName": "Ravi Kumar", "phone": "9876500001", "adults": 6, "children": 2,
                                      "preferredCheckIn": d(10), "preferredCheckOut": d(11), "notes": "Family outing"})
        check(r.status_code in (200, 201), "1a Reception logs a phone enquiry", f"{r.status_code}")
        enq = r.json()
        r = await get("/enquiries/lookup", params={"phone": "9876500001"})
        check(r.status_code == 200, "1b Lookup caller by phone", f"{r.status_code}")
        r = await post(f"/enquiries/{enq['id']}/guest")
        check(r.status_code == 200 and r.json().get("created"), "1c Convert enquiry into a guest", r.text[:120])
        ravi = r.json()["guestId"]
        r = await post(f"/enquiries/{enq['id']}/guest")
        check(r.json().get("guestId") == ravi and not r.json().get("created"), "1d Converting again reuses the same guest (no duplicate)")

        # ---------- 2. Capacity rules ----------
        r = await book(ravi, [DLX1], d(10), d(11), 8, 2)
        check(r.status_code == 400, "2a 10 people in one 4-bed Deluxe is refused", f"{r.status_code} {r.text[:120]}")
        r = await book(ravi, [DLX1, DLX2], d(10), d(11), 8, 2)
        check(r.status_code == 400, "2b 10 people in two Deluxe (8 beds) is refused", f"{r.status_code}")
        r = await book(ravi, [DLX1], d(10), d(11), 5, 0, amen_sel=[{"amenityId": amen["Extra bedding"]["id"], "quantity": 1}])
        check(r.status_code in (200, 201), "2c 5 people in Deluxe + 1 extra bed is accepted", f"{r.status_code} {r.text[:120]}")
        if r.status_code < 300:
            await patch(f"/bookings/{r.json()['id']}/status", {"status": "CANCELLED"})
        r = await book(ravi, [FAM10], d(10), d(11), 8, 2,
                       amen_sel=[{"amenityId": amen["Steam bath"]["id"], "quantity": 3}])
        ok = check(r.status_code in (200, 201), "2d 8 adults + 2 under-5 in Family suite (10) accepted", f"{r.status_code} {r.text[:150]}")
        b_ravi = r.json() if ok else None

        # ---------- 3. Pricing ----------
        if b_ravi:
            exp = 2600 * 8 + 150 * 3
            check(float(b_ravi["totalAmount"]) == exp, "3a Price = package x paying adults (kids free) + add-ons",
                  f"got {b_ravi['totalAmount']} expected {exp}")
            s = (await get(f"/billing/summary/{b_ravi['id']}")).json()
            check(s["totalCharges"] == exp and s["balance"] == exp, "3b Bill summary matches booking total", json.dumps(s)[:150])
        g2 = await new_guest("Meena", "9876500002")
        r = await book(g2, [DLX3], d(12), d(14), 4)  # two nights
        two_night = r.json() if r.status_code < 300 else None
        if two_night:
            check(float(two_night["totalAmount"]) == 2600 * 4 * 2, "3c Two-day stay = package x 4 adults x 2 days",
                  f"total {two_night['totalAmount']} expected {2600*4*2}")
        r = await book(g2, [DLX4], f"{d(15)}T00:00:00", f"{d(15)}T23:59:00", 2)
        check(r.status_code in (200, 201) and float(r.json()["totalAmount"]) == 5200, "3d Same-day visit (how the form sends it) prices 2 x 2600", f"{r.status_code} {r.text[:100]}")

        # ---------- 4. Double booking ----------
        g3 = await new_guest("Arjun", "9876500003")
        r = await book(g3, [FAM10], d(10), d(11), 2)
        check(r.status_code == 409, "4a Same room, same date for another guest is refused", f"{r.status_code}")
        r = await book(g3, [FAM10], d(9), d(10), 2)
        check(r.status_code in (200, 201), "4b Back-to-back stay (checks out the day the next arrives) is allowed", f"{r.status_code} {r.text[:100]}")
        r = await book(g3, [DLX3], d(13), d(15), 2)
        check(r.status_code == 409, "4c Partial overlap with a 2-night stay is refused", f"{r.status_code}")
        r = await book(g3, [DLX5, FAM10], d(10), d(11), 4)
        check(r.status_code == 409, "4d Multi-room booking where one room is taken is refused", f"{r.status_code}")
        av = (await get("/rooms/available", params={"checkIn": d(10), "checkOut": d(11)})).json()
        nums = sorted(x["roomNumber"] for x in av)
        check("0111" not in nums and "0022" in nums, "4e Availability for that date hides the booked room", ",".join(nums))

        # ---------- 5. Input validation ----------
        r = await book(g3, [DLX5], d(-2), d(-1), 2)
        check(r.status_code == 400, "5a Reception cannot book a past date", f"{r.status_code}")
        r = await book(g3, [DLX5], d(-2), d(-1), 2, h=A)
        check(r.status_code in (200, 201), "5b Admin can record a past stay", f"{r.status_code} {r.text[:100]}")
        r = await book(g3, [DLX5], d(20), d(20), 2)
        check(r.status_code == 400, "5c Check-out same as check-in (no times) refused", f"{r.status_code}")
        r = await book(g3, [DLX5], d(21), d(20), 2)
        check(r.status_code == 400, "5d Check-out before check-in refused", f"{r.status_code}")
        r = await book(g3, [DLX5], d(20), d(21), 0, 0)
        check(r.status_code == 400, "5e Zero people refused", f"{r.status_code}")
        r = await book(g3, [DLX5], d(20), d(21), -1)
        check(r.status_code == 422, "5f Negative people refused", f"{r.status_code}")
        r = await post("/bookings", {"guestId": g3, "roomId": DLX5, "checkIn": d(20), "checkOut": d(21), "adults": 2})
        check(r.status_code == 400, "5g Booking without a day package refused", f"{r.status_code}")
        r = await book("00000000-0000-0000-0000-000000000000", [DLX5], d(20), d(21), 2)
        check(r.status_code in (400, 404), "5h Booking for a guest that does not exist is refused cleanly (not a crash)", f"{r.status_code}")
        r = await book(g3, [DLX5], "12/31/2026", d(21), 2)
        check(r.status_code == 400, "5i Bad date format gives a clear error", f"{r.status_code}")

        # ---------- 6. Editing a booking ----------
        if two_night:
            bid = two_night["id"]
            r = await put(f"/bookings/{bid}", {"adults": 6})
            check(r.status_code == 400, "6a Raising people above room capacity on edit is refused", f"{r.status_code}")
            r = await put(f"/bookings/{bid}", {"adults": 3})
            check(r.status_code == 200 and float(r.json()["totalAmount"]) == 2600 * 3 * 2, "6b Lowering adults reprices the bill (3 x 2 days)", f"{r.status_code} {r.json().get('totalAmount') if r.status_code==200 else r.text[:100]}")
            r = await put(f"/bookings/{bid}", {"checkIn": d(10), "checkOut": d(11), "roomId": FAM10})
            check(r.status_code == 409, "6c Moving into an already-booked room/date is refused", f"{r.status_code}")
            r = await put(f"/bookings/{bid}", {"roomId": DLX5})
            check(r.status_code == 200, "6d Moving the stay to another free room works", f"{r.status_code}")
            det = (await get(f"/bookings/{bid}")).json()
            room_nos = sorted(x["roomNumber"] for x in det.get("rooms", []))
            check(room_nos == ["0066"], "6e After the room move, the booking lists only the new room", f"rooms on booking: {room_nos}")
            av = (await get("/rooms/available", params={"checkIn": d(12), "checkOut": d(14)})).json()
            check("0044" in [x["roomNumber"] for x in av], "6f The old room is free again after the move",
                  f"available: {sorted(x['roomNumber'] for x in av)}")
        # multi-room date change probe
        g4 = await new_guest("Kavya", "9876500004")
        r = await book(g4, [DLX1, DLX2], d(30), d(31), 6)
        mr = r.json() if r.status_code < 300 else None
        g5 = await new_guest("Suresh", "9876500005")
        r = await book(g5, [DLX2], d(32), d(33), 2)
        if mr and r.status_code < 300:
            r2 = await put(f"/bookings/{mr['id']}", {"checkIn": d(32), "checkOut": d(33)})
            check(r2.status_code == 409, "6g Changing dates of a 2-room booking checks BOTH rooms for clashes",
                  f"{r2.status_code}: second room 0033 is already booked by another guest on the new dates")

        # ---------- 7. Today: arrival, check-in ----------
        g6 = await new_guest("Lakshmi", "9876500006")
        r = await book(g6, [DLX4], d(0), d(1), 3, 1, h=R, source="WALK_IN")
        walkin = r.json() if check(r.status_code in (200, 201), "7a Walk-in booking for today", f"{r.status_code} {r.text[:120]}") else None
        dash = (await get("/reports/dashboard")).json()
        today = (await get("/bookings/today")).json()
        check(walkin and any(x["id"] == walkin["id"] for x in today["arrivals"]), "7b Today's walk-in shows in today's arrivals",
              f"arrivals={len(today['arrivals'])}")
        if walkin:
            wid = walkin["id"]
            r = await patch(f"/bookings/{wid}/status", {"status": "CHECKED_IN", "actualAdults": 5, "actualChildren": 0})
            check(r.status_code == 400, "7c Check-in with more people than beds is refused", f"{r.status_code}")
            r = await patch(f"/bookings/{wid}/status", {"status": "CHECKED_IN", "actualAdults": 4, "actualChildren": 0})
            check(r.status_code == 200, "7d Check-in with actual head count (one more adult than booked)", f"{r.status_code} {r.text[:120]}")
            b = (await get(f"/bookings/{wid}")).json()
            check(float(b["totalAmount"]) == 2600 * 4, "7e Bill re-priced to actual 4 paying adults", f"{b['totalAmount']}")
            room = next(x for x in (await get("/rooms")).json() if x["id"] == DLX4)
            check(room["status"] == "OCCUPIED", "7f Room shows OCCUPIED after check-in", room["status"])
            r = await patch(f"/bookings/{wid}/status", {"status": "CHECKED_IN"})
            check(r.status_code == 400, "7g Checking in twice is refused", f"{r.status_code}")
        # ID upload rules
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        up = await c.post(BASE + "/upload/id-document", headers=R, files={"file": ("aadhaar.png", png, "image/png")})
        check(up.status_code == 200, "7h Reception can upload an ID file", f"{up.status_code}")
        bad = await c.post(BASE + "/upload/id-document", headers=R, files={"file": ("x.exe", b"MZ\x90\x00" * 10, "image/png")})
        check(bad.status_code == 400, "7i Non-image/PDF file (renamed .exe) is rejected", f"{bad.status_code}")
        g7 = await new_guest("Farhan", "9876500007")
        r = await book(g7, [DLX5], d(0), d(1), 2)
        if r.status_code < 300:
            r2 = await patch(f"/bookings/{r.json()['id']}/status", {"status": "CHECKED_IN", "primaryIdDocumentUrl": up.json()["url"]})
            check(r2.status_code == 200, "7j Reception checks in a guest WITH their ID", f"{r2.status_code}: {r2.text[:110]}")
            fname = up.json()["filename"]
            r3 = await get(f"/upload/id-document/{fname}")
            check(r3.status_code == 403, "7k ...but reception cannot open that ID afterwards (admin only)", f"{r3.status_code}")
            r3 = await get(f"/upload/id-document/{fname}", h=A)
            check(r3.status_code == 200, "7k2 Admin can open the stored ID", f"{r3.status_code}")
        # check-in on a future date
        r = await patch(f"/bookings/{b_ravi['id']}/status", {"status": "CHECKED_IN"}) if b_ravi else None
        if r is not None:
            check(r.status_code == 400, "7l Cannot check in a booking whose date is 10 days away",
                  f"{r.status_code} (checked in today for a stay on {d(10)})")


        # ---------- 8. Restaurant + activities on the stay ----------
        if walkin:
            item = menu[0]
            r = await post("/restaurant/orders", {"bookingId": wid, "guestId": walkin["guestId"], "orderType": "ROOM_SERVICE",
                                                  "items": [{"menuItemId": item["id"], "quantity": 3}]})
            check(r.status_code in (200, 201), "8a Room-service order on the stay", f"{r.status_code} {r.text[:100]}")
            order = r.json()
            k = (await get("/restaurant/orders/kitchen")).json()
            ids = [o["id"] for o in (k if isinstance(k, list) else sum(k.values(), []) if isinstance(k, dict) else [])]
            check(order["id"] in ids, "8b Order appears on the kitchen screen")
            for st in ("PREPARING", "READY", "SERVED"):
                r = await patch(f"/restaurant/orders/{order['id']}/status", {"status": st})
                check(r.status_code == 200, f"8c Kitchen moves order to {st}", f"{r.status_code} {r.text[:80]}")
            r = await patch(f"/restaurant/orders/{order['id']}/status", {"status": "DELIVERED"})
            check(r.status_code == 422, "8c2 Unknown kitchen status gives a clear error (not a crash)", f"{r.status_code}")
            r = await patch(f"/restaurant/orders/{order['id']}/status", {"status": "CANCELLED"})
            check(r.status_code == 403, "8c3 Reception cannot cancel an order already served", f"{r.status_code}")
            o2 = (await post("/restaurant/orders", {"bookingId": wid, "orderType": "ROOM_SERVICE",
                                                     "items": [{"menuItemId": menu[1]["id"], "quantity": 2}]})).json()
            before = (await get(f"/billing/summary/{wid}")).json()["totalCharges"]
            r = await patch(f"/restaurant/orders/{o2['id']}/status", {"status": "CANCELLED"})
            after = (await get(f"/billing/summary/{wid}")).json()["totalCharges"]
            check(r.status_code == 200 and round(before - after, 2) == round(float(menu[1]["price"]) * 2, 2),
                  "8c4 Cancelling a food order takes its charge off the bill", f"{before} -> {after}")
            folio = (await get(f"/billing/folio/{wid}")).json()
            food = [i for i in folio["items"] if i["category"] == "FOOD"]
            check(food and float(food[0]["amount"]) == float(item["price"]) * 3, "8d Food charge posted to the guest bill", f"{food}")
            cook = acts["Cooking Class"]
            r = await post("/activities/bookings", {"activityId": cook["id"], "guestId": walkin["guestId"], "bookingId": wid,
                                                    "scheduledDate": d(0), "participants": 8})
            check(r.status_code in (200, 201), "8e Book 8 people into Cooking Class (cap 10)", f"{r.status_code} {r.text[:100]}")
            act_booking = r.json()
            r = await post("/activities/bookings", {"activityId": cook["id"], "guestId": g3, "scheduledDate": d(0), "participants": 3})
            check(r.status_code == 400, "8f 3 more people (11 > 10) refused", f"{r.status_code} {r.text[:80]}")
            r = await post("/activities/bookings", {"activityId": cook["id"], "guestId": g3, "bookingId": wid, "scheduledDate": d(0), "participants": 1})
            check(r.status_code == 400, "8g Activity charged to someone else's booking refused", f"{r.status_code}")
            # cancel the activity -> does the charge leave the bill?
            r = await patch(f"/activities/bookings/{act_booking['id']}/status", {"status": "CANCELLED"})
            folio = (await get(f"/billing/folio/{wid}")).json()
            act_lines = [i for i in folio["items"] if i["category"] == "ACTIVITY"]
            check(r.status_code == 200 and not any(float(i["amount"]) > 0 for i in act_lines),
                  "8h Cancelling the activity removes its charge from the bill",
                  f"status {r.status_code}; activity lines still on bill: {[(i['description'], i['amount']) for i in act_lines]}")

        # ---------- 9. Payments, invoice, check-out ----------
        if walkin:
            s = (await get(f"/billing/summary/{wid}")).json()
            due = s["balance"]
            rec("INFO", "9 Bill before payment", json.dumps({k: s[k] for k in ("totalCharges", "totalPaid", "balance")}))
            r = await post("/billing/payments", {"bookingId": wid, "amount": 5000, "method": "UPI", "paymentType": "ADVANCE"})
            check(r.status_code in (200, 201), "9a Advance payment by UPI", f"{r.status_code}")
            r = await post("/billing/payments", {"bookingId": wid, "amount": due, "method": "CASH", "paymentType": "FINAL"})
            check(r.status_code == 400, "9b Paying more than the balance is refused", f"{r.status_code} {r.text[:80]}")
            r = await post("/billing/payments", {"bookingId": wid, "amount": -100, "method": "CASH"})
            check(r.status_code == 422, "9c Negative payment refused", f"{r.status_code}")
            r = await post("/billing/payments", {"bookingId": wid, "amount": round(due - 5000, 2), "method": "CARD", "paymentType": "FINAL"})
            check(r.status_code in (200, 201), "9d Final payment of the exact balance", f"{r.status_code} {r.text[:80]}")
            s = (await get(f"/billing/summary/{wid}")).json()
            check(abs(s["balance"]) < 0.01, "9e Balance is zero", json.dumps(s)[:120])
            r = await post("/billing/payments", {"bookingId": wid, "amount": 10, "method": "CASH"})
            check(r.status_code == 400, "9f Further payment refused when nothing is due", f"{r.status_code}")
            r = await post("/billing/payments", {"bookingId": wid, "amount": 50000, "method": "CASH", "paymentType": "ADVANCE"})
            check(r.status_code == 400, "9g An 'advance' on a fully-paid bill is refused (no over-collection)", f"{r.status_code}")
            if r.status_code < 300:
                s = (await get(f"/billing/summary/{wid}")).json()
                rec("INFO", "   balance now", str(s["balance"]))
                r = await post("/billing/refunds", {"bookingId": wid, "amount": 50000, "method": "CASH"}, h=R)
                check(r.status_code == 403, "9h Reception cannot issue refunds", f"{r.status_code}")
                r = await post("/billing/refunds", {"bookingId": wid, "amount": 50000, "method": "CASH", "notes": "over-collected"}, h=A)
                check(r.status_code in (200, 201), "9i Admin refunds the over-collection", f"{r.status_code}")
            r = await post(f"/billing/invoices/{wid}", {"isGstInvoice": True})
            check(r.status_code == 400, "9j GST invoice refused while GST % is not set (owner decision)", f"{r.status_code}")
            r = await post(f"/billing/invoices/{wid}", {"isGstInvoice": False})
            inv = r.json() if check(r.status_code in (200, 201), "9k Simple invoice generated", f"{r.status_code} {r.text[:100]}") else None
            if inv:
                pdf = await get(f"/billing/invoices/{inv['id']}/pdf")
                check(pdf.status_code == 200 and pdf.content[:4] == b"%PDF", "9l Invoice PDF downloads", f"{pdf.status_code} {len(pdf.content)} bytes")
                check(inv["invoiceNumber"].startswith("SNF-INV-"), "9m Invoice number format", inv["invoiceNumber"])
            r = await patch(f"/bookings/{wid}/status", {"status": "CHECKED_OUT"})
            check(r.status_code == 200, "9n Check-out", f"{r.status_code}")
            room = next(x for x in (await get("/rooms")).json() if x["id"] == DLX4)
            check(room["status"] == "CLEANING", "9o Room goes to CLEANING after check-out", room["status"])
            tasks = (await get("/housekeeping/tasks")).json()
            tasks = tasks["data"] if isinstance(tasks, dict) else tasks
            t = [x for x in tasks if x["roomId"] == DLX4 and x["status"] == "PENDING"]
            check(bool(t), "9p Cleaning task auto-created for housekeeping")
            av = [x["roomNumber"] for x in (await get("/rooms/available", params={"checkIn": d(0), "checkOut": d(1)})).json()]
            check("0055" not in av, "9q Dirty room is not sold for today", ",".join(sorted(av)))
            if t:
                r = await patch(f"/housekeeping/tasks/{t[0]['id']}", {"status": "COMPLETED"})
                room = next(x for x in (await get("/rooms")).json() if x["id"] == DLX4)
                check(room["status"] == "INSPECTED", "9r Cleaning done -> room ready (INSPECTED)", room["status"])
                av = [x["roomNumber"] for x in (await get("/rooms/available", params={"checkIn": d(0), "checkOut": d(1)})).json()]
                check("0055" in av, "9s Clean room can be sold again today")
            # charges after checkout
            r = await post("/restaurant/orders", {"bookingId": wid, "orderType": "ROOM_SERVICE", "items": [{"menuItemId": menu[0]["id"], "quantity": 1}]})
            check(r.status_code == 400, "9t Food cannot be added to a stay that already checked out", f"{r.status_code}")
            r = await post(f"/billing/folio/{wid}/item", {"description": "Minibar", "category": "OTHER", "amount": 100})
            check(r.status_code == 400, "9t2 Reception cannot add charges after check-out", f"{r.status_code}")
            r = await patch(f"/bookings/{wid}/status", {"status": "CHECKED_IN"})
            check(r.status_code == 400, "9u Checked-out stay cannot be checked in again", f"{r.status_code}")

        # ---------- 10. Checkout with balance ----------
        g8 = await new_guest("Priya", "9876500008")
        r = await book(g8, [FAM8], d(0), d(1), 4)
        if r.status_code < 300:
            bid = r.json()["id"]
            await patch(f"/bookings/{bid}/status", {"status": "CHECKED_IN"})
            r = await patch(f"/bookings/{bid}/status", {"status": "CHECKED_OUT"})
            check(r.status_code == 400 and "still due" in r.text, "10a Reception cannot check out a guest who owes money", f"{r.status_code} {r.text[:90]}")
            r = await patch(f"/bookings/{bid}/status", {"status": "CHECKED_OUT", "force": True})
            check(r.status_code == 400, "10b Reception cannot force it either", f"{r.status_code}")
            r = await patch(f"/bookings/{bid}/status", {"status": "CHECKED_OUT", "force": True}, h=A)
            check(r.status_code == 200, "10c Admin can override and check out with a balance", f"{r.status_code}")

        # ---------- 11. Cancellation / no-show / refund ----------
        g9 = await new_guest("Gopal", "9876500009")
        r = await book(g9, [FAM12], d(5), d(6), 6)
        if r.status_code < 300:
            cb = r.json()["id"]
            await post("/billing/payments", {"bookingId": cb, "amount": 5000, "method": "UPI", "paymentType": "ADVANCE"})
            r = await patch(f"/bookings/{cb}/status", {"status": "CANCELLED"}, )
            check(r.status_code == 200, "11a Reception cancels a booking with an advance", f"{r.status_code}")
            s = (await get(f"/billing/summary/{cb}")).json()
            b = (await get(f"/bookings/{cb}")).json()
            check(s["balance"] <= 0, "11b Cancelled booking no longer shows the guest owing money",
                  f"summary: charges {s['totalCharges']}, paid {s['totalPaid']}, balance {s['balance']}; booking.totalAmount {b['totalAmount']}")
            r = await post(f"/billing/folio/{cb}/item", {"description": "Cancellation fee", "category": "CANCELLATION_FEE", "amount": 1000})
            check(r.status_code == 403, "11b2 Reception cannot charge a cancellation fee", f"{r.status_code}")
            r = await post(f"/billing/folio/{cb}/item", {"description": "Cancellation fee", "category": "CANCELLATION_FEE", "amount": 1000}, h=A)
            s = (await get(f"/billing/summary/{cb}")).json()
            check(r.status_code == 200 and s["totalCharges"] == 1000 and s["balance"] == -4000,
                  "11b3 Admin keeps Rs 1,000 as a cancellation fee; Rs 4,000 is the guest's credit", json.dumps({k: s[k] for k in ("totalCharges","totalPaid","balance")}))
            r = await post("/billing/refunds", {"bookingId": cb, "amount": 6000, "method": "UPI"}, h=A)
            check(r.status_code == 400, "11c Refund larger than paid is refused", f"{r.status_code}")
            r = await post("/billing/refunds", {"bookingId": cb, "amount": 4000, "method": "UPI"}, h=A)
            s = (await get(f"/billing/summary/{cb}")).json()
            check(r.status_code in (200, 201) and abs(s["balance"]) < 0.01, "11d Admin refunds the Rs 4,000 credit; account settles at 0", f"{r.status_code} {s['balance']}")
            av = [x["roomNumber"] for x in (await get("/rooms/available", params={"checkIn": d(5), "checkOut": d(6)})).json()]
            check("0112" in av, "11e Cancelled room is free to sell again")
            r = await patch(f"/bookings/{cb}/status", {"status": "CHECKED_IN"})
            check(r.status_code == 400, "11f Cancelled booking cannot be checked in", f"{r.status_code}")
        # cancel a FUTURE booking for a room someone is in right now
        g10 = await new_guest("Deepa", "9876500010")
        r1 = await book(g10, [DLX1], d(0), d(1), 2)
        if r1.status_code < 300:
            await patch(f"/bookings/{r1.json()['id']}/status", {"status": "CHECKED_IN"})
            r2 = await book(g9, [DLX1], d(7), d(8), 2)
            if r2.status_code < 300:
                await patch(f"/bookings/{r2.json()['id']}/status", {"status": "CANCELLED"})
                room = next(x for x in (await get("/rooms")).json() if x["id"] == DLX1)
                check(room["status"] == "OCCUPIED", "11g Cancelling next week's booking does not mark today's occupied room as free",
                      f"room 0022 status is now {room['status']} while Deepa is checked in")
                av = [x["roomNumber"] for x in (await get("/rooms/available", params={"checkIn": d(0), "checkOut": d(1)})).json()]
                check("0022" not in av, "11h ...and that occupied room is not offered for today")
        r = await book(g9, [DLX3], d(40), d(41), 2)
        if r.status_code < 300:
            r2 = await patch(f"/bookings/{r.json()['id']}/status", {"status": "NO_SHOW"})
            check(r2.status_code == 400, "11i Cannot mark a no-show for a stay 40 days away", f"{r2.status_code}")
        r = await book(g9, [FAM12], d(0), d(1), 2)
        if r.status_code < 300:
            r2 = await patch(f"/bookings/{r.json()['id']}/status", {"status": "NO_SHOW"})
            s = (await get(f"/billing/summary/{r.json()['id']}")).json()
            check(r2.status_code == 200 and s["totalCharges"] == 0, "11j Mark today's arrival a no-show; nothing owed unless admin adds a fee", f"{r2.status_code} {s['totalCharges']}")

        # ---------- 12. Permissions ----------
        for path in ["/reports/revenue", "/reports/occupancy", "/leads", "/settings/resort", "/users", "/partners"]:
            r = await get(path)
            check(r.status_code == 403, f"12 Reception blocked from {path}", f"{r.status_code}")
        r = await post("/rooms", {"roomNumber": "9999", "roomTypeId": rooms[0]["roomTypeId"], "floor": 1})
        check(r.status_code == 403, "12 Reception cannot add rooms", f"{r.status_code}")
        r = await patch(f"/packages/{P_DAY['id']}", {"pricePerPerson": 10})
        check(r.status_code == 403, "12 Reception cannot change package prices", f"{r.status_code}")
        dash = (await get("/reports/dashboard")).json()
        check(not any("revenue" in k.lower() for k in dash), "12 Reception dashboard has no revenue figures", ",".join(dash)[:150])
        q = {"from": d(-7), "to": d(70)}
        r = await get("/reports/revenue", h=A, params=q)
        check(r.status_code == 200, "12 Admin sees revenue report", f"{r.status_code}")
        r = await c.get(BASE + "/bookings")
        check(r.status_code == 401, "12 No login -> no data", f"{r.status_code}")

        # ---------- 13. Two receptionists booking at the same moment ----------
        gs = [await new_guest(f"Rush{i}", f"98765001{i:02d}") for i in range(6)]
        rs = await asyncio.gather(*[book(g, [DLX2], d(50), d(51), 2) for g in gs])
        codes = [x.status_code for x in rs]
        check(codes.count(200) + codes.count(201) == 1 and all(x in (200, 201, 409) for x in codes),
              "13a 6 people grab the same room at once -> exactly 1 booking, others told 'not available'", str(codes))
        rooms_free = [DLX1, DLX2, DLX3, DLX4, DLX5, FAM8]
        rs = await asyncio.gather(*[book(g, [rid], d(60), d(61), 2) for g, rid in zip(gs, rooms_free)])
        codes = [x.status_code for x in rs]
        ok = [x.json()["bookingCode"] for x in rs if x.status_code < 300]
        check(all(x in (200, 201) for x in codes) and len(set(ok)) == len(ok),
              "13b 6 different rooms booked at the same moment all succeed with unique booking codes",
              f"{codes} {[x.text[:60] for x in rs if x.status_code >= 300][:2]}")

        # ---------- 14. Reports sanity ----------
        r = await get("/reports/dashboard", h=A)
        check(r.status_code == 200, "14a Admin dashboard loads", json.dumps(r.json())[:200])
        for p in ["/reports/occupancy", "/reports/food-sales", "/reports/guest-analytics"]:
            r = await get(p, h=A, params=q)
            check(r.status_code == 200, f"14 Admin report {p}", f"{r.status_code}")

        # ---------- 15. Revenue counts only real charges ----------
        rev = (await get("/reports/revenue", h=A, params=q)).json()
        expected = 0.0
        all_b = (await get("/bookings", h=A, params={"limit": 100})).json()["data"]
        for b in all_b:
            # Cancelled / no-show bookings carry only their cancellation fee in totalAmount.
            expected += float(b["totalAmount"])
        check(abs(rev["grandTotal"] - expected) < 1, "15 Revenue report = sum of live bookings' bills (no cancelled / no-show / voided)",
              f"report {rev['grandTotal']} vs bills {expected}; categories {rev['categoryTotals']}")

        # ---------- 16. Extra beds: Rs 50 per bed per day, stock 40 ----------
        eb = amen["Extra bedding"]
        check(float(eb["price"]) == 50 and eb.get("chargeType") == "PER_DAY" and eb.get("stockPerDay") == 40,
              "16a Extra bedding is Rs 50 / bed / day with 40 in stock", f"{eb.get('price')} {eb.get('chargeType')} {eb.get('stockPerDay')}")
        gx = await new_guest("Bedtest", "9876500200")
        r = await book(gx, [FAM12], d(80), d(82), 12, 0, amen_sel=[{"amenityId": eb["id"], "quantity": 2}])
        check(r.status_code < 300 and float(r.json()["totalAmount"]) == 2600 * 12 * 2 + 50 * 2 * 2,
              "16b 2 extra beds for 2 days = Rs 200 on top of the package", f"{r.status_code} {r.text[:120]}")
        r = await book(gx, [FAM10], d(80), d(81), 2, 0, amen_sel=[{"amenityId": eb["id"], "quantity": 37}])
        check(r.status_code < 300, "16c 37 more extra beds the same night (39 of 40 used)", f"{r.status_code} {r.text[:100]}")
        r = await book(gx, [FAM8], d(81), d(82), 2, 0, amen_sel=[{"amenityId": eb["id"], "quantity": 38}])
        check(r.status_code < 300, "16d Next day 38 more (2 from 16b still in use -> 40/40)", f"{r.status_code} {r.text[:100]}")
        r = await book(gx, [DLX1], d(80), d(81), 2, 0, amen_sel=[{"amenityId": eb["id"], "quantity": 2}])
        check(r.status_code == 400 and "left" in r.text, "16e Asking for 2 more when 1 is left is refused", f"{r.status_code} {r.text[:100]}")

        # ---------- 17. Admin pricing configuration ----------
        r = await post("/packages", {"name": "Overnight test tier", "pricePerPerson": 4500, "startsAt": "12:00", "endsAt": "11:00", "includes": "All meals"})
        check(r.status_code == 403, "17a Reception cannot add a package tier", f"{r.status_code}")
        r = await post("/packages", {"name": "Overnight test tier", "pricePerPerson": 4500, "startsAt": "12:00", "endsAt": "11:00", "includes": "All meals"}, h=A)
        check(r.status_code == 200, "17b Admin adds a new package tier (Rs 4,500)", f"{r.status_code} {r.text[:100]}")
        tier = r.json()
        r = await post("/packages", {"name": "overnight TEST tier", "pricePerPerson": 1, "startsAt": "1", "endsAt": "2"}, h=A)
        check(r.status_code == 409, "17c Duplicate package name refused", f"{r.status_code}")
        r = await post("/packages", {"name": "Free", "pricePerPerson": 0, "startsAt": "1", "endsAt": "2"}, h=A)
        check(r.status_code == 422, "17d Package with Rs 0 price refused", f"{r.status_code}")
        r = await book(gx, [DLX2], d(90), d(91), 2, pkg=tier)
        check(r.status_code < 300 and float(r.json()["totalAmount"]) == 9000, "17e Booking with the new tier charges 2 x 4,500", f"{r.text[:100]}")
        r = await c.delete(BASE + f"/packages/{tier['id']}", headers=A)
        check(r.status_code == 200 and r.json().get("hidden"), "17f Deleting a used tier hides it (old bills keep it)", r.text[:80])
        names = [p["name"] for p in (await get("/packages")).json()]
        check("Overnight test tier" not in names, "17g Hidden tier no longer offered to reception")
        r = await post("/amenities", {"name": "Kayaking", "price": 300, "chargeType": "PER_PERSON", "duration": "30 minutes"}, h=A)
        check(r.status_code == 200 and r.json().get("duration") == "30 minutes", "17h Admin adds a paid amenity with a duration", f"{r.status_code} {r.text[:120]}")
        r = await put("/settings/resort", {"name": "SriNamo Farms Resort", "childFreeAge": 6}, h=A)
        rules = (await get("/settings/booking-rules")).json()
        check(r.status_code == 200 and rules.get("childFreeAge") == 6, "17i Admin sets free-child age; reception sees it", json.dumps(rules))
        await put("/settings/resort", {"name": "SriNamo Farms Resort", "childFreeAge": 5}, h=A)

        # ---------- 18. Lead -> booking uses package pricing ----------
        r = await post("/leads", {"name": "Lead Family", "phone": "9876500300"}, h=A)
        if r.status_code < 300:
            lead = r.json()
            r = await post(f"/leads/{lead['id']}/convert-booking", {"roomId": DLX3, "checkIn": d(95), "checkOut": d(96), "adults": 3, "packageId": P_DAY["id"]}, h=A)
            check(r.status_code < 300 and float(r.json()["totalAmount"]) == 7800, "18 Lead converted to booking is priced 3 x 2,600 (was Rs 0)", f"{r.status_code} {r.text[:120]}")
        else:
            rec("FAIL", "18 create lead", r.text[:100])

        # ---------- 19. Reschedules ----------
        gr = await new_guest("Reschedule", "9876500400")
        r = await book(gr, [DLX4], d(100), d(101), 3, 1, amen_sel=[{"amenityId": eb["id"], "quantity": 1}])
        rb = r.json()
        check(r.status_code < 300 and float(rb["totalAmount"]) == 3 * 2600 + 50, "19a Book 1 day: 3 paying + 1 child + 1 extra bed = Rs 7,850", f"{rb.get('totalAmount')}")
        r = await put(f"/bookings/{rb['id']}", {"checkIn": d(102), "checkOut": d(105)})
        check(r.status_code == 200 and float(r.json()["totalAmount"]) == 3 * 2600 * 3 + 50 * 3,
              "19b Reschedule to a 3-day stay re-prices package and extra bed x 3 (Rs 23,550)", f"{r.status_code} {r.json().get('totalAmount') if r.status_code == 200 else r.text[:100]}")
        av = [x["roomNumber"] for x in (await get("/rooms/available", params={"checkIn": d(100), "checkOut": d(101)})).json()]
        check("0055" in av, "19c Old date is free again after the reschedule")
        av = [x["roomNumber"] for x in (await get("/rooms/available", params={"checkIn": d(103), "checkOut": d(104)})).json()]
        check("0055" not in av, "19d New dates are blocked for that room")
        go = await new_guest("Other", "9876500401")
        r = await book(go, [DLX5], d(110), d(111), 2)
        r = await put(f"/bookings/{rb['id']}", {"checkIn": d(110), "checkOut": d(111), "roomId": DLX5})
        check(r.status_code == 409, "19e Reschedule onto a room/date someone else has is refused", f"{r.status_code}")
        r = await put(f"/bookings/{rb['id']}", {"checkIn": d(-3), "checkOut": d(-2)})
        check(r.status_code == 400, "19f Reception cannot reschedule into the past", f"{r.status_code}")
        r = await put(f"/bookings/{rb['id']}", {"checkIn": d(103), "checkOut": d(103)})
        check(r.status_code == 400, "19g Check-out same as check-in (no times) refused on edit", f"{r.status_code}")
        r = await put(f"/bookings/{rb['id']}", {"checkIn": f"{d(103)}T00:00:00", "checkOut": f"{d(103)}T23:59:00"})
        check(r.status_code == 200 and float(r.json()["totalAmount"]) == 3 * 2600 + 50, "19h Shorten to a same-day visit re-prices to 1 day", f"{r.status_code} {r.json().get('totalAmount') if r.status_code == 200 else r.text[:100]}")
        r = await put(f"/bookings/{rb['id']}", {"checkIn": d(0), "checkOut": d(1)})
        check(r.status_code == 200, "19i Guest comes early: move the stay to today", f"{r.status_code} {r.text[:100]}")
        r = await patch(f"/bookings/{rb['id']}/status", {"status": "CHECKED_IN", "actualAdults": 3, "actualChildren": 1})
        check(r.status_code == 200, "19j ...and check them in today", f"{r.status_code} {r.text[:100]}")
        r = await put(f"/bookings/{rb['id']}", {"checkOut": d(3)})
        check(r.status_code == 400, "19k A checked-in stay cannot be rescheduled (only confirmed ones)", f"{r.status_code}")
        s19 = (await get(f"/billing/summary/{rb['id']}")).json()
        await post("/billing/payments", {"bookingId": rb["id"], "amount": s19["balance"], "method": "UPI", "paymentType": "FINAL"})
        r = await patch(f"/bookings/{rb['id']}/status", {"status": "CHECKED_OUT"})
        check(r.status_code == 200, "19l Pay by UPI and check out", f"{r.status_code}")

        # ---------- 20. Passwords: admin only ----------
        users = (await get("/users", h=A)).json()
        rec_user = next(u for u in users if u["email"] == "reception@srinamo.com")
        admin_user = next(u for u in users if u["email"] == "admin@srinamo.com")
        r = await post(f"/users/{rec_user['id']}/password", {"password": "newpass123"})
        check(r.status_code == 403, "20a Reception cannot change its own password", f"{r.status_code}")
        r = await patch(f"/users/{rec_user['id']}", {"password": "newpass123"})
        check(r.status_code == 403, "20b ...not through the edit route either", f"{r.status_code}")
        r = await post(f"/users/{admin_user['id']}/password", {"password": "hacked123"})
        check(r.status_code == 403, "20c Reception cannot change the admin's password", f"{r.status_code}")
        r = await post(f"/users/{rec_user['id']}/password", {"password": "short"}, h=A)
        check(r.status_code == 422, "20d Password under 8 characters refused", f"{r.status_code}")
        r = await post(f"/users/{rec_user['id']}/password", {"password": "Desk-2026!"}, h=A)
        check(r.status_code == 200, "20e Admin sets a new reception password", f"{r.status_code}")
        old = await c.post(f"{BASE}/auth/login", json={"email": "reception@srinamo.com", "password": "reception123"})
        new = await c.post(f"{BASE}/auth/login", json={"email": "reception@srinamo.com", "password": "Desk-2026!"})
        check(old.status_code == 401 and new.status_code == 200, "20f Old password no longer signs in; new one does", f"old {old.status_code} new {new.status_code}")
        r = await c.patch(f"{BASE}/users/{rec_user['id']}/deactivate", headers=A)
        r2 = await get("/bookings")
        again = await c.post(f"{BASE}/auth/login", json={"email": "reception@srinamo.com", "password": "Desk-2026!"})
        check(r.status_code == 200 and r2.status_code == 401 and again.status_code in (401, 403),
              "20g Deactivated account is locked out at once (open session and new sign-in)", f"session {r2.status_code} login {again.status_code}")
        r = await c.patch(f"{BASE}/users/{rec_user['id']}/activate", headers=A)
        await post(f"/users/{rec_user['id']}/password", {"password": "reception123"}, h=A)
        R2 = await login(c, "reception@srinamo.com", "reception123")
        check(r.status_code == 200 and (await c.get(f"{BASE}/bookings", headers=R2)).status_code == 200, "20h Admin reactivates the account and it works again")
        R.clear(); R.update(R2)
        r = await post(f"/users/{admin_user['id']}/password", {"password": "admin123"}, h=A)
        check(r.status_code == 200, "20i Admin can change their own password", f"{r.status_code}")

        # ---------- 21. Excel / CSV exports ----------
        import io as _io
        from openpyxl import load_workbook
        rng = {"from": d(-7), "to": d(120)}
        for kind in ["bookings", "payments", "activity-log", "revenue", "occupancy", "food-sales", "guests"]:
            r = await get(f"/exports/{kind}", params=rng)
            check(r.status_code == 403, f"21 Reception cannot download {kind}", f"{r.status_code}")
            r = await get(f"/exports/{kind}", h=A, params=rng)
            ok = r.status_code == 200 and r.content[:2] == b"PK"
            rows = 0
            if ok:
                rows = load_workbook(_io.BytesIO(r.content)).active.max_row - 1
            check(ok, f"21 Admin downloads {kind}.xlsx", f"{r.status_code}, {rows} rows, {r.headers.get('content-disposition')}")
        r = await get("/exports/bookings", h=A, params={**rng, "format": "csv"})
        text_csv = r.content.decode("utf-8-sig")
        check(r.status_code == 200 and r.content[:3] == b"\xef\xbb\xbf" and "Booking code" in text_csv, "21 Booking log as CSV (opens in Excel)", f"{r.status_code}")
        wb = load_workbook(_io.BytesIO((await get("/exports/bookings", h=A, params=rng)).content)).active
        header = [c.value for c in wb[1]]
        line = next(([c.value for c in row] for row in wb.iter_rows(min_row=2) if row[1].value == "Reschedule Test"), None)
        got = dict(zip(header, line)) if line else {}
        check(got.get("Status") == "CHECKED_OUT" and got.get("Balance") == 0 and got.get("Days") == 1,
              "21 Booking log row for the rescheduled guest is correct", json.dumps({k: got.get(k) for k in ("Booking code", "Check-in", "Days", "Status", "Charges", "Paid", "Balance")}, default=str))
        log = load_workbook(_io.BytesIO((await get("/exports/activity-log", h=A, params=rng)).content)).active
        acts = [[c.value for c in row] for row in log.iter_rows(min_row=2)]
        code = rb["bookingCode"]
        mine = [a[2] for a in acts if a[4] == code]
        check(mine[:1] == ["CREATE"] and "EDIT" in mine and "CHECKED_IN" in str(acts) and any(a[1] == "Receptionist" for a in acts if a[4] == code),
              "21 Activity log shows who created, rescheduled, checked in/out that booking", f"{code}: {mine}")
        check(any(a[2] == "PASSWORD" for a in acts), "21 Password changes appear in the activity log")
        r = await get("/exports/bookings", h=A, params={"from": "2026-13-01", "to": d(1)})
        check(r.status_code == 400, "21 Bad export date gives a clear error", f"{r.status_code}")
        r = await get("/exports/nonsense", h=A, params=rng)
        check(r.status_code == 404, "21 Unknown export name refused", f"{r.status_code}")

    print("\n==== SUMMARY ====")
    for k in ("PASS", "FAIL", "NOTE"):
        print(k, sum(1 for x in results if x[0] == k))
    for x in results:
        if x[0] in ("FAIL", "NOTE"):
            print(f"{x[0]}: {x[1]} -- {x[2]}")


asyncio.run(main())
