"""Shared types for marketplace lead-source connectors.

Only official, seller-authorised APIs are used (blueprint 1.1 and 21.9): each connector
reads the enquiries and buy-leads that the tenant's own marketplace account received.
No scraping, no browser automation, no searching other people's listings.
"""

import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, ValidationError

from app.leads.service import LeadFields

_PIN = re.compile(r"^[0-9]{6}$")


class ProviderError(Exception):
    """kind: auth (bad/expired key), rate_limited, temporary, bad_response."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass
class FetchResult:
    leads: list[LeadFields]
    skipped: int


class _Email(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr


class _Lengths(BaseModel):
    """Reuses the API's limits so marketplace data cannot exceed column rules."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    company_name: str = Field(min_length=2, max_length=160)
    contact_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    city: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=80)
    business_type: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)
    source_reference: str = Field(min_length=1, max_length=200)


def clean_text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text[:limit] or None


def build_lead(
    *,
    source: str,
    source_reference: Any,
    company_name: Any,
    contact_name: Any = None,
    phone: Any = None,
    email: Any = None,
    city: Any = None,
    state: Any = None,
    pin_code: Any = None,
    notes: Any = None,
) -> LeadFields | None:
    """Normalise one marketplace record. Bad optional fields are dropped, not fatal;
    a record with no usable name or reference is skipped (returns None)."""
    contact = clean_text(contact_name, 120)
    company = clean_text(company_name, 160) or contact
    email_value = clean_text(email, 254)
    if email_value:
        try:
            email_value = str(_Email(email=email_value).email)
        except ValidationError:
            email_value = None
    pin = clean_text(pin_code, 6)
    try:
        checked = _Lengths(
            company_name=company or "",
            contact_name=contact,
            phone=clean_text(phone, 32),
            city=clean_text(city, 80),
            state=clean_text(state, 80),
            notes=clean_text(notes, 2000),
            source_reference=clean_text(source_reference, 200) or "",
        )
    except ValidationError:
        return None
    return LeadFields(
        company_name=checked.company_name,
        source=source,
        contact_name=checked.contact_name,
        phone=checked.phone,
        email=email_value,
        city=checked.city,
        state=checked.state,
        pin_code=pin if pin and _PIN.match(pin) else None,
        notes=checked.notes,
        source_reference=checked.source_reference,
    )
