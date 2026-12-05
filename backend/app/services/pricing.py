"""Stay pricing: day package x paying guests x days, plus add-ons.

A stay from 10 Dec to 12 Dec is 2 days. A same-day visit is 1 day. Children
below the resort's free age are not paying guests; everyone else pays the
package rate. Add-ons charge price x quantity, and PER_DAY add-ons (extra
bedding) charge price x quantity x days.

Every place that creates or changes a booking calls reprice_booking, so the
package and per-day lines always match the booking's dates and head count.
"""

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.folio import sync_booking_total

ACTIVE_BOOKING = ("CONFIRMED", "CHECKED_IN")


def stay_days(check_in: datetime, check_out: datetime) -> int:
    return max(1, (check_out.date() - check_in.date()).days)


def charge_type(amenity) -> str:
    return (getattr(amenity, "chargeType", None) or "FLAT").upper()


def amenity_units(amenity, quantity: int, days: int) -> int:
    return quantity * days if charge_type(amenity) == "PER_DAY" else quantity


def package_description(name: str, paying: int, days: int) -> str:
    text = f"{name} · {paying} paying guest{'s' if paying != 1 else ''}"
    if days > 1:
        text += f" × {days} days"
    return text


def amenity_description(amenity, quantity: int, days: int) -> str:
    if charge_type(amenity) == "PER_DAY" and days > 1:
        return f"{amenity.name} · {quantity} × {days} days"
    if quantity > 1:
        return f"{amenity.name} · {quantity}"
    return amenity.name


def paying_guests(booking) -> int:
    adults = booking.actualAdults if booking.actualAdults is not None else booking.adults
    return max(int(adults or 0), 0)


async def reprice_booking(db: AsyncSession, booking) -> None:
    """Make the package and per-day add-on lines match the booking, then resync the total."""
    from app.models import Amenity, BookingAmenity, DayPackage, FolioItem

    days = stay_days(booking.checkIn, booking.checkOut)
    paying = paying_guests(booking)

    package_line = (
        await db.execute(select(FolioItem).where(FolioItem.bookingId == booking.id, FolioItem.category == "PACKAGE"))
    ).scalars().first()
    if package_line is not None:
        package = await db.get(DayPackage, booking.packageId) if booking.packageId else None
        package_line.quantity = paying * days
        package_line.description = package_description(package.name if package else "Day package", paying, days)
        package_line.refType = package_line.refType or "PACKAGE"
        package_line.refId = package_line.refId or booking.packageId

    picks = (
        await db.execute(
            select(BookingAmenity, Amenity)
            .join(Amenity, Amenity.id == BookingAmenity.amenityId)
            .where(BookingAmenity.bookingId == booking.id)
        )
    ).all()
    for pick, amenity in picks:
        if charge_type(amenity) != "PER_DAY":
            continue
        line = (
            await db.execute(
                select(FolioItem).where(
                    FolioItem.bookingId == booking.id,
                    FolioItem.category == "AMENITY",
                    or_(
                        FolioItem.refId == amenity.id,
                        and_(FolioItem.refId.is_(None), FolioItem.description.startswith(amenity.name)),
                    ),
                )
            )
        ).scalars().first()
        if line is not None:
            qty = int(pick.quantity or 1)
            line.quantity = amenity_units(amenity, qty, days)
            line.description = amenity_description(amenity, qty, days)
            line.refType, line.refId = "AMENITY", amenity.id
    await sync_booking_total(db, booking.id)


async def check_amenity_stock(
    db: AsyncSession,
    amenity,
    quantity: int,
    check_in: datetime,
    check_out: datetime,
    *,
    exclude_booking_id: str | None = None,
) -> None:
    """Refuse when an add-on with a daily stock (extra beds) is already given out on any day of the stay."""
    stock = getattr(amenity, "stockPerDay", None)
    if stock is None or quantity <= 0:
        return
    from app.models import Booking, BookingAmenity

    stmt = (
        select(Booking.checkIn, Booking.checkOut, BookingAmenity.quantity)
        .join(BookingAmenity, BookingAmenity.bookingId == Booking.id)
        .where(
            BookingAmenity.amenityId == amenity.id,
            Booking.status.in_(list(ACTIVE_BOOKING)),
            Booking.deletedAt.is_(None),
            Booking.checkIn < check_out,
            Booking.checkOut > check_in,
        )
    )
    if exclude_booking_id:
        stmt = stmt.where(Booking.id != exclude_booking_id)
    taken = (await db.execute(stmt)).all()

    day = check_in.date()
    last = max(check_out.date() - timedelta(days=1), day)
    while day <= last:
        used = sum(
            int(q or 0) for ci, co, q in taken
            if ci.date() <= day and (co.date() > day or (co.date() == day == ci.date()))
        )
        if used + quantity > stock:
            left = max(stock - used, 0)
            raise HTTPException(
                400,
                f"Only {left} {amenity.name.lower()} left on {day.strftime('%d %b')} (stock {stock}).",
            )
        day += timedelta(days=1)
