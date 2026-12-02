"""Bind each Google connect request to the browser that started it.

Revision ID: 0009_oauth_browser_binding
Revises: 0008_calendar
Create Date: 2026-12-02

The callback must present an HttpOnly cookie set when the flow started; its HMAC is
stored here. Without it, an attacker could send their own connect link to a victim and
receive the victim's calendar tokens in the attacker's workspace (review finding).
"""

from alembic import op

revision = "0009_oauth_browser_binding"
down_revision = "0008_calendar"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing rows expire within 10 minutes; an empty hash never matches.
    op.execute("ALTER TABLE oauth_states ADD COLUMN browser_binding_hash TEXT NOT NULL DEFAULT ''")


def downgrade() -> None:
    op.execute("ALTER TABLE oauth_states DROP COLUMN browser_binding_hash")
