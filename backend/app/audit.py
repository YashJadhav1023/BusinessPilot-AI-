"""Append-only audit trail. Write the audit row in the same transaction as the change."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.identity import Identity
from app.db.models import AuditLog


async def record(
    session: AsyncSession,
    identity: Identity,
    action: str,
    *,
    resource_type: str | None = None,
    resource_id: uuid.UUID | str | None = None,
    result: str = "success",
    metadata: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            tenant_id=identity.tenant_id,
            actor_user_id=identity.user_id,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id else None,
            result=result,
            metadata_=metadata or {},
        )
    )
