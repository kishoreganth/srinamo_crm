"""The CRM's emails: booking confirmation and day-before reminder (to the guest), new-call alert
(to the resort). A minimal warm-beige design in table-based HTML with inline styles, so it reads
the same in Gmail, Outlook and phone mail apps. Every value from the database is HTML-escaped."""
from __future__ import annotations

import re

from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings

# Minimal warm beige palette (text colours pass WCAG AA on the cream card).
C = {
    "page": "#F3EAD3",      # warm beige behind the card
    "card": "#FFFBF2",      # cream card
    "panel": "#F8F0DC",     # highlighted facts
    "line": "#EADFC4",      # hairlines
    "accent": "#C9A227",    # ochre rule and panel edge
    "ink": "#3A2F1F",       # deep brown text
    "muted": "#75613F",     # labels and footer
    "link": "#8A5A0B",      # dark ochre links
}
SERIF = "Georgia,'Times New Roman',serif"
SANS = "-apple-system,'Segoe UI',Helvetica,Arial,sans-serif"


def _e(value: Any) -> str:
    return escape("" if value is None else str(value))


def day_text(value: datetime | None) -> str:
    """A stay date as the resort's calendar day. Stay dates are midnight of that day (UTC on the
    server's database); read in IST they land on the same day whatever the database time zone is."""
    if not value:
        return ""
    from app.services.templates import IST
    return value.astimezone(IST).strftime("%a, %d %b %Y")


def money_text(value: Decimal | float | int | None) -> str:
    from app.services.templates import money_text as _money
    return _money(value)


async def resort_info(db: AsyncSession) -> dict:
    from app.models import ResortProfile
    settings = get_settings()
    row = await db.get(ResortProfile, "default")
    return {
        "name": (row.name if row and row.name else settings.RESORT_NAME),
        "address": row.address if row else None,
        "phone": row.phone if row else None,
        "email": row.email if row else None,
        "map": settings.RESORT_MAP_URL,
    }


def _layout(resort: dict, title: str, body_html: str, preheader: str = "", footer_note: str = "") -> str:
    contact = " &nbsp;·&nbsp; ".join(_e(x) for x in (resort.get("phone"), resort.get("email")) if x)
    address = _e(resort.get("address") or "")
    map_link = f'<a href="{_e(resort["map"])}" style="color:{C["link"]};text-decoration:underline">Directions</a>' if resort.get("map") else ""
    footer = "<br>".join(x for x in (footer_note, address, contact, map_link) if x)
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light only"><title>{_e(title)}</title></head>
<body style="margin:0;padding:0;background:{C["page"]}">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{C["page"]}">{_e(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{C["page"]};padding:32px 12px">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:{C["card"]};border:1px solid {C["line"]};border-radius:14px;font-family:{SANS};color:{C["ink"]}">
<tr><td align="center" style="padding:30px 32px 0">
<div style="font-size:12px;letter-spacing:2.5px;text-transform:uppercase;color:{C["muted"]}">{_e(resort.get("name"))}</div>
<div style="width:40px;height:2px;background:{C["accent"]};margin:14px auto 18px;line-height:2px;font-size:0">&nbsp;</div>
<h1 style="margin:0;font-family:{SERIF};font-weight:normal;font-size:26px;line-height:1.25;color:{C["ink"]}">{_e(title)}</h1>
</td></tr>
<tr><td style="padding:22px 32px 30px">
{body_html}
</td></tr>
<tr><td align="center" style="padding:18px 32px 26px;border-top:1px solid {C["line"]};font-size:12px;line-height:1.7;color:{C["muted"]}">
{footer}
</td></tr>
</table></td></tr></table></body></html>"""


def _p(html: str, size: int = 15, gap: int = 18) -> str:
    return f'<p style="margin:0 0 {gap}px;font-size:{size}px;line-height:1.65;color:{C["ink"]}">{html}</p>'


def _panel(big: str, small: str = "") -> str:
    """The key facts in one quiet highlighted block."""
    sub = f'<div style="margin-top:6px;font-size:13px;line-height:1.6;color:{C["muted"]}">{small}</div>' if small else ""
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 22px">'
        f'<tr><td style="background:{C["panel"]};border-left:3px solid {C["accent"]};border-radius:8px;padding:16px 18px">'
        f'<div style="font-family:{SERIF};font-size:20px;line-height:1.35;color:{C["ink"]}">{big}</div>{sub}</td></tr></table>'
    )


def _rows(pairs: list[tuple[str, str]], emphasis_last: bool = False) -> str:
    shown = [(k, v) for k, v in pairs if v]
    cells = []
    for i, (k, v) in enumerate(shown):
        last = i == len(shown) - 1
        border = "" if last else f"border-bottom:1px solid {C['line']};"
        weight = "font-weight:bold;" if (emphasis_last and last) else ""
        cells.append(
            f'<tr><td style="padding:11px 12px 11px 0;{border}width:36%;vertical-align:top;font-size:11px;letter-spacing:1.2px;'
            f'text-transform:uppercase;color:{C["muted"]}">{_e(k)}</td>'
            f'<td style="padding:10px 0;{border}vertical-align:top;font-size:15px;line-height:1.5;color:{C["ink"]};{weight}">{v}</td></tr>'
        )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 22px">{"".join(cells)}</table>'


def _button(href: str, label: str) -> str:
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:4px 0 14px"><tr>'
        f'<td style="background:{C["ink"]};border-radius:8px">'
        f'<a href="{_e(href)}" style="display:inline-block;padding:12px 20px;font-size:14px;color:{C["card"]};text-decoration:none">{_e(label)}</a>'
        f'</td></tr></table>'
    )


def _link(href: str, label: str) -> str:
    return f'<a href="{_e(href)}" style="color:{C["link"]};text-decoration:underline">{_e(label)}</a>'


async def booking_context(db: AsyncSession, booking_id: str) -> dict | None:
    """Everything the guest emails show about one booking."""
    from app.models import Booking, BookingAmenity, BookingRoom, DayPackage, Room
    from app.services.folio import balance_due

    booking = (await db.execute(
        select(Booking).options(selectinload(Booking.guest), selectinload(Booking.room).selectinload(Room.roomType))
        .where(Booking.id == booking_id)
    )).scalar_one_or_none()
    if not booking:
        return None
    rooms = [booking.room] if booking.room else []
    extra = (await db.execute(
        select(BookingRoom).options(selectinload(BookingRoom.room).selectinload(Room.roomType)).where(BookingRoom.bookingId == booking.id)
    )).scalars().all()
    for row in extra:
        if row.room and all(r.id != row.room.id for r in rooms):
            rooms.append(row.room)
    package = await db.get(DayPackage, booking.packageId) if booking.packageId else None
    addons = (await db.execute(
        select(BookingAmenity).options(selectinload(BookingAmenity.amenity)).where(BookingAmenity.bookingId == booking.id)
    )).scalars().all()
    total = Decimal(str(booking.totalAmount or 0))
    balance = await balance_due(db, booking.id)
    guest = booking.guest
    nights = (booking.checkOut.date() - booking.checkIn.date()).days if booking.checkIn and booking.checkOut else 0
    return {
        "booking": booking,
        "guest": guest,
        "guestName": (guest.firstName if guest else "") or "Guest",
        "email": guest.email if guest else None,
        "code": booking.bookingCode,
        "checkIn": day_text(booking.checkIn),
        "checkOut": day_text(booking.checkOut),
        "days": max(1, nights),
        "adults": booking.adults,
        "children": booking.children,
        "rooms": [f"{(r.roomType.name if getattr(r, 'roomType', None) else 'Room')} · {r.roomNumber}" for r in rooms],
        "package": package,
        "addons": [f"{a.amenity.name} × {a.quantity}" for a in addons if a.amenity],
        "total": total,
        "paid": max(Decimal("0"), total - balance) if total else Decimal("0"),
        "balance": balance,
        "requests": booking.specialRequests,
    }


def _people(adults: int, children: int) -> str:
    text = f"{adults} adult{'s' if adults != 1 else ''}"
    if children:
        text += f", {children} child{'ren' if children != 1 else ''}"
    return text


def _guests(adults: int | None, children: int | None) -> str:
    n = int(adults or 0) + int(children or 0)
    return f"{n} guest{'s' if n != 1 else ''}" if n else ""


def phone_text(number: str | None) -> str:
    """'919876543210' → '+91 98765 43210'; '12513062944' → '+1 251 306 2944'; others as +digits."""
    digits = "".join(ch for ch in str(number or "") if ch.isdigit())
    if not digits:
        return ""
    if digits.startswith("91") and len(digits) == 12:
        return f"+91 {digits[2:7]} {digits[7:]}"
    if digits.startswith("1") and len(digits) == 11:
        return f"+1 {digits[1:4]} {digits[4:7]} {digits[7:]}"
    return f"+{digits}"


def date_range(start: datetime | None, end: datetime | None) -> str:
    """Stay dates for a subject line: '11–16 Dec', '28 Dec – 2 Jan', or 'Sat 12 Dec' for one day."""
    if not start:
        return ""
    from app.services.templates import IST
    a = start.astimezone(IST).date()
    b = end.astimezone(IST).date() if end else a
    if b <= a:
        return a.strftime("%a %d %b").replace(" 0", " ")
    if (a.year, a.month) == (b.year, b.month):
        return f"{a.day}–{b.day} {b.strftime('%b')}"
    return f"{a.day} {a.strftime('%b')} – {b.day} {b.strftime('%b')}"


_KIND_WORDS = {"ROOM_STAY": "farm stay", "DAY_OUTING": "day outing", "EVENT": "event", "RESTAURANT": "restaurant",
               "ACTIVITY": "activity"}


def _join(*parts: str) -> str:
    return ", ".join(p for p in parts if p)


def _dates_big(ctx: dict) -> str:
    if ctx["checkIn"] == ctx["checkOut"]:
        return _e(ctx["checkIn"])
    return f'{_e(ctx["checkIn"])} <span style="color:{C["accent"]}">&rarr;</span> {_e(ctx["checkOut"])}'


def _stay_rows(ctx: dict) -> list[tuple[str, str]]:
    pkg = ctx.get("package")
    timing = f"{_e(pkg.startsAt)} to {_e(pkg.endsAt)}" if pkg and pkg.startsAt and pkg.endsAt else ""
    return [
        ("Booking", _e(ctx["code"])),
        ("Timings", timing),
        ("Guests", _e(_people(ctx["adults"], ctx["children"]))),
        ("Rooms", "<br>".join(_e(r) for r in ctx["rooms"])),
        ("Package", (f'{_e(pkg.name)}<br><span style="font-size:13px;color:{C["muted"]}">{_e(pkg.includes)}</span>' if pkg else "")),
        ("Add-ons", "<br>".join(_e(a) for a in ctx["addons"])),
        ("Requests", _e(ctx.get("requests") or "")),
    ]


def _money_rows(ctx: dict) -> list[tuple[str, str]]:
    rows = []
    if ctx["paid"] > 0:
        rows.append(("Paid", _e(money_text(ctx["paid"]))))
    if ctx["balance"] > 0:
        rows.append(("Balance due", _e(money_text(ctx["balance"]))))
    rows.append(("Total", _e(money_text(ctx["total"]))))
    return rows


def booking_confirmation(ctx: dict, resort: dict) -> tuple[str, str]:
    b = ctx.get("booking")
    when = date_range(b.checkIn, b.checkOut) if b is not None else ""
    visit = "day visit to" if when and "–" not in when else "stay at"
    subject = f"Your {visit} {resort['name']} is confirmed" + (f": {when}" if when else "")
    body = (
        _p(f"Dear {_e(ctx['guestName'])}, thank you for choosing us. Your booking is confirmed and we look forward to hosting you.")
        + _panel(_dates_big(ctx), f"Booking {_e(ctx['code'])} &nbsp;·&nbsp; {_e(_people(ctx['adults'], ctx['children']))}")
        + _rows(_stay_rows(ctx))
        + _rows(_money_rows(ctx), emphasis_last=True)
        + _p("Need to change something? Simply reply to this email or give us a call.", size=14, gap=0)
    )
    return subject, _layout(resort, "Your stay is confirmed", body,
                            preheader=f"Booking {ctx['code']}: {ctx['checkIn']}. Details inside.")


def checkin_reminder(ctx: dict, resort: dict) -> tuple[str, str]:
    subject = f"See you tomorrow at {resort['name']}"
    pkg = ctx.get("package")
    starts = f"Check-in from {_e(pkg.startsAt)}" if pkg and pkg.startsAt else f"Booking {_e(ctx['code'])}"
    balance = _p(f"A balance of <strong>{_e(money_text(ctx['balance']))}</strong> is due at the front desk.", size=14) if ctx["balance"] > 0 else ""
    body = (
        _p(f"Dear {_e(ctx['guestName'])}, we are getting everything ready for your visit tomorrow.")
        + _panel(_dates_big(ctx), f"{starts} &nbsp;·&nbsp; {_e(_people(ctx['adults'], ctx['children']))}")
        + _rows(_stay_rows(ctx))
        + balance
        + _p("Please carry a photo ID (Aadhaar, passport, driving licence or voter ID) for check-in.", size=14, gap=10)
        + _p("Need directions or running late? Reply to this email or give us a call.", size=14, gap=0)
    )
    return subject, _layout(resort, "See you tomorrow", body, preheader=f"Your stay begins {ctx['checkIn']}. A quick reminder.")


def call_alert(call: Any, enquiry: Any, resort: dict, links: dict, hold: dict | None = None) -> tuple[str, str]:
    """To the resort: a guest just spoke to the AI assistant; call them back. With a hold, the caller
    asked to book and rooms are held unpaid: the call back is to take payment."""
    from app.routers.calls import _numbers  # one rule for which number is the customer's

    customer, _business = _numbers(call)
    name = (enquiry.callerName if enquiry else None) or call.customerName or "A caller"
    number = (enquiry.phone if enquiry and enquiry.phone else None) or customer
    when = ""
    if call.startedAt:
        from app.services.templates import IST
        when = call.startedAt.astimezone(IST).strftime("%a %d %b, %I:%M %p IST")
    minutes = f"{call.durationSec // 60} min {call.durationSec % 60:02d} s" if call.durationSec else ""
    phone = (f'<a href="tel:+{_e(number)}" style="color:{C["ink"]};text-decoration:none">+{_e(number)}</a>' if number
             else f'<span style="font-size:15px;color:{C["muted"]}">Not shared yet: open the call in the CRM</span>')
    pairs = [("When", _e(when)), ("Length", _e(minutes))]
    if enquiry:
        kind = enquiry.enquiryType.value if hasattr(enquiry.enquiryType, "value") else str(enquiry.enquiryType)
        dates = day_text(enquiry.preferredCheckIn)
        if enquiry.preferredCheckOut and enquiry.preferredCheckOut != enquiry.preferredCheckIn:
            dates += f" to {day_text(enquiry.preferredCheckOut)}"
        pairs = [
            ("Wants", _e(kind.replace("_", " ").title())),
            ("Dates", _e(dates)),
            ("People", _e(_people(enquiry.adults, enquiry.children))),
            ("Food", _e(enquiry.foodPreference or "")),
            ("Notes", _e(enquiry.notes or "").replace("\n", "<br>")),
        ] + pairs
    summary = call.summary or call.shortSummary
    quote = (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 22px"><tr>'
        f'<td style="border-left:2px solid {C["line"]};padding:2px 0 2px 14px;font-family:{SERIF};font-style:italic;font-size:15px;'
        f'line-height:1.6;color:{C["ink"]}">{_e(summary)}</td></tr></table>' if summary else ""
    )
    from app.services.zoft_sync import transcript_turns
    spoke = any(t.get("who") == "guest" for t in (transcript_turns(call.transcript) if call.transcript else []))
    if hold:
        pairs.insert(3, ("Rooms held", _e(", ".join(f"{r['roomNumber']} ({r['roomType']})" for r in hold["rooms"]))))
    lead = (f"{_e(name)} asked the AI assistant to book. Rooms are held for them, unpaid: call to confirm the price "
            "and take payment, then convert the enquiry to a booking." if hold
            else f"{_e(name)} just spoke to the AI assistant. Please call them back." if spoke
            else "Someone called the AI assistant but hung up without saying anything. If the number looks like "
                 "a guest's, you may want to call back.")
    body = (
        _p(lead)
        + _panel(phone, _e(name))
        + _rows(pairs)
        + quote
        + _button(links["call"], "Open the call: recording and transcript")
        + (_p(_link(links["enquiry"], "Open the enquiry"), size=13, gap=0) if links.get("enquiry") else "")
    )
    who_phone = phone_text(number)
    if not spoke and not hold and not enquiry:
        subject = f"Missed call from {who_phone}" if who_phone else "Missed call (number not shared)"
        title = "Missed call"
    elif hold:
        subject = f"Call summary: {name}'s reservation" + (f", {date_range(enquiry.preferredCheckIn, enquiry.preferredCheckOut)}" if enquiry.preferredCheckIn else "") + " (payment pending)"
        title = "Reservation: call to take payment"
    elif enquiry:
        kind = enquiry.enquiryType.value if hasattr(enquiry.enquiryType, "value") else str(enquiry.enquiryType)
        said = re.search(r"What for: ([^\n]+)", enquiry.notes or "")  # the caller's own words, e.g. "Corporate retreat"
        kind_words = said.group(1).strip().lower() if said else _KIND_WORDS.get(kind, "")
        what = " ".join(x for x in (kind_words, date_range(enquiry.preferredCheckIn, enquiry.preferredCheckOut)) if x)
        subject = f"New enquiry: {_join(name, what, _guests(enquiry.adults, enquiry.children))}"
        title = "Please call back"
    else:
        subject = f"Call back {name}" + (f" ({who_phone})" if who_phone and name != who_phone else "")
        title = "Please call back"
    return subject, _layout(resort, title, body,
                            preheader=f"{name}" + (f" (+{number})" if number else "") + " spoke to the AI assistant.",
                            footer_note="Sent by the SriNamo CRM when the AI assistant finishes a call.")


def reservation_alert(enquiry: Any, hold: dict, resort: dict, links: dict) -> tuple[str, str]:
    """To the resort, as soon as the AI assistant holds rooms for a caller (unpaid, not confirmed)."""
    name = enquiry.callerName or "A caller"
    number = enquiry.phone or ""
    dates = day_text(enquiry.preferredCheckIn)
    if enquiry.preferredCheckOut and enquiry.preferredCheckOut != enquiry.preferredCheckIn:
        dates += f" to {day_text(enquiry.preferredCheckOut)}"
    phone = f'<a href="tel:+{_e(number)}" style="color:{C["ink"]};text-decoration:none">+{_e(number)}</a>'
    rooms = ", ".join(f"{r['roomNumber']} ({r['roomType']})" for r in hold.get("rooms", []))
    pairs = [
        ("Dates", _e(dates)),
        ("People", _e(_people(enquiry.adults, enquiry.children))),
        ("Rooms held", _e(rooms)),
        ("Food", _e(enquiry.foodPreference or "")),
        ("Notes", _e(enquiry.notes or "").replace("\n", "<br>")),
    ]
    body = (
        _p(f"{_e(name)} asked the AI assistant to book. The rooms below are held on the calendar for them, "
           "<b>unpaid and not confirmed</b>. Please call to confirm the price and take payment, then convert the "
           "enquiry to a booking.")
        + _panel(phone, _e(name))
        + _rows(pairs)
        + _button(links["enquiry"], "Open the enquiry")
        + _p("The hold stays until you convert the enquiry to a booking or release it. "
             "A summary of the call follows when it ends.", size=13, gap=0)
    )
    subject = f"New reservation: {_join(name, date_range(enquiry.preferredCheckIn, enquiry.preferredCheckOut), _guests(enquiry.adults, enquiry.children))} (payment pending)"
    return subject, _layout(resort, "New reservation: call to take payment", body,
                            preheader=f"Rooms held for {name}, {dates}. Unpaid: call to take payment.",
                            footer_note="Sent by the SriNamo CRM when the AI assistant holds rooms for a caller.")


def booking_change_alert(kind: str, item: Any, before: str, after: str, what: str, resort: dict, links: dict) -> tuple[str, str]:
    """To the resort, when a guest changes or cancels a booking on a call with the AI assistant.
    kind: hold-changed, hold-cancelled, change-request, cancel-request or booking-note."""
    name = item.name or "A guest"
    number = item.phone or ""
    dates = date_range(item.stay.enquiry_check_in, item.stay.enquiry_check_out)
    phone = f'<a href="tel:+{_e(number)}" style="color:{C["ink"]};text-decoration:none">+{_e(number)}</a>'
    ref = item.ref if item.kind == "booking" else ""
    titles = {
        "hold-changed": ("Reservation changed by the guest", f"Reservation changed: {_join(name, dates, _guests(item.adults, item.children))} (payment pending)",
                         "The guest changed their unpaid reservation on a call with the AI assistant. The rooms below are held now; the old ones are released. Please call to confirm the price and take payment."),
        "hold-cancelled": ("Reservation cancelled by the guest", f"Reservation cancelled by the guest: {_join(name, dates)}",
                           "The guest cancelled their unpaid reservation on a call with the AI assistant. The rooms are released; nothing was paid."),
        "change-request": ("Change request: please call the guest", f"Change request: {_join(name, ('booking ' + ref) if ref else '', what)}",
                           "The guest asked the AI assistant to change their confirmed booking. Nothing is changed yet: please call them, agree the change and any price difference, and update the booking."),
        "cancel-request": ("Cancellation request: please call the guest", f"Cancellation request: {_join(name, ('booking ' + ref) if ref else '', dates)}",
                           "The guest asked the AI assistant to cancel their confirmed booking. Nothing is cancelled yet: please call them about the cancellation and any refund."),
        "booking-note": ("A note from the guest", f"Guest note for {('booking ' + ref) if ref else 'a reservation'}: {name}",
                         "The guest added the note below on a call with the AI assistant. It is saved on the booking's special requests."),
    }
    heading, subject, intro = titles[kind]
    pairs = [("Booking", _e(ref or "Unpaid reservation")), ("Was", _e(before))]
    if after:
        pairs.append(("Now" if kind == "hold-changed" else "Asked", _e(after)))
    if what and kind not in ("hold-changed",):
        pairs.append(("Details", _e(what)))
    body = (
        _p(intro)
        + _panel(phone, _e(name))
        + _rows(pairs)
        + (_button(links["open"], "Open in the CRM") if links.get("open") else "")
    )
    return subject, _layout(resort, heading, body, preheader=subject,
                            footer_note="Sent by the SriNamo CRM when a guest changes a booking on a call with the AI assistant.")

