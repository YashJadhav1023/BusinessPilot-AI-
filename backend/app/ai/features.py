"""Milestone 3 features: lead qualification, lead summary, message drafts, quote drafts.

Who decides what:
- Prices, totals, delivery area and contact permission: always computed by this code from
  the tenant's own records. The model never sets them.
- The model may only add words (summaries, drafts) and intent signals that it must back
  with an exact quote from the lead's own notes; signals without a real quote are dropped.
- Nothing here sends a message. Drafts come back with `can_send` from the consent policy.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.orchestrator import AIUnavailable, run_structured
from app.ai.providers import LLMProvider
from app.auth.identity import Identity
from app.config import Settings
from app.db.models import Activity, BusinessProfile, Customer, Lead, PriceList, Product
from app.db.session import Database
from app.policy.contact import can_contact

MARKETPLACE_SOURCES = {"indiamart", "tradeindia"}
AI_POINTS_LIMIT = 20  # the model can move a score by at most this much


# ---------------------------------------------------------------- schemas for model output


class IntentSignal(BaseModel):
    signal: Literal[
        "quantity_mentioned",
        "urgent",
        "repeat_order",
        "price_request",
        "delivery_request",
        "not_interested",
    ]
    quote: str = Field(min_length=3, max_length=300)


class QualifyAI(BaseModel):
    summary: str = Field(max_length=600)
    signals: list[IntentSignal] = Field(default_factory=list, max_length=8)
    unknowns: list[str] = Field(default_factory=list, max_length=8)


class SummaryAI(BaseModel):
    summary: str = Field(max_length=1200)
    next_steps: list[str] = Field(default_factory=list, max_length=5)
    unknowns: list[str] = Field(default_factory=list, max_length=8)


class DraftAI(BaseModel):
    message: str = Field(min_length=1, max_length=1500)


SIGNAL_POINTS = {
    "quantity_mentioned": 8,
    "urgent": 6,
    "repeat_order": 6,
    "price_request": 4,
    "delivery_request": 4,
    "not_interested": -20,
}


# ---------------------------------------------------------------- helpers


def _lead_view(lead: Lead, settings: Settings) -> dict[str, Any]:
    view = {
        "company_name": lead.company_name,
        "contact_name": lead.contact_name,
        "city": lead.city,
        "state": lead.state,
        "pin_code": lead.pin_code,
        "business_type": lead.business_type,
        "source": lead.source,
        "status": lead.status,
        "notes": private(settings, lead.notes),
    }
    if settings.LLM_SHARE_CONTACT_DETAILS:
        view |= {"phone": lead.phone, "email": lead.email}
    return view


_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# 8+ digits, allowing spaces, dots, dashes, brackets and a leading + between them.
_PHONE = re.compile(r"\+?\d[\d\s().-]{6,}\d")


def redact_contacts(text: str) -> str:
    return _PHONE.sub("[phone]", _EMAIL.sub("[email]", text))


def private(settings: Settings, text: str | None) -> str | None:
    """Free text goes to the AI provider with phone numbers and emails masked, unless the
    owner turned on LLM_SHARE_CONTACT_DETAILS (review finding 3)."""
    if text is None or settings.LLM_SHARE_CONTACT_DETAILS:
        return text
    return redact_contacts(text)


def _business_view(profile: BusinessProfile | None, products: list[Product]) -> dict[str, Any]:
    return {
        "business_name": profile.display_name if profile else None,
        "industry": profile.industry if profile else None,
        "description": profile.description if profile else None,
        "serviceable_regions": profile.serviceable_regions if profile else [],
        "products": [{"name": p.name, "unit": p.unit} for p in products],
    }


async def _context(session: AsyncSession) -> tuple[BusinessProfile | None, list[Product]]:
    profile = await session.scalar(select(BusinessProfile).limit(1))
    products = list(
        (
            await session.scalars(
                select(Product).where(Product.active.is_(True)).order_by(Product.name).limit(50)
            )
        ).all()
    )
    return profile, products


# ---------------------------------------------------------------- qualification


@dataclass
class Qualification:
    score: int
    evidence: list[dict[str, Any]]
    unknowns: list[str]
    recommendation: str
    summary: str | None
    ai_used: bool
    ai_note: str | None


def rule_evidence(
    lead: Lead, profile: BusinessProfile | None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Deterministic, explainable points. Unknown facts are listed, not guessed."""
    ev: list[dict[str, Any]] = []
    unknowns: list[str] = []

    def add(factor: str, points: int, detail: str) -> None:
        ev.append({"factor": factor, "points": points, "detail": detail, "by": "rules"})

    if lead.source in MARKETPLACE_SOURCES:
        add("enquiry", 20, f"Buyer contacted you through {lead.source}")
    if lead.phone_normalized:
        add("reachable_phone", 15, "Phone number present")
    else:
        unknowns.append("No phone number")
    if lead.email:
        add("reachable_email", 5, "Email present")
    if lead.contact_name:
        add("named_contact", 5, "Contact person known")
    pins = set(profile.serviceable_pin_codes) if profile else set()
    regions = {str(r).strip().lower() for r in (profile.serviceable_regions if profile else [])}
    if lead.pin_code and pins:
        if lead.pin_code in pins:
            add("in_service_area", 20, f"PIN {lead.pin_code} is in your delivery area")
        else:
            add("outside_service_area", -15, f"PIN {lead.pin_code} is outside your delivery area")
    elif lead.city and regions:
        if lead.city.strip().lower() in regions:
            add("in_service_region", 15, f"{lead.city} is one of your regions")
        else:
            add("outside_service_region", -10, f"{lead.city} is not one of your regions")
    else:
        unknowns.append("Delivery area not known (no PIN code, or no service area set)")
    targets = {
        str(t).strip().lower()
        for t in (
            (profile.business_rules or {}).get("target_business_types", []) if profile else []
        )
    }
    if lead.business_type and targets:
        if lead.business_type.strip().lower() in targets:
            add("target_customer_type", 10, f"{lead.business_type} is a target customer type")
    elif not lead.business_type:
        unknowns.append("Business type not known")
    if not lead.notes:
        unknowns.append("No enquiry text, so quantity and timing are unknown")
    return ev, unknowns


def _recommend(lead: Lead, score: int, unknowns: list[str], allowed_contact: bool) -> str:
    if lead.status == "suppressed":
        return "Do not contact: this lead is on the suppression list."
    if any(e for e in unknowns if e.startswith("No phone")) and not lead.email:
        return "Find a phone number or email before any outreach."
    if score >= 60:
        step = "Call or send a quote today."
    elif score >= 35:
        step = "Follow up to learn quantity and delivery location."
    else:
        step = "Low fit. Keep for later or mark lost."
    if not allowed_contact:
        step += " Record the customer's consent before messaging on WhatsApp or email."
    return step


async def qualify_lead(
    db: Database,
    settings: Settings,
    provider: LLMProvider | None,
    identity: Identity,
    lead_id: uuid.UUID,
    *,
    use_ai: bool,
) -> Qualification:
    async with db.for_identity(identity) as session:
        lead = await session.get(Lead, lead_id)
        if lead is None:
            raise LookupError("Lead not found")
        profile, products = await _context(session)
        evidence, unknowns = rule_evidence(lead, profile)
        whatsapp = await can_contact(session, channel="whatsapp", lead_id=lead_id)
        lead_view, business = _lead_view(lead, settings), _business_view(profile, products)

    summary, ai_note, ai_used = None, None, False
    if use_ai and lead.notes and lead.status != "suppressed":
        try:
            out = await run_structured(
                db,
                settings,
                provider,
                identity,
                task="qualify_lead",
                instructions=(
                    "Read the lead. Write a short summary for a salesperson. List intent "
                    "signals only when the lead's notes contain them, and copy the exact "
                    "words from the notes into `quote`. List what is still unknown."
                ),
                data={"business": business, "lead": lead_view},
                schema=QualifyAI,
            )
            ai_used, summary = True, out.summary
            notes_lower = (lead.notes or "").lower()
            ai_points = 0
            for s in out.signals:
                if s.quote.strip().lower() not in notes_lower:
                    continue  # not backed by the lead's own words: ignored
                points = SIGNAL_POINTS[s.signal]
                ai_points += points
                evidence.append(
                    {
                        "factor": s.signal,
                        "points": points,
                        "detail": f'Notes say: "{s.quote.strip()}"',
                        "by": "ai",
                    }
                )
            if abs(ai_points) > AI_POINTS_LIMIT:
                evidence.append(
                    {
                        "factor": "ai_cap",
                        "detail": "AI points capped",
                        "points": (AI_POINTS_LIMIT if ai_points > 0 else -AI_POINTS_LIMIT)
                        - ai_points,
                        "by": "rules",
                    }
                )
            unknowns.extend(u for u in out.unknowns if u not in unknowns)
        except AIUnavailable as exc:
            ai_note = exc.message

    score = (
        0
        if lead.status == "suppressed"
        else max(0, min(100, sum(int(e["points"]) for e in evidence)))
    )
    recommendation = _recommend(lead, score, unknowns, whatsapp.allowed)
    async with db.for_identity(identity) as session:
        fresh = await session.get(Lead, lead_id)
        if fresh is not None:
            fresh.score = score
            fresh.score_evidence = evidence
            if fresh.status == "new" and score >= 35:
                fresh.status = "qualified"
    return Qualification(score, evidence, unknowns[:12], recommendation, summary, ai_used, ai_note)


# ---------------------------------------------------------------- summary


async def summarize_lead(
    db: Database,
    settings: Settings,
    provider: LLMProvider | None,
    identity: Identity,
    lead_id: uuid.UUID,
) -> SummaryAI:
    async with db.for_identity(identity) as session:
        lead = await session.get(Lead, lead_id)
        if lead is None:
            raise LookupError("Lead not found")
        acts = (
            await session.scalars(
                select(Activity)
                .where(Activity.lead_id == lead_id)
                .order_by(Activity.occurred_at.desc())
                .limit(20)
            )
        ).all()
        profile, products = await _context(session)
        data = {
            "business": _business_view(profile, products),
            "lead": _lead_view(lead, settings),
            "activities": [
                {
                    "type": a.activity_type,
                    "when": a.occurred_at.isoformat(),
                    "summary": private(settings, a.summary),
                }
                for a in acts
            ],
        }
    return await run_structured(
        db,
        settings,
        provider,
        identity,
        task="summarize_lead",
        instructions=(
            "Summarise this lead and its history for a salesperson in plain words. "
            "Suggest up to 5 next steps. List unknown facts."
        ),
        data=data,
        schema=SummaryAI,
    )


# ---------------------------------------------------------------- message drafts

_NUM = r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
# ₹45, Rs 45, Rs.45, INR 45, 45 rupees, 45 rs, 45/-  (review finding 6)
_MONEY = re.compile(
    rf"(?:₹|\brs\.?|\binr\b)\s*{_NUM}|{_NUM}\s*(?:rupees?\b|rs\b\.?|inr\b|/-)", re.IGNORECASE
)
_OFFER = re.compile(
    r"%|\b(discount|cashback|offer price|free delivery|free of cost)\b", re.IGNORECASE
)


def money_in(text: str) -> set[Decimal]:
    found: set[Decimal] = set()
    for before, after in _MONEY.findall(text):
        found.add(Decimal((before or after).replace(",", "")))
    return found


def draft_problem(text: str, allowed_prices: set[Decimal]) -> str | None:
    """Why a draft must be discarded, or None. The model may not invent prices or offers."""
    stated = {m.quantize(Decimal("0.01")) for m in money_in(text)}
    if stated - allowed_prices:
        return "The draft stated a price that is not in your price list; discarded"
    if _OFFER.search(text):
        return "The draft mentioned a discount or offer, which only you can decide; discarded"
    return None


@dataclass
class Draft:
    message: str
    channel: str
    can_send: bool
    send_block_reason: str | None


async def draft_message(
    db: Database,
    settings: Settings,
    provider: LLMProvider | None,
    identity: Identity,
    *,
    lead_id: uuid.UUID | None,
    customer_id: uuid.UUID | None,
    channel: str,
    purpose: str,
    language: str,
) -> Draft:
    async with db.for_identity(identity) as session:
        person: Lead | Customer | None = (
            await session.get(Lead, lead_id)
            if lead_id
            else await session.get(Customer, customer_id)
        )
        if person is None:
            raise LookupError("Lead or customer not found")
        profile, products = await _context(session)
        prices = (await session.scalars(select(PriceList.unit_price))).all()
        decision = await can_contact(
            session, channel=channel, lead_id=lead_id, customer_id=customer_id
        )
        who = {
            "company_name": person.company_name,
            "contact_name": person.contact_name,
            "city": person.city,
            "notes": private(settings, person.notes),
        }
    out = await run_structured(
        db,
        settings,
        provider,
        identity,
        task="draft_message",
        # Request fields travel as data, not in the system prompt (review finding 10).
        instructions=(
            "Write one short message from the business to this customer, for the channel, "
            "purpose and language given in `request`. Polite, clear, no pressure. Do not "
            "state any price, discount, offer or delivery date."
        ),
        data={
            "business": _business_view(profile, products),
            "customer": who,
            "request": {"channel": channel, "purpose": purpose, "language": language},
        },
        schema=DraftAI,
    )
    allowed_prices = {Decimal(p).quantize(Decimal("0.01")) for p in prices}
    problem = draft_problem(out.message, allowed_prices)
    if problem:
        raise AIUnavailable("invalid_output", problem)
    return Draft(
        out.message, channel, decision.allowed, None if decision.allowed else decision.reason
    )


# ---------------------------------------------------------------- quote drafts


@dataclass
class QuoteLine:
    product_id: uuid.UUID
    variant_id: uuid.UUID | None
    product_name: str
    unit: str
    quantity: Decimal
    unit_price: Decimal | None
    line_total: Decimal | None
    note: str | None


@dataclass
class QuoteDraft:
    currency: str
    lines: list[QuoteLine]
    subtotal: Decimal
    delivery: str
    notes: list[str]
    complete: bool


async def prepare_quote(
    db: Database, identity: Identity, *, items: list[dict[str, Any]], delivery_pin_code: str | None
) -> QuoteDraft:
    """Deterministic quote from the tenant's price tiers valid now. No model involved."""
    now = datetime.now(UTC)
    lines: list[QuoteLine] = []
    notes: list[str] = ["Taxes (GST) are not included and must be confirmed."]
    async with db.for_identity(identity) as session:
        profile = await session.scalar(select(BusinessProfile).limit(1))
        for item in items:
            product = await session.get(Product, item["product_id"])
            if product is None or not product.active:
                raise LookupError("Product not found")
            qty = Decimal(str(item["quantity"]))
            variant_id = item.get("variant_id")
            tier = await session.scalar(
                select(PriceList)
                .where(
                    PriceList.product_id == product.id,
                    PriceList.variant_id.is_(None)
                    if variant_id is None
                    else PriceList.variant_id == variant_id,
                    PriceList.min_quantity <= qty,
                    or_(PriceList.max_quantity.is_(None), PriceList.max_quantity >= qty),
                    or_(PriceList.valid_from.is_(None), PriceList.valid_from <= now),
                    or_(PriceList.valid_until.is_(None), PriceList.valid_until > now),
                )
                .order_by(PriceList.min_quantity.desc())
                .limit(1)
            )
            if tier is None:
                lines.append(
                    QuoteLine(
                        product.id,
                        variant_id,
                        product.name,
                        product.unit,
                        qty,
                        None,
                        None,
                        "No price set for this quantity",
                    )
                )
                continue
            total = (tier.unit_price * qty).quantize(Decimal("0.01"), ROUND_HALF_UP)
            lines.append(
                QuoteLine(
                    product.id,
                    variant_id,
                    product.name,
                    product.unit,
                    qty,
                    tier.unit_price,
                    total,
                    None,
                )
            )
    pins = set(profile.serviceable_pin_codes) if profile else set()
    if not delivery_pin_code:
        delivery = "unknown"
        notes.append("Delivery PIN code not given.")
    elif not pins:
        delivery = "unknown"
        notes.append("Your delivery area is not set in the business profile.")
    elif delivery_pin_code in pins:
        delivery = "serviceable"
    else:
        delivery = "not_serviceable"
        notes.append(f"PIN {delivery_pin_code} is outside your delivery area.")
    subtotal = sum((ln.line_total for ln in lines if ln.line_total is not None), Decimal("0"))
    complete = all(ln.unit_price is not None for ln in lines) and delivery == "serviceable"
    return QuoteDraft("INR", lines, subtotal, delivery, notes, complete)
