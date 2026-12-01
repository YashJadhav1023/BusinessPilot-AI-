"""Contact permission policy.

Finding a contact is not consent to message it (blueprint section 15). Later messaging
milestones must call can_contact() before any send; it requires a granted, unwithdrawn
consent record for the channel and no suppression entry for the person's phone/email.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ConsentRecord, Customer, Lead
from app.leads.service import is_suppressed

# Consent channel -> suppression channel. social_dm has no phone/email suppression.
_SUPPRESSION_CHANNEL = {"whatsapp": "whatsapp", "email": "email", "sms": "sms", "phone": "phone"}


@dataclass(frozen=True)
class ContactDecision:
    allowed: bool
    reason: str


async def can_contact(
    session: AsyncSession,
    *,
    channel: str,
    lead_id: uuid.UUID | None = None,
    customer_id: uuid.UUID | None = None,
) -> ContactDecision:
    if (lead_id is None) == (customer_id is None):
        raise ValueError("Pass exactly one of lead_id or customer_id")
    person: Lead | Customer | None = (
        await session.get(Lead, lead_id) if lead_id else await session.get(Customer, customer_id)
    )
    if person is None:
        return ContactDecision(False, "not_found")
    if isinstance(person, Lead) and person.status == "suppressed":
        return ContactDecision(False, "suppressed")
    if channel in _SUPPRESSION_CHANNEL and await is_suppressed(
        session,
        phone=person.phone_normalized,
        email=person.email,
        channel=_SUPPRESSION_CHANNEL[channel],
    ):
        return ContactDecision(False, "suppressed")
    owner = (
        ConsentRecord.lead_id == lead_id if lead_id else ConsentRecord.customer_id == customer_id
    )
    latest = await session.scalar(
        select(ConsentRecord)
        .where(owner, ConsentRecord.channel == channel)
        .order_by(ConsentRecord.created_at.desc(), ConsentRecord.id.desc())
        .limit(1)
    )
    if latest is None or latest.status != "granted" or latest.withdrawn_at is not None:
        return ContactDecision(False, "no_consent")
    return ContactDecision(True, "consent_granted")
