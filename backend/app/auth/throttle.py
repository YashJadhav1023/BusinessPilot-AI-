"""Login throttling, stored in PostgreSQL so it holds across API processes.

Each attempt is counted BEFORE the password is checked, with one atomic upsert per key
(review finding 2). Parallel requests therefore cannot all pass the check before any
failure is recorded. A successful login clears the counters.

Two keys per attempt (HMACs, so emails and IPs are not stored in clear):
- email + client IP: more than 5 attempts in 15 minutes locks that pair for 15 minutes.
- email alone: more than 20 attempts in 15 minutes locks the email for 15 minutes. This
  stops spread-out guessing; the higher limit makes it harder for one attacker to lock
  a real user out. (Known trade-off, documented in IMPLEMENTATION_STATUS.md.)
"""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from app.config import Settings
from app.db.session import Database
from app.db.tenant_context import apply_context

WINDOW = timedelta(minutes=15)
LOCK = timedelta(minutes=15)

# Count one attempt atomically; start a new window if the old one ended; lock when the
# count passes the limit. Returns the lock end (NULL when not locked).
# A row starts fresh when its window ended or its lock has run out.
_FRESH = (
    "(t.window_start < now() - make_interval(secs => :window) "
    "OR (t.locked_until IS NOT NULL AND t.locked_until <= now()))"
)
_COUNT = text(f"""
INSERT INTO login_throttle AS t (key_hash, failures, window_start, locked_until)
VALUES (:key, 1, now(), NULL)
ON CONFLICT (key_hash) DO UPDATE SET
  failures = CASE WHEN {_FRESH} THEN 1 ELSE t.failures + 1 END,
  window_start = CASE WHEN {_FRESH} THEN now() ELSE t.window_start END,
  locked_until = CASE
      WHEN t.locked_until > now() THEN t.locked_until
      WHEN (CASE WHEN {_FRESH} THEN 1 ELSE t.failures + 1 END) > :limit
           THEN now() + make_interval(secs => :lock)
      ELSE NULL END
RETURNING locked_until
""")  # noqa: S608 - _FRESH is a constant; all values are bound parameters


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


async def count_attempt(db: Database, keys: list[ThrottleKey]) -> int:
    """Record one attempt for every key. Returns seconds to wait (0 = may proceed)."""
    now = datetime.now(UTC)
    wait = 0
    async with db.transaction() as session:
        for key in keys:
            await apply_context(session, throttle_key=key.key_hash)
            locked_until = await session.scalar(
                _COUNT,
                {
                    "key": key.key_hash,
                    "limit": key.limit,
                    "window": WINDOW.total_seconds(),
                    "lock": LOCK.total_seconds(),
                },
            )
            if locked_until and locked_until > now:
                wait = max(wait, int((locked_until - now).total_seconds()) + 1)
    return wait


async def reset(db: Database, keys: list[ThrottleKey]) -> None:
    async with db.transaction() as session:
        for key in keys:
            await apply_context(session, throttle_key=key.key_hash)
            await session.execute(
                text("DELETE FROM login_throttle WHERE key_hash = :key"), {"key": key.key_hash}
            )
