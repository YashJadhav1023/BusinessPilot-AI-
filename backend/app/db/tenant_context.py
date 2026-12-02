"""PostgreSQL row-level-security context.

The values are set with set_config(..., is_local => true), which is SET LOCAL:
they last only for the current transaction, so a pooled connection never
carries one tenant's context into another request.

Values always come from verified server-side identity, never from request input.
`service` names a narrow cross-tenant service path (see migration 0003); only
server code sets it. The *_hash / *_key values are server-computed HMACs that let
an unauthenticated flow (refresh, accept-invite, login throttle) see exactly one row.
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_SET = text(
    "SELECT set_config('app.tenant_id', :tenant_id, true),"
    " set_config('app.user_id', :user_id, true),"
    " set_config('app.lookup_email', :lookup_email, true),"
    " set_config('app.refresh_token_hash', :refresh_token_hash, true),"
    " set_config('app.service', :service, true),"
    " set_config('app.invite_token_hash', :invite_token_hash, true),"
    " set_config('app.throttle_key', :throttle_key, true),"
    " set_config('app.form_key', :form_key, true),"
    " set_config('app.oauth_state_hash', :oauth_state_hash, true)"
)


async def apply_context(
    session: AsyncSession,
    *,
    tenant_id: UUID | None = None,
    user_id: UUID | None = None,
    lookup_email: str | None = None,
    refresh_token_hash: str | None = None,
    service: str | None = None,
    invite_token_hash: str | None = None,
    throttle_key: str | None = None,
    form_key: str | None = None,
    oauth_state_hash: str | None = None,
) -> None:
    await session.execute(
        _SET,
        {
            "tenant_id": str(tenant_id) if tenant_id else "",
            "user_id": str(user_id) if user_id else "",
            "lookup_email": lookup_email or "",
            "refresh_token_hash": refresh_token_hash or "",
            "service": service or "",
            "invite_token_hash": invite_token_hash or "",
            "throttle_key": throttle_key or "",
            "form_key": form_key or "",
            "oauth_state_hash": oauth_state_hash or "",
        },
    )
