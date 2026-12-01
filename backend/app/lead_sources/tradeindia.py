"""TradeIndia "My Inquiry API" (official, for TradeIndia sellers).

The seller copies User ID, Profile ID and Key from TradeIndia: Dashboard > Inquiries &
Contacts > My Inquiry API. TradeIndia does not publish full public docs; the field names
below follow the integration guides of CRM vendors that use this API. Mark as
"limited" until it has been tested once against a real TradeIndia account: unknown
field names are tolerated, and a record without a name or id is skipped, not guessed.
"""

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.lead_sources.base import FetchResult, ProviderError, build_lead

IST = ZoneInfo("Asia/Kolkata")
MAX_WINDOW = timedelta(days=7)


def window(last_end: datetime | None, now: datetime) -> tuple[datetime, datetime]:
    # Day-granular API: re-read from the previous end date; duplicates are removed by id.
    start = last_end if last_end else now - timedelta(days=1)
    return max(start, now - MAX_WINDOW), now


def _first(record: dict[str, Any], *names: str) -> Any:
    for name in names:
        if record.get(name):
            return record[name]
    return None


def _lead(record: dict[str, Any]):  # type: ignore[no-untyped-def]
    subject = _first(record, "subject", "product_name") or ""
    message = _first(record, "message", "inquiry_message") or ""
    return build_lead(
        source="tradeindia",
        source_reference=_first(record, "rfi_id", "inquiry_id", "id"),
        company_name=_first(record, "sender_co", "sender_company", "company_name", "sender_name"),
        contact_name=_first(record, "sender_name", "name"),
        phone=_first(record, "sender_mobile", "mobile", "sender_phone"),
        email=_first(record, "sender_email", "email"),
        city=_first(record, "sender_city", "city"),
        state=_first(record, "sender_state", "state"),
        pin_code=_first(record, "sender_pincode", "pincode"),
        notes=f"TradeIndia enquiry: {subject}. {message}".strip(),
    )


async def fetch(
    client: httpx.AsyncClient,
    url: str,
    credentials: dict[str, str],
    start: datetime,
    end: datetime,
) -> FetchResult:
    params = {
        "userid": credentials["user_id"],
        "profile_id": credentials["profile_id"],
        "key": credentials["api_key"],
        "from_date": start.astimezone(IST).strftime("%Y-%m-%d"),
        "to_date": end.astimezone(IST).strftime("%Y-%m-%d"),
    }
    try:
        response = await client.get(url, params=params)
    except httpx.HTTPError:
        raise ProviderError("temporary", "Could not reach TradeIndia") from None
    if response.status_code in (401, 403):
        raise ProviderError("auth", "TradeIndia rejected the User ID, Profile ID or Key")
    if response.status_code == 429:
        raise ProviderError("rate_limited", "TradeIndia rate limit reached")
    if response.status_code >= 400:
        raise ProviderError("temporary", f"TradeIndia returned HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError:
        raise ProviderError("bad_response", "TradeIndia returned a non-JSON response") from None
    if isinstance(body, dict) and ("error" in body or "Error" in body):
        raise ProviderError("auth", str(body.get("error") or body.get("Error"))[:300])
    records = body if isinstance(body, list) else (body.get("data") or [])
    if not isinstance(records, list):
        raise ProviderError("bad_response", "TradeIndia response is not a list")
    leads, skipped = [], 0
    for record in records:
        lead = _lead(record) if isinstance(record, dict) else None
        if lead is None:
            skipped += 1
        else:
            leads.append(lead)
    return FetchResult(leads, skipped)
