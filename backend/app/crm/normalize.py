"""Normalisation used for deduplication and suppression matching."""

import re

_NON_DIGIT = re.compile(r"\D")
_NON_WORD = re.compile(r"[^a-z0-9]+")
_COMPANY_NOISE = re.compile(
    r"\b(pvt|private|ltd|limited|llp|inc|co|company|enterprises?|traders?|the)\b"
)


def normalize_phone(phone: str | None) -> str | None:
    """Digits only; Indian numbers reduced to the 10-digit subscriber number.

    '+91 98765-43210', '098765 43210' and '9876543210' all give '9876543210'.
    """
    if not phone:
        return None
    digits = _NON_DIGIT.sub("", phone)
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits or None


def normalize_email(email: str | None) -> str | None:
    if not email:
        return None
    value = email.strip().lower()
    return value or None


def company_key(name: str, city: str | None = None) -> str:
    """'Shree Ganesh Traders Pvt. Ltd.' + 'Pune' -> 'shree ganesh|pune'."""
    base = _NON_WORD.sub(" ", name.lower())
    base = _COMPANY_NOISE.sub(" ", base)
    base = " ".join(base.split())
    city_part = " ".join(_NON_WORD.sub(" ", (city or "").lower()).split())
    return f"{base}|{city_part}"
