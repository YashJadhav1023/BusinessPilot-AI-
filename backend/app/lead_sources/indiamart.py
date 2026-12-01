"""IndiaMART Lead Manager Pull API (official, for paid IndiaMART sellers).

Docs: https://help.indiamart.com/knowledge-base/lms-crm-integration-v2/
- GET {INDIAMART_API_URL}?glusr_crm_key=KEY&start_time=..&end_time=..
- Times are IST, format DD-MM-YYYYHH:MM:SS. Window at most 7 days.
- At most one call per 5 minutes per key (else CODE 429). A key unused for 7 days expires.
- Returns enquiries the seller received: direct (W), buy-leads (B), calls (P),
  catalog views (BIZ), WhatsApp (WA). UNIQUE_QUERY_ID identifies each one.

The key travels in the query string because that is IndiaMART's API design. It is never
logged: the httpx logger is silenced and errors are reported without the URL.
"""

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.lead_sources.base import FetchResult, ProviderError, build_lead

IST = ZoneInfo("Asia/Kolkata")
MAX_WINDOW = timedelta(days=7)
OVERLAP = timedelta(minutes=5)  # IndiaMART's recommended rolling overlap ("Strategy 2")

QUERY_TYPES = {
    "W": "Direct enquiry",
    "B": "Buy-lead",
    "P": "Phone call",
    "BIZ": "Catalog view",
    "WA": "WhatsApp enquiry",
}


def format_time(moment: datetime) -> str:
    return moment.astimezone(IST).strftime("%d-%m-%Y%H:%M:%S")


def window(last_end: datetime | None, now: datetime) -> tuple[datetime, datetime]:
    """Start 5 minutes before the previous end (or 24 h back on first run), never more
    than 7 days back. Duplicates from the overlap are removed by UNIQUE_QUERY_ID."""
    start = (last_end - OVERLAP) if last_end else now - timedelta(hours=24)
    return max(start, now - MAX_WINDOW + timedelta(minutes=1)), now


def _lead(record: dict[str, Any]):  # type: ignore[no-untyped-def]
    kind = QUERY_TYPES.get(str(record.get("QUERY_TYPE", "")), str(record.get("QUERY_TYPE", "")))
    product = record.get("QUERY_PRODUCT_NAME") or ""
    message = record.get("QUERY_MESSAGE") or ""
    notes = f"IndiaMART {kind}: {product}. {message}".strip()
    return build_lead(
        source="indiamart",
        source_reference=record.get("UNIQUE_QUERY_ID"),
        company_name=record.get("SENDER_COMPANY") or record.get("SENDER_NAME"),
        contact_name=record.get("SENDER_NAME"),
        phone=record.get("SENDER_MOBILE") or record.get("SENDER_PHONE"),
        email=record.get("SENDER_EMAIL"),
        city=record.get("SENDER_CITY"),
        state=record.get("SENDER_STATE"),
        pin_code=record.get("SENDER_PINCODE"),
        notes=notes,
    )


async def fetch(
    client: httpx.AsyncClient, url: str, crm_key: str, start: datetime, end: datetime
) -> FetchResult:
    params = {
        "glusr_crm_key": crm_key,
        "start_time": format_time(start),
        "end_time": format_time(end),
    }
    try:
        response = await client.get(url, params=params)
    except httpx.HTTPError:
        raise ProviderError("temporary", "Could not reach IndiaMART") from None
    if response.status_code >= 500:
        raise ProviderError("temporary", f"IndiaMART returned HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError:
        raise ProviderError("bad_response", "IndiaMART returned a non-JSON response") from None
    code = int(body.get("CODE", response.status_code) or 0)
    if code == 429:
        raise ProviderError("rate_limited", "IndiaMART allows one sync every 5 minutes")
    if code == 401:
        raise ProviderError("auth", str(body.get("MESSAGE") or "IndiaMART key rejected")[:300])
    if code not in (200, 204):
        raise ProviderError("bad_response", str(body.get("MESSAGE") or f"CODE {code}")[:300])
    records = body.get("RESPONSE") or []
    if not isinstance(records, list):
        raise ProviderError("bad_response", "IndiaMART RESPONSE is not a list")
    leads, skipped = [], 0
    for record in records:
        lead = _lead(record) if isinstance(record, dict) else None
        if lead is None:
            skipped += 1
        else:
            leads.append(lead)
    return FetchResult(leads, skipped)
