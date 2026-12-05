"""Excel / CSV downloads for the admin: booking log, payments, activity log and reports.

GET /api/exports/{kind}?from=YYYY-MM-DD&to=YYYY-MM-DD&format=xlsx|csv

Times are shown in IST. Money is a plain number so Excel can sum it. CSV is
UTF-8 with a BOM so Excel opens names and the rupee sign correctly.
"""

import csv
import io
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import require_admin
from app.models import (
    AuditEvent, Booking, BookingRoom, DayPackage, Guest, Payment, Room, User,
)
from app.services.folio import folio_total, net_paid
from app.services.pricing import stay_days
from app.validation import IST

router = APIRouter(prefix="/api/exports", tags=["Exports"])

KINDS = ("bookings", "payments", "activity-log", "revenue", "occupancy", "food-sales", "guests")


def _range(from_date: str, to_date: str) -> tuple[datetime, datetime]:
    try:
        f = datetime.fromisoformat(from_date)
        t = datetime.fromisoformat(to_date)
    except ValueError:
        raise HTTPException(400, "Dates must look like 2026-12-31")
    if len(to_date) <= 10:
        t = t.replace(hour=23, minute=59, second=59)
    if f > t:
        raise HTTPException(400, "'From' must be on or before 'To'")
    return f, t


def _ist(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(IST).strftime("%Y-%m-%d %H:%M")


def _day(value: datetime | None) -> str:
    # Stay dates are stored as midnight UTC of the resort's calendar day.
    return value.strftime("%Y-%m-%d") if value else ""


def _text(value) -> str:
    if value is None:
        return ""
    return value.value if hasattr(value, "value") else str(value)


def _num(value) -> float:
    return float(Decimal(str(value or 0)))


def _file(kind: str, fmt: str, f: datetime, t: datetime, headers: list[str], rows: list[list]) -> StreamingResponse:
    name = f"srinamo-{kind}-{f:%Y%m%d}-{t:%Y%m%d}"
    if fmt == "csv":
        buf = io.StringIO()
        buf.write("﻿")
        writer = csv.writer(buf)
        writer.writerow(headers)
        writer.writerows(rows)
        data = buf.getvalue().encode("utf-8")
        media, ext = "text/csv; charset=utf-8", "csv"
    else:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter

        wb = Workbook()
        ws = wb.active
        ws.title = kind[:31]
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append(row)
        ws.freeze_panes = "A2"
        for i, header in enumerate(headers, start=1):
            width = max([len(str(header))] + [len(str(r[i - 1])) for r in rows[:500] if i - 1 < len(r)])
            ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 8), 50)
        out = io.BytesIO()
        wb.save(out)
        data = out.getvalue()
        media, ext = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
    return StreamingResponse(
        iter([data]),
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{name}.{ext}"'},
    )


async def _bookings(db: AsyncSession, f: datetime, t: datetime):
    """Every booking whose stay overlaps the range, with what was charged, paid and still due."""
    result = await db.execute(
        select(Booking)
        .options(
            selectinload(Booking.guest),
            selectinload(Booking.folioItems),
            selectinload(Booking.payments),
        )
        .where(Booking.deletedAt.is_(None), Booking.checkIn <= t, Booking.checkOut >= f)
        .order_by(Booking.checkIn.asc(), Booking.bookingCode.asc())
    )
    bookings = result.scalars().all()
    ids = [b.id for b in bookings]
    rooms: dict[str, list[str]] = {}
    if ids:
        rows = await db.execute(
            select(BookingRoom.bookingId, Room.roomNumber).join(Room, Room.id == BookingRoom.roomId).where(BookingRoom.bookingId.in_(ids))
        )
        for booking_id, number in rows.all():
            rooms.setdefault(booking_id, []).append(number)
    packages = {p.id: p.name for p in (await db.execute(select(DayPackage))).scalars().all()}
    headers = [
        "Booking code", "Guest", "Phone", "Rooms", "Check-in", "Check-out", "Days",
        "Adults (paying)", "Children (free)", "Package", "Source", "Status",
        "Charges", "Paid", "Balance", "Booked at",
    ]
    out = []
    for b in bookings:
        charges = folio_total(b.folioItems or [], b.status)
        paid = net_paid(b.payments or [])
        adults = b.actualAdults if b.actualAdults is not None else b.adults
        children = b.actualChildren if b.actualChildren is not None else b.children
        guest = b.guest
        out.append([
            b.bookingCode,
            f"{guest.firstName} {guest.lastName}".strip() if guest else "",
            guest.phone if guest else "",
            ", ".join(sorted(rooms.get(b.id, []))),
            _day(b.checkIn), _day(b.checkOut), stay_days(b.checkIn, b.checkOut),
            adults, children, packages.get(b.packageId, ""), _text(b.source), _text(b.status),
            _num(charges), _num(paid), _num(charges - paid), _ist(b.createdAt),
        ])
    return headers, out


async def _payments(db: AsyncSession, f: datetime, t: datetime):
    f_utc, t_utc = f.replace(tzinfo=IST), t.replace(tzinfo=IST)
    result = await db.execute(
        select(Payment, Booking.bookingCode, Guest.firstName, Guest.lastName)
        .join(Booking, Booking.id == Payment.bookingId)
        .join(Guest, Guest.id == Booking.guestId)
        .where(Payment.createdAt >= f_utc, Payment.createdAt <= t_utc)
        .order_by(Payment.createdAt.asc())
    )
    headers = ["Date (IST)", "Booking code", "Guest", "Method", "Type", "Status", "Amount", "Signed amount", "Reference", "Notes"]
    out = []
    for p, code, first, last in result.all():
        status = _text(p.status)
        amount = _num(p.amount)
        out.append([
            _ist(p.paidAt or p.createdAt), code, f"{first} {last}".strip(), _text(p.method),
            p.paymentType or "", status, amount, -amount if status == "REFUNDED" else amount,
            p.transactionId or "", p.notes or "",
        ])
    return headers, out


async def _activity_log(db: AsyncSession, f: datetime, t: datetime):
    """Who did what: status changes, payments, refunds, invoices, ID views, staff changes."""
    f_utc, t_utc = f.replace(tzinfo=IST), t.replace(tzinfo=IST)
    result = await db.execute(
        select(AuditEvent, User.name)
        .outerjoin(User, User.id == AuditEvent.userId)
        .where(AuditEvent.createdAt >= f_utc, AuditEvent.createdAt <= t_utc)
        .order_by(AuditEvent.createdAt.asc())
    )
    rows = result.all()
    booking_ids = {e.entityId for e, _ in rows if e.entity in ("Booking", "Payment") and e.entityId}
    codes = {}
    if booking_ids:
        codes = dict((await db.execute(select(Booking.id, Booking.bookingCode).where(Booking.id.in_(booking_ids)))).all())
    headers = ["Time (IST)", "Staff", "Action", "Record", "Booking code", "Detail"]
    out = [
        [_ist(e.createdAt), name or "", e.action, e.entity, codes.get(e.entityId, ""), e.detail or ""]
        for e, name in rows
    ]
    return headers, out


async def _guests(db: AsyncSession, f: datetime, t: datetime):
    result = await db.execute(
        select(Guest).where(Guest.deletedAt.is_(None), Guest.createdAt >= f.replace(tzinfo=IST), Guest.createdAt <= t.replace(tzinfo=IST))
        .order_by(Guest.createdAt.asc())
    )
    headers = ["Name", "Phone", "Email", "City", "Source", "Stays", "Total paid", "WhatsApp consent", "Added at"]
    out = [
        [f"{g.firstName} {g.lastName}".strip(), g.phone, g.email or "", g.city or "", _text(g.source),
         g.totalStays or 0, _num(g.totalSpent), "Yes" if g.whatsappConsent else "No", _ist(g.createdAt)]
        for g in result.scalars().all()
    ]
    return headers, out


async def _revenue(db: AsyncSession, from_date: str, to_date: str):
    from app.routers.reports import get_revenue
    report = await get_revenue(from_date=from_date, to_date=to_date, db=db)
    categories = sorted(report["categoryTotals"])
    headers = ["Date"] + [c.replace("_", " ").title() for c in categories] + ["Total"]
    out = []
    for day in report["data"]:
        values = [round(float(day.get(c, 0)), 2) for c in categories]
        out.append([day["date"], *values, round(sum(values), 2)])
    out.append(["TOTAL", *[round(float(report["categoryTotals"][c]), 2) for c in categories], round(float(report["grandTotal"]), 2)])
    return headers, out


async def _occupancy(db: AsyncSession, from_date: str, to_date: str):
    from app.routers.reports import get_occupancy
    report = await get_occupancy(from_date=from_date, to_date=to_date, db=db)
    headers = ["Date", "Rooms occupied", "Total rooms", "Occupancy %"]
    out = [[d["date"], d.get("occupiedRooms", 0), report.get("totalRooms", 0), d.get("occupancy", 0)] for d in report["data"]]
    return headers, out


async def _food_sales(db: AsyncSession, from_date: str, to_date: str):
    from app.routers.reports import get_food_sales
    report = await get_food_sales(from_date=from_date, to_date=to_date, db=db)
    headers = ["Item", "Category", "Quantity", "Revenue"]
    out = [[i["name"], i["category"], i["quantity"], round(float(i["revenue"]), 2)] for i in report["topItems"]]
    return headers, out


@router.get("/{kind}", dependencies=[Depends(require_admin)])
async def export(
    kind: str,
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    format: Literal["xlsx", "csv"] = "xlsx",
    db: AsyncSession = Depends(get_db),
):
    if kind not in KINDS:
        raise HTTPException(404, f"Unknown export. Use one of: {', '.join(KINDS)}")
    f, t = _range(from_date, to_date)
    if kind == "bookings":
        headers, rows = await _bookings(db, f, t)
    elif kind == "payments":
        headers, rows = await _payments(db, f, t)
    elif kind == "activity-log":
        headers, rows = await _activity_log(db, f, t)
    elif kind == "guests":
        headers, rows = await _guests(db, f, t)
    elif kind == "revenue":
        headers, rows = await _revenue(db, from_date, to_date)
    elif kind == "occupancy":
        headers, rows = await _occupancy(db, from_date, to_date)
    else:
        headers, rows = await _food_sales(db, from_date, to_date)
    return _file(kind, format, f, t, headers, rows)
