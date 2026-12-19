from datetime import datetime, timezone, timedelta
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query
from typing import Optional
from pydantic import BaseModel
from enum import Enum
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.database import get_db
from app.models import (
    Booking, Room, RoomType, Guest, RatePlan, FolioItem,
    HousekeepingTask, FoodOrder, FoodOrderItem, MenuItem,
    ActivityBooking as ActivityBookingModel, Activity,
    Payment, BookingGuest, BookingRoom, BookingAmenity, Amenity, DayPackage,
)
from app.dependencies import get_current_user
from app.serialize import row_to_dict
from app.validation import Adults, Children, Quantity, is_admin, parse_datetime, today_ist
from app.services.folio import sync_booking_total
from app.services.inventory import EXTRA_BEDDING_NAME, beds_in_rooms, booking_capacity, check_capacity
from app.services.pricing import (
    amenity_description, amenity_units, check_amenity_stock, package_description, reprice_booking, stay_days,
)
import math


class BookingSource(str, Enum):
    WALK_IN = "WALK_IN"
    PHONE = "PHONE"
    ONLINE = "ONLINE"
    OTA = "OTA"
    WHATSAPP = "WHATSAPP"
    REFERRAL = "REFERRAL"
    PARTNER = "PARTNER"
    IMPORT = "IMPORT"


class BookingStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    CHECKED_IN = "CHECKED_IN"
    CHECKED_OUT = "CHECKED_OUT"
    CANCELLED = "CANCELLED"
    NO_SHOW = "NO_SHOW"


class CompanionData(BaseModel):
    guestName: str
    idType: Optional[str] = None
    idNumber: Optional[str] = None
    idDocumentUrl: Optional[str] = None


class AmenityPick(BaseModel):
    amenityId: str
    quantity: Quantity = 1


class CreateBookingRequest(BaseModel):
    guestId: str
    roomId: str
    roomIds: Optional[list[str]] = None
    packageId: Optional[str] = None
    amenityIds: Optional[list[str]] = None
    amenitySelections: Optional[list[AmenityPick]] = None
    checkIn: str
    checkOut: str
    adults: Adults = 1
    children: Children = 0
    source: BookingSource = BookingSource.WALK_IN
    partnerId: Optional[str] = None
    specialRequests: Optional[str] = None
    companions: Optional[list[CompanionData]] = None
    # Booking made from this enquiry: its reservation hold (if any) is replaced by the booking in
    # the same transaction, and the enquiry is marked converted.
    enquiryId: Optional[str] = None


class UpdateBookingStatusRequest(BaseModel):
    status: BookingStatus
    actualAdults: Optional[Adults] = None
    actualChildren: Optional[Children] = None
    primaryIdDocumentUrl: Optional[str] = None
    companions: Optional[list[CompanionData]] = None
    # Admin only: check out although money is still owed.
    force: bool = False


class UpdateBookingRequest(BaseModel):
    checkIn: Optional[str] = None
    checkOut: Optional[str] = None
    roomId: Optional[str] = None
    adults: Optional[Adults] = None
    children: Optional[Children] = None
    specialRequests: Optional[str] = None


ALLOWED_TRANSITIONS = {
    "CONFIRMED": ["CHECKED_IN", "CANCELLED", "NO_SHOW"],
    "CHECKED_IN": ["CHECKED_OUT"],
    "CHECKED_OUT": [],
    "CANCELLED": [],
    "NO_SHOW": [],
}

router = APIRouter(prefix="/api/bookings", tags=["Bookings"])


async def _calculate_price(db: AsyncSession, room_type_id: str, check_in: datetime, check_out: datetime) -> Decimal:
    rt = await db.get(RoomType, room_type_id)
    if not rt:
        raise HTTPException(404, "Room type not found")

    total = Decimal("0")
    current = datetime(check_in.year, check_in.month, check_in.day)
    end = datetime(check_out.year, check_out.month, check_out.day)

    while current < end:
        is_weekend = current.weekday() >= 5
        day_type = "WEEKEND" if is_weekend else "WEEKDAY"

        result = await db.execute(
            select(RatePlan).where(
                RatePlan.roomTypeId == room_type_id,
                RatePlan.isActive == True,
                RatePlan.startDate <= current,
                RatePlan.endDate >= current,
                RatePlan.dayType.in_([day_type, "ALL"]),
            ).order_by(RatePlan.priority.desc()).limit(1)
        )
        rate_plan = result.scalar_one_or_none()
        night_price = Decimal(str(rate_plan.price)) if rate_plan else Decimal(str(rt.basePrice))
        total += night_price
        current += timedelta(days=1)

    return total


def _naive(value: datetime) -> datetime:
    """Stay dates are compared as plain resort-calendar times (stored as UTC midnight)."""
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


async def _generate_booking_code(db: AsyncSession) -> str:
    # Two desks saving at the same moment would read the same last code. The
    # lock is held until this transaction commits, so the next one sees it.
    from sqlalchemy import text
    from app.validation import IST
    await db.execute(text("SELECT pg_advisory_xact_lock(842017)"))
    date_str = datetime.now(IST).strftime("%Y%m%d")
    prefix = f"SNF-{date_str}"
    result = await db.execute(
        select(Booking).where(Booking.bookingCode.startswith(prefix)).order_by(Booking.bookingCode.desc()).limit(1)
    )
    last = result.scalar_one_or_none()
    seq = 1
    if last:
        parts = last.bookingCode.split("-")
        seq = int(parts[-1]) + 1
    return f"{prefix}-{seq:03d}"


async def _booking_room_ids(db, booking) -> list[str]:
    rows = await db.execute(select(BookingRoom.roomId).where(BookingRoom.bookingId == booking.id))
    ids = [row[0] for row in rows.all()]
    if booking.roomId and booking.roomId not in ids:
        ids.insert(0, booking.roomId)
    return ids


async def _set_booking_rooms_status(db, booking, status: str, housekeeping: bool = False):
    for room_id in await _booking_room_ids(db, booking):
        room = await db.get(Room, room_id)
        if room:
            room.status = status
        if housekeeping:
            db.add(HousekeepingTask(roomId=room_id, taskType="CLEANING", status="PENDING"))


async def _enqueue_booking_message(db, booking, template_key: str, user_id=None):
    from sqlalchemy.orm import selectinload
    from app.services.outbox import dispatch_after_commit, enqueue_message, guest_can_message
    result = await db.execute(
        select(Booking).options(selectinload(Booking.guest), selectinload(Booking.room)).where(Booking.id == booking.id)
    )
    booking = result.scalar_one_or_none() or booking
    guest = booking.guest
    from app.services.templates import booking_params, language_of
    try:
        phone, consent, dnd = guest_can_message(guest, guest.phone if guest else None)
        msg = await enqueue_message(
            db,
            template_key=template_key,
            to_phone=phone,
            values=booking_params(booking, guest, booking.room),
            language=language_of(guest),
            related_type="BOOKING",
            related_id=booking.id,
            user_id=user_id,
            consent=consent,
            dnd=dnd,
        )
        await db.commit()
        await dispatch_after_commit(db, msg)
    except Exception:
        pass


async def _commit_booking(db) -> None:
    """Commit; a clash caught by the database overlap guard is a 409, not a crash."""
    from sqlalchemy.exc import IntegrityError
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "booking_no_overlap" in str(exc.orig):
            raise HTTPException(409, "Room is not available for the selected dates")
        raise


@router.post("")
async def create_booking(body: CreateBookingRequest, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    ci = _naive(parse_datetime(body.checkIn, "Check-in"))
    co = _naive(parse_datetime(body.checkOut, "Check-out"))
    if ci >= co:
        raise HTTPException(400, "Check-out must be after check-in")
    if ci.date() < today_ist() and not is_admin(user):
        raise HTTPException(400, "Check-in date is in the past. Ask an admin to record a past stay.")
    if body.adults + body.children < 1:
        raise HTTPException(400, "Enter at least one person")
    guest = await db.get(Guest, body.guestId)
    if not guest or guest.deletedAt is not None:
        raise HTTPException(404, "Guest not found")

    from app.services.inventory import allocate_room
    from app.services.commission import accrue_commission

    room_ids: list[str] = []
    for rid in (body.roomIds or [body.roomId]):
        if rid and rid not in room_ids:
            room_ids.append(rid)
    if not room_ids:
        raise HTTPException(400, "Choose at least one room")

    if not body.packageId:
        raise HTTPException(400, "Choose a day package")
    package = await db.get(DayPackage, body.packageId)
    if not package or not package.isActive:
        raise HTTPException(400, "Choose a day package")

    enquiry = None
    if body.enquiryId:
        from app.models import Enquiry
        from app.services.reservations import release_holds
        enquiry = await db.get(Enquiry, body.enquiryId)
        if not enquiry:
            raise HTTPException(404, "Enquiry not found")
        # Not committed until the booking is: if any room below is refused, the hold comes back.
        await release_holds(db, enquiry.id)

    rooms = []
    for rid in room_ids:
        rooms.append(await allocate_room(db, rid, ci, co))

    days = stay_days(ci, co)
    paying = max(body.adults, 0)
    total_amount = Decimal(str(package.pricePerPerson)) * paying * days

    picks: dict[str, int] = {}
    for pick in body.amenitySelections or []:
        if pick.amenityId:
            picks[pick.amenityId] = max(int(pick.quantity or 1), 1)
    for aid in body.amenityIds or []:
        if aid and aid not in picks:
            picks[aid] = 1
    amenities = []
    amenity_qty: dict[str, int] = {}
    if picks:
        found = await db.execute(select(Amenity).where(Amenity.id.in_(list(picks)), Amenity.isActive == True))
        by_id = {a.id: a for a in found.scalars().all()}
        if set(picks) - set(by_id):
            raise HTTPException(400, "One of the add-ons is not available")
        for amenity_id, qty in picks.items():
            amenity = by_id[amenity_id]
            if amenity.included:
                continue
            await check_amenity_stock(db, amenity, qty, ci, co)
            amenities.append(amenity)
            amenity_qty[amenity.id] = qty
            total_amount += Decimal(str(amenity.price or 0)) * amenity_units(amenity, qty, days)
    extra_beds = sum(qty for aid, qty in amenity_qty.items() if any(a.id == aid and a.name == EXTRA_BEDDING_NAME for a in amenities))
    check_capacity(body.adults + body.children, beds_in_rooms(rooms), extra_beds)

    booking_code = await _generate_booking_code(db)
    room = rooms[0]

    booking = Booking(
        bookingCode=booking_code,
        guestId=body.guestId,
        roomId=room.id,
        checkIn=ci,
        checkOut=co,
        adults=body.adults,
        children=body.children,
        status="CONFIRMED",
        source=body.source,
        partnerId=body.partnerId,
        packageId=package.id,
        totalAmount=total_amount,
        specialRequests=body.specialRequests,
    )
    db.add(booking)
    await db.flush()

    for comp in body.companions or []:
        name = (comp.guestName or "").strip()
        if not name:
            continue
        db.add(BookingGuest(
            bookingId=booking.id,
            guestName=name,
            idType=comp.idType,
            idNumber=comp.idNumber,
        ))

    for booked_room in rooms:
        db.add(BookingRoom(bookingId=booking.id, roomId=booked_room.id))
    for amenity in amenities:
        db.add(BookingAmenity(
            bookingId=booking.id,
            amenityId=amenity.id,
            quantity=amenity_qty.get(amenity.id, 1),
        ))

    db.add(FolioItem(
        bookingId=booking.id,
        description=package_description(package.name, paying, days),
        category="PACKAGE",
        amount=package.pricePerPerson,
        quantity=paying * days,
        refType="PACKAGE",
        refId=package.id,
    ))
    for amenity in amenities:
        qty = amenity_qty.get(amenity.id, 1)
        unit = Decimal(str(amenity.price or 0))
        if unit > 0:
            db.add(FolioItem(
                bookingId=booking.id,
                description=amenity_description(amenity, qty, days),
                category="AMENITY",
                amount=unit,
                quantity=amenity_units(amenity, qty, days),
                refType="AMENITY",
                refId=amenity.id,
            ))
    await accrue_commission(db, partner_id=body.partnerId, base_amount=total_amount, booking_id=booking.id)
    from app.services.audit import record_audit
    if enquiry:
        from app.models import EnquiryStatus
        enquiry.bookingId = booking.id
        enquiry.status = EnquiryStatus.CONVERTED
        enquiry.guestId = enquiry.guestId or booking.guestId
        await record_audit(db, user_id=getattr(user, "id", None), action="UPDATE", entity="Enquiry", entity_id=enquiry.id,
                           detail=f"Converted to booking {booking_code}; any reservation hold released")
    await record_audit(
        db, user_id=getattr(user, "id", None), action="CREATE", entity="Booking", entity_id=booking.id,
        detail=f"{ci:%d %b} to {co:%d %b}, {body.adults} paying + {body.children} free, {len(rooms)} room(s), Rs {total_amount}",
    )
    await _commit_booking(db)
    await db.refresh(booking)

    await _enqueue_booking_message(db, booking, "booking-confirmed", getattr(user, "id", None))
    booking_id = booking.id
    try:
        from app.services.crm_emails import queue_booking_email
        await queue_booking_email(db, booking_id, "booking-confirmation", user_id=getattr(user, "id", None))
    except Exception:
        await db.rollback()  # an email problem never undoes a booking; the email log shows it
    booking = await db.get(Booking, booking_id)
    await db.refresh(booking)
    return row_to_dict(booking, rels={"guest", "room"})


@router.get("")
async def get_bookings(
    status: Optional[str] = None,
    guestId: Optional[str] = None,
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    skip = (page - 1) * limit
    stmt = select(Booking).options(
        selectinload(Booking.guest),
        selectinload(Booking.room).selectinload(Room.roomType),
    ).where(Booking.deletedAt.is_(None))

    if status:
        stmt = stmt.where(Booking.status == status)
    if guestId:
        stmt = stmt.where(Booking.guestId == guestId)
    if from_date and to_date:
        range_start = datetime.fromisoformat(from_date)
        range_end = datetime.fromisoformat(to_date)
        if len(to_date) <= 10:
            range_end = range_end.replace(hour=23, minute=59, second=59)
        stmt = stmt.where(Booking.checkIn <= range_end, Booking.checkOut >= range_start)
    if search and search.strip():
        # Every booking, not just the page on screen: guest name, phone, email or the booking code.
        from app.services.search import code_matches, guest_matches
        stmt = stmt.join(Guest, Guest.id == Booking.guestId).where(
            or_(code_matches(Booking.bookingCode, search), guest_matches(search)))

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total_q = await db.execute(count_stmt)
    total = total_q.scalar()

    stmt = stmt.order_by(Booking.createdAt.desc()).offset(skip).limit(limit)
    result = await db.execute(stmt)
    bookings_list = result.scalars().all()
    data = [row_to_dict(b, rels={"guest", "room"}) for b in bookings_list]

    booking_ids = [b.id for b in bookings_list]
    if booking_ids:
        from sqlalchemy import case
        signed = case((Payment.status == "REFUNDED", -Payment.amount), else_=Payment.amount)
        paid_q = await db.execute(
            select(Payment.bookingId, func.sum(signed))
            .where(Payment.bookingId.in_(booking_ids), Payment.status.in_(["COMPLETED", "REFUNDED"]))
            .group_by(Payment.bookingId)
        )
        paid_map = {row[0]: float(row[1]) for row in paid_q.all()}
        for d in data:
            d["paidAmount"] = paid_map.get(d["id"], 0)
    else:
        for d in data:
            d["paidAmount"] = 0

    return {"data": data, "meta": {"total": total, "page": page, "limit": limit, "totalPages": math.ceil(total / limit) if total > 0 else 0}}


@router.get("/today")
async def get_today_bookings(user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    # Stay dates are stored as midnight of the resort's (IST) calendar day.
    today = datetime.combine(today_ist(), datetime.min.time())
    tomorrow = today + timedelta(days=1)

    arrivals_q = await db.execute(
        select(Booking).options(selectinload(Booking.guest), selectinload(Booking.room).selectinload(Room.roomType))
        .where(Booking.checkIn >= today, Booking.checkIn < tomorrow, Booking.status.in_(["CONFIRMED", "CHECKED_IN"]))
        .order_by(Booking.checkIn.asc())
    )
    departures_q = await db.execute(
        select(Booking).options(selectinload(Booking.guest), selectinload(Booking.room).selectinload(Room.roomType))
        .where(Booking.checkOut >= today, Booking.checkOut < tomorrow, Booking.status == "CHECKED_IN")
        .order_by(Booking.checkOut.asc())
    )
    return {
        "arrivals": [row_to_dict(b, rels={"guest", "room"}) for b in arrivals_q.scalars().all()],
        "departures": [row_to_dict(b, rels={"guest", "room"}) for b in departures_q.scalars().all()],
    }


@router.get("/calendar")
async def get_calendar(
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    f = datetime.fromisoformat(from_date)
    t = datetime.fromisoformat(to_date)
    result = await db.execute(
        select(Booking).options(selectinload(Booking.guest), selectinload(Booking.room))
        .where(Booking.status.in_(["CONFIRMED", "CHECKED_IN"]), Booking.checkIn <= t, Booking.checkOut >= f)
        .order_by(Booking.checkIn.asc())
    )
    from app.models import InventoryBlock
    from sqlalchemy import or_
    now = datetime.now(timezone.utc)
    blocks_q = await db.execute(
        select(InventoryBlock).options(selectinload(InventoryBlock.room)).where(
            InventoryBlock.start <= t,
            InventoryBlock.end >= f,
            or_(InventoryBlock.expiresAt.is_(None), InventoryBlock.expiresAt > now),
        )
    )
    bookings = result.scalars().all()
    booking_ids = [b.id for b in bookings]
    extra_map: dict[str, list[str]] = {}
    if booking_ids:
        extra_rows = await db.execute(select(BookingRoom).where(BookingRoom.bookingId.in_(booking_ids)))
        for row in extra_rows.scalars().all():
            extra_map.setdefault(row.bookingId, []).append(row.roomId)
    calendar_bookings = []
    for b in bookings:
        data = row_to_dict(b, rels={"guest", "room"})
        calendar_bookings.append(data)
        for room_id in extra_map.get(b.id, []):
            if room_id != b.roomId:
                clone = dict(data)
                clone["roomId"] = room_id
                calendar_bookings.append(clone)
    return {
        "bookings": calendar_bookings,
        "blocks": [row_to_dict(b, rels={"room"}) for b in blocks_q.scalars().all()],
    }


@router.get("/{id}")
async def get_booking(id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Booking).options(
            selectinload(Booking.guest),
            selectinload(Booking.room).selectinload(Room.roomType),
            selectinload(Booking.payments),
            selectinload(Booking.folioItems),
            selectinload(Booking.foodOrders).selectinload(FoodOrder.items).selectinload(FoodOrderItem.menuItem),
            selectinload(Booking.activityBookings).selectinload(ActivityBookingModel.activity),
            selectinload(Booking.bookingGuests),
        ).where(Booking.id == id)
    )
    booking = result.scalar_one_or_none()
    if not booking:
        raise HTTPException(404, "Booking not found")
    data = row_to_dict(booking, rels={"guest", "room", "payments", "folioItems", "foodOrders", "activityBookings", "bookingGuests"})
    from app.services.folio import net_paid
    data["paidAmount"] = float(net_paid(booking.payments))
    room_rows = await db.execute(
        select(BookingRoom).options(selectinload(BookingRoom.room).selectinload(Room.roomType)).where(BookingRoom.bookingId == booking.id)
    )
    data["rooms"] = [row_to_dict(row.room, rels={"roomType"}) for row in room_rows.scalars().all() if row.room]
    amenity_rows = await db.execute(
        select(BookingAmenity).options(selectinload(BookingAmenity.amenity)).where(BookingAmenity.bookingId == booking.id)
    )
    data["amenities"] = [row_to_dict(row.amenity, rels=set()) for row in amenity_rows.scalars().all() if row.amenity]
    if booking.packageId:
        package = await db.get(DayPackage, booking.packageId)
        if package:
            data["package"] = row_to_dict(package, rels=set())
    return data


def _status_text(value) -> str:
    return value.value if hasattr(value, "value") else str(value)


@router.patch("/{id}/status")
async def update_booking_status(id: str, body: UpdateBookingStatusRequest, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Booking).options(selectinload(Booking.room)).where(Booking.id == id)
    )
    booking = result.scalar_one_or_none()
    if not booking:
        raise HTTPException(404, "Booking not found")

    current = _status_text(booking.status)
    allowed = ALLOWED_TRANSITIONS.get(current, [])
    if body.status not in allowed:
        raise HTTPException(400, f"Cannot change a {current.replace('_', ' ').lower()} booking to {body.status.value.replace('_', ' ').lower()}")

    today = today_ist()
    if body.status in ("CHECKED_IN", "NO_SHOW") and booking.checkIn.date() > today:
        raise HTTPException(
            400,
            f"This stay starts on {booking.checkIn.strftime('%d %b %Y')}. Change the dates first to check in or mark a no-show today.",
        )
    if body.status == "CHECKED_IN" and booking.checkOut.date() < today and not is_admin(user):
        raise HTTPException(400, "This stay has already ended. Ask an admin to record it.")
    if body.status == "CHECKED_OUT":
        from app.services.folio import balance_due
        due = await balance_due(db, booking.id)
        if due > 0 and not (body.force and is_admin(user)):
            who = "" if is_admin(user) else " An admin can override."
            raise HTTPException(400, f"₹{due:,.2f} is still due. Settle the bill before check-out.{who}")

    booking.status = body.status
    await db.flush()
    from app.services.audit import record_audit
    detail = body.status.value + (" (forced with balance due)" if body.status == "CHECKED_OUT" and body.force else "")
    await record_audit(db, user_id=getattr(user, "id", None), action="STATUS", entity="Booking", entity_id=booking.id, detail=detail)

    if body.status == "CHECKED_IN":
        # Check-in is when the desk collects ID, so reception may attach it here.
        # Viewing it later stays admin-only (upload router).
        if body.actualAdults is not None or body.actualChildren is not None:
            adults = body.actualAdults if body.actualAdults is not None else (booking.adults or 0)
            children = body.actualChildren if body.actualChildren is not None else (booking.children or 0)
            if adults + children < 1:
                raise HTTPException(400, "Enter at least one person")
            beds, extra_beds = await booking_capacity(db, booking)
            check_capacity(adults + children, beds, extra_beds)
            booking.actualAdults = adults
            booking.actualChildren = children
            await reprice_booking(db, booking)

        if body.primaryIdDocumentUrl:
            guest = await db.get(Guest, booking.guestId)
            if guest:
                guest.idDocumentUrl = body.primaryIdDocumentUrl

        if body.companions:
            for comp in body.companions:
                bg = BookingGuest(
                    bookingId=booking.id,
                    guestName=comp.guestName,
                    idType=comp.idType,
                    idNumber=comp.idNumber,
                    idDocumentUrl=comp.idDocumentUrl,
                )
                db.add(bg)

        await _set_booking_rooms_status(db, booking, "OCCUPIED")
        await db.commit()
        await db.refresh(booking)
        await _enqueue_booking_message(db, booking, "in-stay-upsell", getattr(user, "id", None))

    elif body.status == "CHECKED_OUT":
        await _set_booking_rooms_status(db, booking, "CLEANING", housekeeping=True)
        guest = await db.get(Guest, booking.guestId)
        if guest:
            guest.totalStays = (guest.totalStays or 0) + 1
        await db.commit()
        await db.refresh(booking)
        await _enqueue_booking_message(db, booking, "review-ask", getattr(user, "id", None))

    elif body.status in ("CANCELLED", "NO_SHOW"):
        # Only a CONFIRMED booking can get here, so nobody is in its rooms
        # because of it. Room.status is the room's state right now and may
        # belong to another guest's stay: leave it alone.
        if body.status == "CANCELLED":
            already = await db.execute(
                select(FolioItem).where(FolioItem.bookingId == booking.id, FolioItem.category == "CANCELLED")
            )
            if already.scalar_one_or_none() is None:
                db.add(FolioItem(
                    bookingId=booking.id,
                    description="Cancelled. Charges no longer owed; refunds are separate payment rows.",
                    category="CANCELLED",
                    amount=0,
                    quantity=1,
                ))
        await sync_booking_total(db, booking.id)
        await db.commit()
        await db.refresh(booking)
    else:
        await db.commit()
        await db.refresh(booking)

    return row_to_dict(booking, rels={"guest", "room"})


@router.put("/{id}")
async def update_booking(id: str, body: UpdateBookingRequest, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Booking).options(selectinload(Booking.room)).where(Booking.id == id)
    )
    booking = result.scalar_one_or_none()
    if not booking:
        raise HTTPException(404, "Booking not found")
    if _status_text(booking.status) != "CONFIRMED":
        raise HTTPException(400, "Only confirmed bookings can be edited")

    ci = _naive(parse_datetime(body.checkIn, "Check-in") if body.checkIn else booking.checkIn)
    co = _naive(parse_datetime(body.checkOut, "Check-out") if body.checkOut else booking.checkOut)
    if body.checkIn and ci.date() < today_ist() and not is_admin(user):
        raise HTTPException(400, "Check-in date is in the past. Ask an admin to record a past stay.")
    if ci >= co:
        raise HTTPException(400, "Check-out must be after check-in")

    before = {
        "ci": _naive(booking.checkIn), "co": _naive(booking.checkOut),
        "people": f"{booking.adults}+{booking.children}",
    }
    old_primary = booking.roomId
    new_primary = body.roomId or old_primary
    room_ids = await _booking_room_ids(db, booking)
    room_ids = [new_primary if rid == old_primary else rid for rid in room_ids]
    room_ids = list(dict.fromkeys(room_ids))

    from app.services.inventory import allocate_room
    rooms_changed = bool(body.roomId and body.roomId != old_primary)
    dates_changed = bool(body.checkIn or body.checkOut)
    if rooms_changed or dates_changed:
        # Every room on the booking must be free on the (new) dates.
        for rid in room_ids:
            await allocate_room(db, rid, ci, co, exclude_booking_id=id)

    if dates_changed:
        from app.models import BookingAmenity
        picks = (
            await db.execute(
                select(BookingAmenity, Amenity)
                .join(Amenity, Amenity.id == BookingAmenity.amenityId)
                .where(BookingAmenity.bookingId == booking.id)
            )
        ).all()
        for pick, amenity in picks:
            await check_amenity_stock(db, amenity, int(pick.quantity or 1), ci, co, exclude_booking_id=id)

    if body.checkIn:
        booking.checkIn = ci
    if body.checkOut:
        booking.checkOut = co
    if rooms_changed:
        booking.roomId = new_primary
        old_row = (
            await db.execute(select(BookingRoom).where(BookingRoom.bookingId == booking.id, BookingRoom.roomId == old_primary))
        ).scalar_one_or_none()
        if old_row is not None:
            await db.delete(old_row)
            await db.flush()
        exists = (
            await db.execute(select(BookingRoom).where(BookingRoom.bookingId == booking.id, BookingRoom.roomId == new_primary))
        ).scalar_one_or_none()
        if exists is None:
            db.add(BookingRoom(bookingId=booking.id, roomId=new_primary))
    if body.adults is not None:
        booking.adults = body.adults
    if body.children is not None:
        booking.children = body.children
    if body.specialRequests is not None:
        booking.specialRequests = body.specialRequests

    people = (booking.adults or 0) + (booking.children or 0)
    if people < 1:
        raise HTTPException(400, "Enter at least one person")
    if rooms_changed or body.adults is not None or body.children is not None:
        await db.flush()
        beds, extra_beds = await booking_capacity(db, booking)
        check_capacity(people, beds, extra_beds)
    await reprice_booking(db, booking)

    changes = []
    if dates_changed:
        changes.append(f"dates {before['ci']:%d %b}-{before['co']:%d %b} -> {ci:%d %b}-{co:%d %b}")
    if rooms_changed:
        changes.append("room changed")
    if body.adults is not None or body.children is not None:
        changes.append(f"people {before['people']} -> {booking.adults}+{booking.children}")
    if changes:
        from app.services.audit import record_audit
        await record_audit(
            db, user_id=getattr(user, "id", None), action="EDIT", entity="Booking", entity_id=booking.id,
            detail="; ".join(changes) + f"; total Rs {booking.totalAmount}",
        )
    await _commit_booking(db)
    await db.refresh(booking)
    return row_to_dict(booking, rels={"guest", "room"})
