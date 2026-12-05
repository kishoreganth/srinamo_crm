"""Folio money.

`amount` is the unit price. `quantity` is how many units. The line total is
`amount * quantity`. Summary, invoice, and the screens all use that product.

Which lines count toward what the guest owes:
- TAX lines never count (tax is computed on the invoice).
- CANCELLED lines are notes (amount 0) and VOID lines are charges that were
  cancelled (a food order or an activity): neither counts.
- On a CANCELLED or NO_SHOW booking only CANCELLATION_FEE lines count. The stay
  never happened, so its package and add-ons are not owed. An admin adds a
  cancellation fee line to keep some or all of an advance.

GST: one rate on the TOTAL bill. Food is in that total and has no separate
rate. A GST invoice applies GST_TOTAL_PERCENT (CGST and SGST each half)
to the counted subtotal. A simple invoice applies 0%.
"""

from decimal import Decimal, ROUND_HALF_UP

from app.config import get_settings

NOT_CHARGED = {"TAX", "CANCELLED", "VOID"}
CLOSED_WITHOUT_STAY = {"CANCELLED", "NO_SHOW"}
CANCELLATION_FEE = "CANCELLATION_FEE"


def gst_half() -> Decimal:
    return Decimal(str(get_settings().GST_TOTAL_PERCENT or 0)) / Decimal("2")


def money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def line_total(amount, quantity) -> Decimal:
    # None is a legacy row with no quantity: one unit. 0 is a real zero, for
    # example a package where every guest is under 5. Negative is never valid.
    qty = 1 if quantity is None else max(int(quantity), 0)
    return money(money(amount) * qty)


def _status(value) -> str:
    if value is None:
        return ""
    return value.value if hasattr(value, "value") else str(value)


def is_charged(item, booking_status=None) -> bool:
    category = (item.category or "").upper()
    if category in NOT_CHARGED:
        return False
    if _status(booking_status) in CLOSED_WITHOUT_STAY:
        return category == CANCELLATION_FEE
    return True


def folio_total(items, booking_status=None) -> Decimal:
    return money(sum((line_total(i.amount, i.quantity) for i in items if is_charged(i, booking_status)), Decimal("0")))


def gst_for_items(items, is_gst: bool, booking_status=None):
    subtotal = folio_total(items, booking_status)
    if not is_gst:
        return subtotal, money(0), money(0)
    tax = money(subtotal * gst_half() / Decimal("100"))
    return subtotal, tax, tax


async def _booking_status(db, booking_id: str):
    from app.models import Booking

    booking = await db.get(Booking, booking_id)
    return booking, (_status(booking.status) if booking is not None else None)


async def sync_booking_total(db, booking_id: str) -> Decimal:
    """Set Booking.totalAmount to the folio total. Call after any folio write.

    The folio is the one source of truth for charges; Booking.totalAmount is a
    cached copy that the screens read.
    """
    from sqlalchemy import select
    from app.models import FolioItem

    await db.flush()
    rows = (await db.execute(select(FolioItem).where(FolioItem.bookingId == booking_id))).scalars().all()
    booking, status = await _booking_status(db, booking_id)
    total = folio_total(rows, status)
    if booking is not None:
        booking.totalAmount = total
    return total


async def balance_due(db, booking_id: str) -> Decimal:
    from sqlalchemy import select
    from app.models import FolioItem, Payment

    items = (await db.execute(select(FolioItem).where(FolioItem.bookingId == booking_id))).scalars().all()
    payments = (await db.execute(select(Payment).where(Payment.bookingId == booking_id))).scalars().all()
    _, status = await _booking_status(db, booking_id)
    return money(folio_total(items, status) - net_paid(payments))


async def void_lines(db, booking_id: str | None, ref_id: str, legacy_description: str | None = None) -> int:
    """Void the folio charge made by a cancelled order or activity. Returns lines voided."""
    if not booking_id:
        return 0
    from sqlalchemy import and_, or_, select
    from app.models import FolioItem

    match = [FolioItem.refId == ref_id]
    if legacy_description:
        match.append(and_(FolioItem.refId.is_(None), FolioItem.description == legacy_description))
    rows = (await db.execute(
        select(FolioItem).where(FolioItem.bookingId == booking_id, FolioItem.category != "VOID", or_(*match))
    )).scalars().all()
    for row in rows:
        row.category = "VOID"
        if not row.description.startswith("Cancelled: "):
            row.description = f"Cancelled: {row.description}"
    if rows:
        await sync_booking_total(db, booking_id)
    return len(rows)


def payment_status(payment) -> str:
    status = payment.status
    return status.value if hasattr(status, "value") else str(status)


def net_paid(payments) -> Decimal:
    total = Decimal("0")
    for payment in payments:
        status = payment_status(payment)
        amount = Decimal(str(payment.amount or 0))
        if status == "COMPLETED":
            total += amount
        elif status == "REFUNDED":
            total -= amount
    return money(total)
