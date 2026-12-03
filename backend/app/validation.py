"""Shared request limits and date parsing.

Money and counts are checked here so every router uses the same rule:
amounts are positive, head counts are whole numbers in a sane range, and a
bad date gives 400 with the field name instead of a 500.
"""

from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import Field, StringConstraints

IST = ZoneInfo("Asia/Kolkata")

MAX_PEOPLE = 500
MAX_QUANTITY = 1000
MAX_AMOUNT = 10_000_000  # ₹1 crore per line or payment

PositiveMoney = Annotated[float, Field(gt=0, le=MAX_AMOUNT)]
NonNegativeMoney = Annotated[float, Field(ge=0, le=MAX_AMOUNT)]
Quantity = Annotated[int, Field(ge=1, le=MAX_QUANTITY)]
Adults = Annotated[int, Field(ge=0, le=MAX_PEOPLE)]
Children = Annotated[int, Field(ge=0, le=MAX_PEOPLE)]
Participants = Annotated[int, Field(ge=1, le=MAX_PEOPLE)]
Percent = Annotated[float, Field(ge=0, le=100)]
RequiredText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def parse_datetime(value: str | None, field: str) -> datetime:
    """Parse an ISO date or date-time. Empty or malformed input is a 400."""
    text = (value or "").strip()
    if not text:
        raise HTTPException(400, f"{field} is required")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        raise HTTPException(400, f"{field} must be a date like 2026-12-31")


def today_ist() -> date:
    return datetime.now(IST).date()


def required_text(value: str | None, field: str) -> str:
    text = (value or "").strip()
    if not text:
        raise HTTPException(400, f"{field} is required")
    return text


def is_admin(user) -> bool:
    role = getattr(user, "role", None)
    role = role.value if hasattr(role, "value") else role
    return role == "ADMIN"
