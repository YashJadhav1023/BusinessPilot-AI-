"""Engine and transaction helpers. Every transaction sets its RLS context first."""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.db.tenant_context import apply_context

if TYPE_CHECKING:
    from app.auth.identity import Identity


class Database:
    def __init__(self, url: str, *, null_pool: bool = False) -> None:
        kwargs: dict[str, object] = {"pool_pre_ping": True}
        if null_pool:
            kwargs = {"poolclass": NullPool}
        self.engine: AsyncEngine = create_async_engine(url, **kwargs)
        self._sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction(
        self,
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
    ) -> AsyncIterator[AsyncSession]:
        """Open one transaction with SET LOCAL RLS context; commit on success."""
        async with self._sessions() as session, session.begin():
            await apply_context(
                session,
                tenant_id=tenant_id,
                user_id=user_id,
                lookup_email=lookup_email,
                refresh_token_hash=refresh_token_hash,
                service=service,
                invite_token_hash=invite_token_hash,
                throttle_key=throttle_key,
                form_key=form_key,
                oauth_state_hash=oauth_state_hash,
            )
            yield session

    def for_identity(self, identity: "Identity") -> AbstractAsyncContextManager[AsyncSession]:
        """Transaction scoped to the caller's verified tenant and user."""
        return self.transaction(tenant_id=identity.tenant_id, user_id=identity.user_id)

    async def dispose(self) -> None:
        await self.engine.dispose()
