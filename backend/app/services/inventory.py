from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Booking, BookingRoom, InventoryBlock, Room


ACTIVE_BOOKING = ("CONFIRMED", "CHECKED_IN")


async def allocate_room(
    db: AsyncSession,
    room_id: str,
    check_in: datetime,
    check_out: datetime,
    *,
    exclude_booking_id: str | None = None,
) -> Room:
    if check_in >= check_out:
        raise HTTPException(400, "Check-out must be after check-in")

    result = await db.execute(
        select(Room)
        .options(selectinload(Room.roomType))
        .where(Room.id == room_id)
        .with_for_update()
    )
    room = result.scalar_one_or_none()
    if not room:
        raise HTTPException(404, "Room not found")

    conflict_q = select(Booking).where(
        Booking.roomId == room_id,
        Booking.status.in_(list(ACTIVE_BOOKING)),
        Booking.deletedAt.is_(None),
        Booking.checkIn < check_out,
        Booking.checkOut > check_in,
    )
    if exclude_booking_id:
        conflict_q = conflict_q.where(Booking.id != exclude_booking_id)
    existing = await db.execute(conflict_q.limit(1))
    if existing.scalar_one_or_none():
        raise HTTPException(409, "Room is not available for the selected dates")

    extra_q = select(BookingRoom).join(Booking, Booking.id == BookingRoom.bookingId).where(
        BookingRoom.roomId == room_id,
        Booking.status.in_(list(ACTIVE_BOOKING)),
        Booking.deletedAt.is_(None),
        Booking.checkIn < check_out,
        Booking.checkOut > check_in,
    )
    if exclude_booking_id:
        extra_q = extra_q.where(Booking.id != exclude_booking_id)
    extra = await db.execute(extra_q.limit(1))
    if extra.scalar_one_or_none():
        raise HTTPException(409, "Room is not available for the selected dates")

    now = datetime.now(timezone.utc)
    block_q = await db.execute(
        select(InventoryBlock).where(
            or_(InventoryBlock.roomId == room_id, InventoryBlock.roomId.is_(None)),
            InventoryBlock.start < check_out,
            InventoryBlock.end > check_in,
            or_(InventoryBlock.expiresAt.is_(None), InventoryBlock.expiresAt > now),
        ).limit(1)
    )
    if block_q.scalar_one_or_none():
        raise HTTPException(409, "Room is blocked for the selected dates")

    return room


async def blocked_room_ids(
    db: AsyncSession,
    check_in: datetime,
    check_out: datetime,
    *,
    ignore_enquiry_id: str | None = None,
) -> set[str]:
    """Rooms taken over the range by an active booking or block. ignore_enquiry_id leaves out that
    enquiry's own reservation hold, so staff converting it to a booking can pick the held rooms."""
    now = datetime.now(timezone.utc)
    booked_q = await db.execute(
        select(Booking.roomId).where(
            Booking.status.in_(list(ACTIVE_BOOKING)),
            Booking.deletedAt.is_(None),
            Booking.checkIn < check_out,
            Booking.checkOut > check_in,
        )
    )
    ids = {row[0] for row in booked_q.all()}

    extra_q = await db.execute(
        select(BookingRoom.roomId)
        .join(Booking, Booking.id == BookingRoom.bookingId)
        .where(
            Booking.status.in_(list(ACTIVE_BOOKING)),
            Booking.deletedAt.is_(None),
            Booking.checkIn < check_out,
            Booking.checkOut > check_in,
        )
    )
    ids.update(row[0] for row in extra_q.all())

    block_stmt = select(InventoryBlock).where(
        InventoryBlock.start < check_out,
        InventoryBlock.end > check_in,
        or_(InventoryBlock.expiresAt.is_(None), InventoryBlock.expiresAt > now),
    )
    if ignore_enquiry_id:
        block_stmt = block_stmt.where(or_(InventoryBlock.enquiryId.is_(None), InventoryBlock.enquiryId != ignore_enquiry_id))
    block_q = await db.execute(block_stmt)
    all_rooms = False
    for block in block_q.scalars().all():
        if block.roomId is None:
            all_rooms = True
            break
        ids.add(block.roomId)
    if all_rooms:
        rooms_q = await db.execute(select(Room.id))
        return {row[0] for row in rooms_q.all()}
    return ids


# The "Extra bedding" add-on (seed.py) adds one bed per unit picked. Its name is
# unique in the Amenity table, so the name identifies it.
EXTRA_BEDDING_NAME = "Extra bedding"


def beds_in_rooms(rooms) -> int:
    return sum(int(getattr(r.roomType, "maxOccupancy", 0) or 0) for r in rooms if r is not None)


def check_capacity(people: int, beds: int, extra_beds: int) -> None:
    capacity = beds + extra_beds
    if people > capacity:
        extra = f" + {extra_beds} extra beds" if extra_beds else ""
        raise HTTPException(
            400,
            f"{people} people do not fit: the rooms sleep {beds}{extra}. Add rooms or extra bedding.",
        )


async def booking_capacity(db: AsyncSession, booking: Booking) -> tuple[int, int]:
    """Beds of every room on the booking, and extra beds bought as an add-on."""
    from app.models import Amenity, BookingAmenity

    room_ids = {booking.roomId}
    extra_rows = await db.execute(select(BookingRoom.roomId).where(BookingRoom.bookingId == booking.id))
    room_ids.update(row[0] for row in extra_rows.all())
    rooms = (
        await db.execute(select(Room).options(selectinload(Room.roomType)).where(Room.id.in_(room_ids)))
    ).scalars().all()
    extra_q = await db.execute(
        select(BookingAmenity.quantity)
        .join(Amenity, Amenity.id == BookingAmenity.amenityId)
        .where(BookingAmenity.bookingId == booking.id, Amenity.name == EXTRA_BEDDING_NAME)
    )
    extra_beds = sum(int(q or 0) for q in extra_q.scalars().all())
    return beds_in_rooms(rooms), extra_beds
