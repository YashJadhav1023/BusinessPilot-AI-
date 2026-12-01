"""AI routes: qualify, summarise, draft messages, prepare quotes, usage. Nothing here sends."""

import uuid
from dataclasses import asdict
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.ai import features
from app.ai.orchestrator import AIUnavailable, spend
from app.ai.providers import LLMProvider
from app.audit import record
from app.auth.identity import Identity
from app.config import Settings
from app.db.session import Database
from app.deps import get_db, get_settings_dep, require

router = APIRouter(tags=["ai"])


def get_provider(request: Request) -> LLMProvider | None:
    provider: LLMProvider | None = getattr(request.app.state, "llm_provider", None)
    return provider


def _ai_error(exc: AIUnavailable) -> HTTPException:
    code = {"disabled": 503, "budget": 402, "provider": 502, "invalid_output": 502}[exc.reason]
    return HTTPException(code, exc.message)


class QualifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    include_recommendation: bool = True
    use_ai: bool = True


class DraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    lead_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None
    channel: Literal["whatsapp", "email", "sms"] = "whatsapp"
    purpose: str = Field(default="first follow-up", min_length=2, max_length=200)
    language: str = Field(default="en", max_length=12)

    @model_validator(mode="after")
    def _one(self) -> "DraftIn":
        if (self.lead_id is None) == (self.customer_id is None):
            raise ValueError("Give exactly one of lead_id or customer_id")
        return self


class QuoteItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: uuid.UUID
    variant_id: uuid.UUID | None = None
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=3)


class QuoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: uuid.UUID | None = None
    lead_id: uuid.UUID | None = None
    items: list[QuoteItem] = Field(min_length=1, max_length=30)
    delivery_pin_code: str | None = Field(default=None, pattern=r"^[0-9]{6}$")


@router.post("/v1/leads/{lead_id}/qualify")
async def qualify(
    lead_id: uuid.UUID,
    data: QualifyIn | None = None,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    provider: LLMProvider | None = Depends(get_provider),
) -> dict[str, Any]:
    data = data or QualifyIn()
    try:
        q = await features.qualify_lead(
            db, settings, provider, identity, lead_id, use_ai=data.use_ai
        )
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found") from None
    async with db.for_identity(identity) as session:
        await record(
            session,
            identity,
            "lead.qualify",
            resource_type="lead",
            resource_id=lead_id,
            metadata={"score": q.score, "ai": q.ai_used},
        )
    out = asdict(q)
    if not data.include_recommendation:
        out.pop("recommendation")
    return out


@router.post("/v1/ai/leads/{lead_id}/summary")
async def summary(
    lead_id: uuid.UUID,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    provider: LLMProvider | None = Depends(get_provider),
) -> dict[str, Any]:
    try:
        out = await features.summarize_lead(db, settings, provider, identity, lead_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found") from None
    except AIUnavailable as exc:
        raise _ai_error(exc) from None
    return out.model_dump()


@router.post("/v1/ai/messages/draft")
async def draft(
    data: DraftIn,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    provider: LLMProvider | None = Depends(get_provider),
) -> dict[str, Any]:
    try:
        out = await features.draft_message(
            db,
            settings,
            provider,
            identity,
            lead_id=data.lead_id,
            customer_id=data.customer_id,
            channel=data.channel,
            purpose=data.purpose,
            language=data.language,
        )
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead or customer not found") from None
    except AIUnavailable as exc:
        raise _ai_error(exc) from None
    async with db.for_identity(identity) as session:
        await record(
            session,
            identity,
            "ai.draft_message",
            resource_type="lead" if data.lead_id else "customer",
            resource_id=data.lead_id or data.customer_id,
            metadata={"channel": data.channel, "can_send": out.can_send},
        )
    return asdict(out) | {"sent": False}


@router.post("/v1/quotes/drafts")
async def quote(
    data: QuoteIn,
    identity: Identity = Depends(require("crm:write")),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    try:
        q = await features.prepare_quote(
            db,
            identity,
            items=[i.model_dump() for i in data.items],
            delivery_pin_code=data.delivery_pin_code,
        )
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found") from None
    return asdict(q)


@router.get("/v1/ai/usage")
async def usage(
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    provider: LLMProvider | None = Depends(get_provider),
) -> dict[str, Any]:
    today, month = await spend(db, identity)
    return {
        "enabled": provider is not None,
        "provider": provider.name if provider else None,
        "model": provider.model if provider else None,
        "today_inr": today,
        "month_inr": month,
        "daily_limit_inr": settings.LLM_DAILY_BUDGET_INR,
        "monthly_limit_inr": settings.LLM_MONTHLY_BUDGET_INR,
    }
