"""WhatsApp message contract: the one home for every message the app sends.

Each template key is:
- the n8n webhook path the backend posts to (`/webhook/<key>`),
- the Meta template name n8n sends (one name; English and Tamil are two
  translations of it, picked by the `language` field),
- the ordered list of body parameters ({{1}}, {{2}}, ...) in that template.

The backend builds payloads here and refuses to queue a message whose
parameters are missing. backend/scripts/build_n8n_workflows.py generates the
n8n workflow files from this table, and tests/test_n8n_workflows.py fails when
the files drift from it. Edit this file, then regenerate; never hand-edit the
workflow JSON.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from fastapi import HTTPException

IST = ZoneInfo("Asia/Kolkata")
LANGUAGES = ("en", "ta")
DEFAULT_LANGUAGE = "en"


@dataclass(frozen=True)
class Template:
    key: str
    meta_name: str
    params: tuple[str, ...]
    purpose: str
    # Suggested English body for the Meta template; {{n}} is params[n-1].
    sample: str


TEMPLATES: dict[str, Template] = {
    t.key: t
    for t in (
        Template(
            "booking-confirmed", "booking_confirmed",
            ("guestName", "bookingCode", "checkInText", "checkOutText", "roomNumber", "totalText", "mapUrl"),
            "Sent when a booking is created, and from the booking page 'Confirmation' button.",
            "Hi {{1}}, your booking {{2}} at SriNamo Farms Resort is confirmed: {{3}} to {{4}}, room {{5}}. Total {{6}}. Directions: {{7}}",
        ),
        Template(
            "checkin-reminder", "checkin_reminder",
            ("guestName", "checkInText", "roomNumber", "mapUrl"),
            "Daily 08:00 IST for stays starting in 20-28 hours, and the booking page 'Check-in reminder' button.",
            "Hi {{1}}, see you tomorrow! Check-in is {{2}}, room {{3}}. Directions: {{4}}",
        ),
        Template(
            "in-stay-upsell", "in_stay_welcome",
            ("guestName", "roomNumber"),
            "Sent on check-in: welcome, plus a pointer to activities and room-service food.",
            "Welcome to SriNamo Farms, {{1}}! You are in room {{2}}. Ask the front desk about today's activities, or order food to your room.",
        ),
        Template(
            "review-ask", "review_ask",
            ("guestName", "reviewUrl"),
            "Sent on check-out, and from the booking, bulk and guest-page review buttons.",
            "Thank you for staying with us, {{1}}. We would love your review: {{2}}",
        ),
        Template(
            "payment-reminder", "payment_reminder",
            ("guestName", "bookingCode", "balanceText"),
            "API only (POST /api/actions/bookings/{id}/payment-reminder).",
            "Hi {{1}}, a balance of {{3}} is due on booking {{2}}. Please pay at the front desk or reply to this message.",
        ),
        Template(
            "win-back", "win_back",
            ("guestName",),
            "Guest page 'Win-back' button. No discount code.",
            "Hi {{1}}, we miss you at SriNamo Farms! Reply to this message to plan your next visit.",
        ),
        Template(
            "lead-quote", "lead_quote",
            ("guestName", "occasionText", "quoteText"),
            "Leads 'Quote' button.",
            "Hi {{1}}, thank you for asking about your {{2}} at SriNamo Farms. Our quote is {{3}}. Reply to confirm or ask questions.",
        ),
        Template(
            "promo", "promo_offer",
            ("guestName", "title", "offer", "validText"),
            "Admin promo campaign (Settings > WhatsApp). One message per consenting guest.",
            "Hi {{1}}, {{2}}: {{3}}. Valid {{4}}. Reply to book.",
        ),
        Template(
            "birthday", "birthday_wish",
            ("guestName",),
            "Daily 08:00 IST for consenting guests whose birthday is today. No discount code.",
            "Happy birthday, {{1}}! Warm wishes from all of us at SriNamo Farms.",
        ),
    )
}


def _clean(value: Any) -> str:
    """Meta rejects empty parameters and parameters with newlines, tabs or runs of spaces."""
    text = "" if value is None else str(value)
    return re.sub(r"\s+", " ", text).strip()


def language_of(person) -> str:
    lang = (getattr(person, "preferredLanguage", None) or DEFAULT_LANGUAGE).lower()
    return lang if lang in LANGUAGES else DEFAULT_LANGUAGE


def date_text(value: datetime | None) -> str:
    if not value:
        return ""
    local = value.astimezone(IST) if value.tzinfo else value
    return local.strftime("%a, %d %b %Y")


def money_text(value: Decimal | float | int | None) -> str:
    amount = Decimal(str(value or 0)).quantize(Decimal("1"))
    whole = f"{int(amount):d}"
    # Indian grouping: 12,34,567
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = re.sub(r"(\d)(?=(\d{2})+$)", r"\1,", head)
        whole = f"{head},{tail}"
    return f"₹{whole}"


def booking_params(booking, guest, room, *, balance: Decimal | None = None) -> dict[str, str]:
    from app.config import get_settings

    settings = get_settings()
    params = {
        "guestName": _clean(getattr(guest, "firstName", "")) or "Guest",
        "bookingCode": _clean(booking.bookingCode),
        "checkInText": date_text(booking.checkIn),
        "checkOutText": date_text(booking.checkOut),
        "roomNumber": _clean(getattr(room, "roomNumber", "")),
        "totalText": money_text(booking.totalAmount),
        "mapUrl": _clean(settings.RESORT_MAP_URL),
        "reviewUrl": _clean(settings.REVIEW_URL),
    }
    if balance is not None:
        params["balanceText"] = money_text(balance)
    return params


def guest_params(guest) -> dict[str, str]:
    from app.config import get_settings

    return {
        "guestName": _clean(guest.firstName) or "Guest",
        "reviewUrl": _clean(get_settings().REVIEW_URL),
    }


def lead_params(lead) -> dict[str, str]:
    occasion = lead.occasion.value if hasattr(lead.occasion, "value") else (lead.occasion or "STAY")
    return {
        "guestName": _clean(lead.name) or "Guest",
        "occasionText": str(occasion).replace("_", " ").lower(),
        "quoteText": money_text(lead.expectedValue) if lead.expectedValue else "on request",
    }


def payload_for(template_key: str, values: dict[str, Any], language: str) -> dict[str, Any]:
    """The payload stored on the outbox row: exactly the template's parameters, plus language.

    Raises 400 when a parameter is missing or blank, so a message never reaches
    Meta with a hole in it.
    """
    template = TEMPLATES.get(template_key)
    if template is None:
        raise HTTPException(500, f"Unknown message template {template_key}")
    payload: dict[str, Any] = {}
    missing = []
    for name in template.params:
        text = _clean(values.get(name))
        if not text:
            missing.append(name)
        payload[name] = text
    if missing:
        raise HTTPException(400, f"Cannot send {template_key}: missing {', '.join(missing)}")
    payload["language"] = language if language in LANGUAGES else DEFAULT_LANGUAGE
    return payload


def numbered_values(template_key: str, payload: dict[str, Any]) -> dict[str, str]:
    """The template's values numbered like its placeholders: {"1": guestName, "2": …}."""
    template = TEMPLATES[template_key]
    return {str(i + 1): str(payload.get(name, "")) for i, name in enumerate(template.params)}


def message_text(template_key: str, payload: dict[str, Any]) -> str:
    """The message as plain text: the suggested English body with its values filled in. Used when
    WhatsApp lets us send free text (inside the guest's 24-hour window, or the Twilio Sandbox)."""
    template = TEMPLATES[template_key]
    text = template.sample
    for number, value in numbered_values(template_key, payload).items():
        text = text.replace("{{" + number + "}}", value)
    return text


def keys() -> Iterable[str]:
    return TEMPLATES.keys()
