"""What staff type into a search box, as SQL conditions shared by the guest and booking lists."""
import re

from sqlalchemy import func, or_

from app.models import Guest


def _like(text: str) -> str:
    """A LIKE pattern that matches `text` anywhere, with %, _ and \\ taken literally."""
    return "%" + re.sub(r"([\\%_])", r"\\\1", text) + "%"


def guest_matches(text: str):
    """A guest whose full name, email, ID number or phone contains what was typed. The full name
    lets "Rishi Gadiya" match; digits are compared on their own, so "98406 44759" finds 919840644759."""
    text = (text or "").strip()
    pattern = _like(text)
    conditions = [
        func.concat(Guest.firstName, " ", Guest.lastName).ilike(pattern, escape="\\"),
        Guest.email.ilike(pattern, escape="\\"),
        Guest.idNumber.ilike(pattern, escape="\\"),
    ]
    digits = re.sub(r"\D", "", text)
    if len(digits) >= 3:
        conditions.append(Guest.phone.contains(digits, autoescape=True))
    return or_(*conditions)


def code_matches(column, text: str):
    return column.ilike(_like((text or "").strip()), escape="\\")
