import os
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from typing import Optional
from pydantic import BaseModel
from enum import Enum
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.database import get_db
from app.models import Booking, FolioItem, Payment, Invoice, Guest, Room
from app.dependencies import get_current_user, require_admin
from app.serialize import row_to_dict
from app.services.audit import record_audit
from app.config import get_settings
from app.services.folio import CANCELLATION_FEE, balance_due, folio_total, gst_for_items, is_charged, line_total, net_paid, sync_booking_total
from app.validation import PositiveMoney, Quantity, RequiredText, is_admin
from app.services.invoice_pdf import INVOICE_DIR, write_invoice_pdf


class PaymentMethod(str, Enum):
    CASH = "CASH"
    UPI = "UPI"
    CARD = "CARD"
    RAZORPAY = "RAZORPAY"
    BANK_TRANSFER = "BANK_TRANSFER"


class CreateFolioItemRequest(BaseModel):
    description: RequiredText
    category: RequiredText
    amount: PositiveMoney
    quantity: Quantity = 1


class CreatePaymentRequest(BaseModel):
    bookingId: str
    amount: PositiveMoney
    method: PaymentMethod
    paymentType: Optional[str] = None
    transactionId: Optional[str] = None
    notes: Optional[str] = None


class CreateInvoiceRequest(BaseModel):
    isGstInvoice: bool = False
    guestGstin: Optional[str] = None


class RefundRequest(BaseModel):
    bookingId: str
    amount: PositiveMoney
    method: PaymentMethod
    notes: Optional[str] = None


router = APIRouter(prefix="/api/billing", tags=["Billing"])


@router.get("/folio/{bookingId}")
async def get_folio(bookingId: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    booking = await db.get(Booking, bookingId)
    status = booking.status if booking else None
    result = await db.execute(
        select(FolioItem).where(FolioItem.bookingId == bookingId).order_by(FolioItem.createdAt.asc())
    )
    items = result.scalars().all()
    grouped = {}
    items_list = []
    for item in items:
        d = row_to_dict(item, rels=set())
        d["charged"] = is_charged(item, status)
        items_list.append(d)
        cat = item.category
        if cat not in grouped:
            grouped[cat] = []
        grouped[cat].append(d)
    return {"items": items_list, "grouped": grouped, "total": float(folio_total(items, status))}


@router.post("/folio/{bookingId}/item")
async def add_folio_item(bookingId: str, body: CreateFolioItemRequest, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    booking = await db.get(Booking, bookingId)
    if not booking:
        raise HTTPException(404, "Booking not found")
    category = body.category.upper()
    status = booking.status.value if hasattr(booking.status, "value") else str(booking.status)
    if category in ("TAX", "VOID", "CANCELLED"):
        raise HTTPException(400, f"{category.title()} lines are added by the system")
    if category == CANCELLATION_FEE:
        if not is_admin(user):
            raise HTTPException(403, "Only an admin can charge a cancellation fee")
        if status not in ("CANCELLED", "NO_SHOW"):
            raise HTTPException(400, "A cancellation fee is only for a cancelled or no-show booking")
    elif status in ("CANCELLED", "NO_SHOW"):
        raise HTTPException(400, "This booking is closed. Only a cancellation fee can be added.")
    elif status == "CHECKED_OUT" and not is_admin(user):
        raise HTTPException(400, "The guest has checked out. Ask an admin to correct the bill.")
    item = FolioItem(bookingId=bookingId, description=body.description, category=category, amount=body.amount, quantity=body.quantity)
    db.add(item)
    await sync_booking_total(db, bookingId)
    await db.commit()
    await db.refresh(item)
    return row_to_dict(item, rels=set())


@router.get("/payments/{bookingId}")
async def get_payments(bookingId: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    booking = await db.get(Booking, bookingId)
    if not booking:
        raise HTTPException(404, "Booking not found")
    result = await db.execute(
        select(Payment).where(Payment.bookingId == bookingId).order_by(Payment.createdAt.desc())
    )
    return [row_to_dict(p, rels=set()) for p in result.scalars().all()]


@router.post("/payments")
async def record_payment(body: CreatePaymentRequest, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from datetime import datetime, timezone
    booking = await db.get(Booking, body.bookingId)
    if not booking:
        raise HTTPException(404, "Booking not found")
    payment_type = (body.paymentType or "PARTIAL").upper()
    if payment_type == "REFUND":
        raise HTTPException(400, "Record refunds with the refund action")
    due = await balance_due(db, body.bookingId)
    # Advances included: the desk never collects more than the bill.
    if Decimal(str(body.amount)) > due:
        if due <= 0:
            raise HTTPException(400, "Nothing is due on this booking")
        raise HTTPException(400, f"Payment is more than the balance due (₹{due:,.2f})")
    payment = Payment(
        bookingId=body.bookingId,
        amount=body.amount,
        method=body.method,
        status="COMPLETED",
        paymentType=payment_type,
        transactionId=body.transactionId,
        paidAt=datetime.now(timezone.utc),
        notes=body.notes,
    )
    db.add(payment)

    guest = await db.get(Guest, booking.guestId)
    if guest:
        guest.totalSpent = Decimal(str(guest.totalSpent or 0)) + Decimal(str(body.amount))

    await record_audit(
        db,
        user_id=getattr(user, "id", None),
        action="PAYMENT",
        entity="Payment",
        entity_id=booking.id,
        detail=f"COMPLETED {body.amount} {body.method.value}",
    )
    await db.commit()
    await db.refresh(payment)
    return row_to_dict(payment, rels=set())


@router.post("/refunds")
async def record_refund(body: RefundRequest, user=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    if body.amount <= 0:
        raise HTTPException(400, "Refund amount must be greater than zero")
    booking = await db.get(Booking, body.bookingId)
    if not booking:
        raise HTTPException(404, "Booking not found")
    pay_q = await db.execute(select(Payment).where(Payment.bookingId == body.bookingId))
    if net_paid(pay_q.scalars().all()) < Decimal(str(body.amount)):
        raise HTTPException(400, "Refund is larger than the amount paid")
    payment = Payment(
        bookingId=body.bookingId,
        amount=body.amount,
        method=body.method,
        status="REFUNDED",
        paymentType="REFUND",
        notes=body.notes or "Refund",
    )
    db.add(payment)
    guest = await db.get(Guest, booking.guestId)
    if guest:
        guest.totalSpent = max(Decimal("0"), Decimal(str(guest.totalSpent or 0)) - Decimal(str(body.amount)))
    await record_audit(
        db,
        user_id=getattr(user, "id", None),
        action="REFUND",
        entity="Payment",
        entity_id=booking.id,
        detail=f"REFUNDED {body.amount} {body.method.value}",
    )
    await db.commit()
    await db.refresh(payment)
    return row_to_dict(payment, rels=set())


@router.get("/summary/{bookingId}")
async def get_payment_summary(bookingId: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    booking = await db.get(Booking, bookingId)
    if not booking:
        raise HTTPException(404, "Booking not found")
    folio_q = await db.execute(select(FolioItem).where(FolioItem.bookingId == bookingId))
    folio_items = folio_q.scalars().all()
    pay_q = await db.execute(select(Payment).where(Payment.bookingId == bookingId))
    payments = pay_q.scalars().all()

    total_charges = folio_total(folio_items, booking.status)
    total_paid = net_paid(payments)
    balance = total_charges - total_paid
    return {
        "totalCharges": float(total_charges),
        "totalPaid": float(total_paid),
        "balance": float(balance),
        "payments": [row_to_dict(p, rels=set()) for p in payments],
    }


@router.post("/invoices/{bookingId}")
async def generate_invoice(bookingId: str, body: CreateInvoiceRequest, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Booking)
        .options(selectinload(Booking.guest), selectinload(Booking.room).selectinload(Room.roomType), selectinload(Booking.folioItems))
        .where(Booking.id == bookingId)
    )
    booking = result.scalar_one_or_none()
    if not booking:
        raise HTTPException(404, "Booking not found")

    if body.isGstInvoice and not float(get_settings().GST_TOTAL_PERCENT or 0):
        raise HTTPException(400, "GST rate is not set. Set GST_TOTAL_PERCENT before issuing a GST invoice.")
    subtotal, cgst, sgst = gst_for_items(booking.folioItems, body.isGstInvoice, booking.status)
    if subtotal <= 0:
        raise HTTPException(400, "Nothing to invoice: the folio total is zero or less")
    total_amount = subtotal + cgst + sgst

    await db.execute(text("SELECT pg_advisory_xact_lock(842016)"))
    from datetime import datetime
    now = datetime.now()
    fy = now.year if now.month >= 4 else now.year - 1
    prefix = f"SNF-INV-{fy}{(fy + 1) % 100:02d}"
    last_q = await db.execute(
        select(Invoice).where(Invoice.invoiceNumber.startswith(prefix)).order_by(Invoice.invoiceNumber.desc()).limit(1)
    )
    last = last_q.scalar_one_or_none()
    seq = 1
    if last:
        parts = last.invoiceNumber.split("-")
        seq = int(parts[-1]) + 1
    invoice_number = f"{prefix}-{seq:05d}"

    invoice = Invoice(
        bookingId=bookingId,
        invoiceNumber=invoice_number,
        subtotal=subtotal,
        cgst=cgst,
        sgst=sgst,
        igst=Decimal("0"),
        totalAmount=total_amount,
        guestGstin=body.guestGstin,
        isGstInvoice=body.isGstInvoice,
    )
    db.add(invoice)
    await db.flush()
    try:
        write_invoice_pdf(invoice, booking)
        invoice.pdfUrl = f"/api/billing/invoices/{invoice.id}/pdf"
    except Exception:
        invoice.pdfUrl = None
    await record_audit(
        db,
        user_id=getattr(user, "id", None),
        action="INVOICE",
        entity="Invoice",
        entity_id=invoice.id,
        detail=invoice_number,
    )
    await db.commit()
    await db.refresh(invoice)
    return row_to_dict(invoice, rels=set())


@router.get("/invoices/{id}/pdf")
async def download_invoice_pdf(id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    invoice = await db.get(Invoice, id)
    if not invoice:
        raise HTTPException(404, "Invoice not found")
    path = os.path.join(INVOICE_DIR, f"{invoice.id}.pdf")
    if not os.path.isfile(path):
        raise HTTPException(404, "Invoice PDF not found")
    return FileResponse(path, media_type="application/pdf", filename=f"{invoice.invoiceNumber}.pdf")


@router.get("/invoices/{id}")
async def get_invoice(id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Invoice).options(
            selectinload(Invoice.booking).selectinload(Booking.guest),
            selectinload(Invoice.booking).selectinload(Booking.room).selectinload(Room.roomType),
            selectinload(Invoice.booking).selectinload(Booking.folioItems),
        ).where(Invoice.id == id)
    )
    invoice = result.scalar_one_or_none()
    if not invoice:
        raise HTTPException(404, "Invoice not found")
    return row_to_dict(invoice, rels={"booking"})
