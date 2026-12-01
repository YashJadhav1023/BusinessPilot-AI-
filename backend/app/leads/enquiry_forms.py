"""Website enquiry forms: a free, first-party lead source.

Owner side (logged in): create a form, get a hosted link and HTML to paste into their
own website, turn it off. Public side (no login): show the form, accept a submission.

A submission becomes a lead through the normal create_lead() rules (dedupe, suppression).
Consent is recorded only when the visitor ticks the box themselves, with the form as
evidence (blueprint 15: discovery is not consent). Spam controls: hidden honeypot field,
per-IP rate limit, field length limits, phone or email required.
"""

import html
import secrets
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError
from sqlalchemy import select, update

from app.audit import record
from app.auth import throttle
from app.auth.identity import Identity
from app.common.patch import PatchModel
from app.config import Settings
from app.crm.normalize import normalize_email, normalize_phone
from app.db.models import Activity, BusinessProfile, ConsentRecord, EnquiryForm
from app.db.session import Database
from app.db.tenant_context import apply_context
from app.deps import get_db, get_settings_dep, require
from app.leads.service import LeadFields, create_lead

router = APIRouter(tags=["enquiry-forms"])

SOURCE = "website_form"
PAGE_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https:; "
    "frame-ancestors 'none'; base-uri 'none'"
)


class FormIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    thank_you_url: HttpUrl | None = None


class FormPatch(PatchModel):
    not_nullable = ("name", "active")  # finding 2: explicit null is a 422, not a 500
    name: str | None = Field(default=None, min_length=1, max_length=80)
    thank_you_url: HttpUrl | None = None
    active: bool | None = None


class FormOut(BaseModel):
    id: uuid.UUID
    name: str
    public_key: str
    public_url: str
    embed_html: str
    thank_you_url: str | None
    active: bool
    submissions: int
    created_at: datetime


class Submission(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    company: str | None = Field(default=None, max_length=160)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=254)
    city: str | None = Field(default=None, max_length=80)
    pin_code: str | None = Field(default=None, pattern=r"^[0-9]{6}$")
    message: str | None = Field(default=None, max_length=2000)
    consent_whatsapp: str | None = None
    consent_email: str | None = None


class Items[T](BaseModel):
    items: list[T]


def _public_url(settings: Settings, key: str) -> str:
    return f"{settings.API_PUBLIC_URL.rstrip('/')}/v1/public/enquiry/{key}"


def _fields_html() -> str:
    rows = [
        ("name", "Your name *", "text", "required"),
        ("company", "Business name", "text", ""),
        ("phone", "Phone / WhatsApp", "tel", ""),
        ("email", "Email", "email", ""),
        ("city", "City", "text", ""),
        ("pin_code", "PIN code", "text", 'inputmode="numeric" pattern="[0-9]{6}"'),
    ]
    out = [
        f'<label>{label}<input name="{n}" type="{t}" {extra}></label>'
        for n, label, t, extra in rows
    ]
    out.append('<label>What do you need?<textarea name="message" rows="4"></textarea></label>')
    out.append(
        '<label class="check"><input type="checkbox" name="consent_whatsapp" '
        'value="yes"> You may contact me on WhatsApp about this enquiry</label>'
    )
    out.append(
        '<label class="check"><input type="checkbox" name="consent_email" '
        'value="yes"> You may email me about this enquiry</label>'
    )
    # Honeypot: hidden from people, filled in by bots.
    out.append(
        '<input name="website" type="text" tabindex="-1" autocomplete="off" '
        'style="position:absolute;left:-9999px" aria-hidden="true">'
    )
    out.append('<button type="submit">Send enquiry</button>')
    return "\n".join(out)


def embed_html(settings: Settings, key: str) -> str:
    return (
        f'<form method="post" action="{html.escape(_public_url(settings, key))}" '
        f'accept-charset="utf-8">\n{_fields_html()}\n</form>'
    )


def _page(title: str, body: str) -> HTMLResponse:
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:32rem;margin:2rem auto;padding:0 1rem}}
label{{display:block;margin:.6rem 0}}input,textarea{{display:block;width:100%;padding:.5rem;
box-sizing:border-box}}label.check input{{display:inline;width:auto}}
button{{padding:.6rem 1.2rem;margin-top:.8rem}}</style></head>
<body><h1>{html.escape(title)}</h1>{body}</body></html>"""
    return HTMLResponse(
        doc,
        headers={
            "Content-Security-Policy": PAGE_CSP,
            "X-Frame-Options": "DENY",
            "Cache-Control": "no-store",
        },
    )


def _out(settings: Settings, f: EnquiryForm) -> FormOut:
    return FormOut(
        id=f.id,
        name=f.name,
        public_key=f.public_key,
        public_url=_public_url(settings, f.public_key),
        embed_html=embed_html(settings, f.public_key),
        thank_you_url=f.thank_you_url,
        active=f.active,
        submissions=f.submissions,
        created_at=f.created_at,
    )


# ---------------------------------------------------------------- owner side


@router.get("/v1/enquiry-forms", response_model=Items[FormOut])
async def list_forms(
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Items[FormOut]:
    async with db.for_identity(identity) as session:
        rows = (await session.scalars(select(EnquiryForm).order_by(EnquiryForm.created_at))).all()
    return Items[FormOut](items=[_out(settings, f) for f in rows])


@router.post("/v1/enquiry-forms", response_model=FormOut, status_code=status.HTTP_201_CREATED)
async def create_form(
    data: FormIn,
    identity: Identity = Depends(require("integrations:manage")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> FormOut:
    async with db.for_identity(identity) as session:
        form = EnquiryForm(
            tenant_id=identity.tenant_id,
            name=data.name,
            public_key="bpf_" + secrets.token_urlsafe(18),
            thank_you_url=str(data.thank_you_url) if data.thank_you_url else None,
        )
        session.add(form)
        await session.flush()
        await record(
            session,
            identity,
            "enquiry_form.create",
            resource_type="enquiry_form",
            resource_id=form.id,
        )
        await session.refresh(form)
    return _out(settings, form)


@router.patch("/v1/enquiry-forms/{form_id}", response_model=FormOut)
async def patch_form(
    form_id: uuid.UUID,
    data: FormPatch,
    identity: Identity = Depends(require("integrations:manage")),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> FormOut:
    async with db.for_identity(identity) as session:
        form = await session.get(EnquiryForm, form_id)
        if form is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Form not found")
        changes = data.model_dump(exclude_unset=True)
        for key, value in changes.items():
            setattr(form, key, str(value) if key == "thank_you_url" and value else value)
        await session.flush()
        await record(
            session,
            identity,
            "enquiry_form.update",
            resource_type="enquiry_form",
            resource_id=form_id,
            metadata={"fields": sorted(changes)},
        )
        await session.refresh(form)
    return _out(settings, form)


# ---------------------------------------------------------------- public side


async def _find(db: Database, key: str) -> tuple[uuid.UUID, uuid.UUID, str, str | None]:
    async with db.transaction(form_key=key) as session:
        form = await session.scalar(select(EnquiryForm).where(EnquiryForm.public_key == key))
        if form is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "This form is not available")
        tenant_id, form_id, thanks = form.tenant_id, form.id, form.thank_you_url
        await apply_context(session, tenant_id=tenant_id, form_key=key)
        profile = await session.get(BusinessProfile, tenant_id)
    return tenant_id, form_id, (profile.display_name if profile else "Enquiry"), thanks


@router.get("/v1/public/enquiry/{key}", include_in_schema=False)
async def show_form(key: str, db: Database = Depends(get_db)) -> HTMLResponse:
    _, _, business, _ = await _find(db, key[:64])
    body = f'<p>Send us your enquiry.</p><form method="post">{_fields_html()}</form>'
    return _page(business, body)


@router.post("/v1/public/enquiry/{key}", include_in_schema=False)
async def submit_form(
    key: str,
    request: Request,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    key = key[:64]
    # Unknown or inactive keys stop here, before anything is written (review finding 4).
    tenant_id, form_id, business, thanks = await _find(db, key)
    ip = request.client.host if request.client else "-"
    limit = throttle.ThrottleKey(
        throttle.keys_for(settings, f"form:{key}", ip)[0].key_hash,
        settings.FORM_SUBMISSIONS_PER_IP_PER_15MIN,
    )
    if await throttle.count_attempt(db, [limit]):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many enquiries from your connection. Please try later.",
        )
    raw = dict(await request.form())
    thanks_page = _page(business, "<p>Thank you. We will get back to you soon.</p>")
    if raw.get("website"):
        return thanks_page  # honeypot filled: looks like success, nothing stored
    try:
        sub = Submission.model_validate({k: v for k, v in raw.items() if isinstance(v, str)})
    except ValidationError:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Please check the form: name, and phone or email."
        ) from None
    phone, email = normalize_phone(sub.phone), normalize_email(sub.email)
    if email and "@" not in email:
        email = None
    if not phone and not email:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Please give a phone number or email.")

    now = datetime.now(UTC)
    async with db.transaction(tenant_id=tenant_id, form_key=key) as session:
        lead, dedupe = await create_lead(
            session,
            tenant_id,
            LeadFields(
                company_name=sub.company or sub.name,
                source=SOURCE,
                contact_name=sub.name,
                phone=sub.phone if phone else None,
                email=email,
                city=sub.city,
                pin_code=sub.pin_code,
                notes=f"Website enquiry: {sub.message or ''}".strip(),
            ),
        )
        if dedupe.is_duplicate:
            # Keep what the visitor typed on the existing lead's timeline, so nothing is lost.
            given = ", ".join(x for x in (sub.name, sub.phone, sub.email) if x)
            session.add(
                Activity(
                    tenant_id=tenant_id,
                    lead_id=lead.id,
                    activity_type="note",
                    summary=(f"New website enquiry from {given}: {sub.message or '(no message)'}")[
                        :4000
                    ],
                )
            )
        # Consent only for a contact detail the visitor typed AND the lead holds. A match by
        # company+city or email must never grant consent for another number (finding 1).
        owns = {
            "whatsapp": bool(phone) and lead.phone_normalized == phone,
            "email": bool(email) and (lead.email or "").lower() == email,
        }
        for channel, ticked in (("whatsapp", sub.consent_whatsapp), ("email", sub.consent_email)):
            if ticked == "yes" and owns[channel]:
                session.add(
                    ConsentRecord(
                        tenant_id=tenant_id,
                        lead_id=lead.id,
                        channel=channel,
                        purpose="Replies to the visitor's website enquiry",
                        status="granted",
                        evidence_source=SOURCE,
                        evidence_reference=f"form {form_id}",
                        captured_at=now,
                    )
                )
        # Atomic in SQL, so parallel submissions are all counted (finding 5).
        await session.execute(
            update(EnquiryForm)
            .where(EnquiryForm.id == form_id)
            .values(submissions=EnquiryForm.submissions + 1)
        )
    if thanks:
        return RedirectResponse(thanks, status_code=status.HTTP_303_SEE_OTHER)
    return thanks_page
