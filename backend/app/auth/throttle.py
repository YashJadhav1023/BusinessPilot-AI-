"""Login throttling, stored in PostgreSQL so it holds across API processes.

Two counters per attempt (keys are HMACs, so emails and IPs are not stored in clear):
- email + client IP: 5 failures in 15 minutes locks that pair for 15 minutes.
- email alone: 20 failures in 15 minutes locks the email for 15 minutes. This stops a
  spread-out guessing attack; the higher limit keeps one attacker from easily locking
  a real user out from a single address.
A successful login clears both counters.
"""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.db.models import LoginThrottle
from app.db.session import Database
from app.db.tenant_context import apply_context

WINDOW = timedelta(minutes=15)
LOCK = timedelta(minutes=15)


@dataclass(frozen=True)
class ThrottleKey:
    key_hash: str
    limit: int


def keys_for(settings: Settings, email: str, ip: str | None) -> list[ThrottleKey]:
    secret = settings.APP_SECRET_KEY.encode()
    email_n = email.strip().lower()

    def digest(value: str) -> str:
        return hmac.new(secret, value.encode(), hashlib.sha256).hexdigest()

    return [
        ThrottleKey(digest(f"pair:{email_n}|{ip or '-'}"), 5),
        ThrottleKey(digest(f"email:{email_n}"), 20),
    ]


async def seconds_locked(db: Database, keys: list[ThrottleKey]) -> int:
    now = datetime.now(UTC)
    longest = 0
    async with db.transaction() as session:
        for key in keys:
            await apply_context(session, throttle_key=key.key_hash)
            row = await session.get(LoginThrottle, key.key_hash)
            if row and row.locked_until and row.locked_until > now:
                longest = max(longest, int((row.locked_until - now).total_seconds()) + 1)
    return longest


async def record_failure(db: Database, keys: list[ThrottleKey]) -> None:
    now = datetime.now(UTC)
    async with db.transaction() as session:
        for key in keys:
            await apply_context(session, throttle_key=key.key_hash)
            row = await session.get(LoginThrottle, key.key_hash, with_for_update=True)
            if row is None:
                row = LoginThrottle(key_hash=key.key_hash, failures=0, window_start=now)
                session.add(row)
            if now - row.window_start > WINDOW:
                row.failures, row.window_start = 0, now
            row.failures += 1
            if row.failures >= key.limit:
                row.locked_until = now + LOCK
            await session.flush()


async def reset(db: Database, keys: list[ThrottleKey]) -> None:
    async with db.transaction() as session:
        for key in keys:
            await apply_context(session, throttle_key=key.key_hash)
            row = await session.get(LoginThrottle, key.key_hash)
            if row is not None:
                await session.delete(row)
                await session.flush()
