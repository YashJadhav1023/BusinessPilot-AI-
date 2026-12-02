"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.ai.providers import build_provider
from app.ai.routes import router as ai_router
from app.auth.routes import router as auth_router
from app.calendar.routes import router as calendar_router
from app.config import Settings, get_settings
from app.crm.compliance import router as compliance_router
from app.crm.customers import router as customers_router
from app.crm.products import router as products_router
from app.db.session import Database
from app.lead_sources.routes import router as integrations_router
from app.lead_sources.service import sync_all
from app.leads.enquiry_forms import router as enquiry_forms_router
from app.leads.routes import router as leads_router
from app.tenants.members import router as members_router
from app.tenants.routes import router as tenants_router

log = structlog.get_logger(__name__)


async def _local_lead_poller(app: FastAPI) -> None:
    """Development stand-in for Celery beat: sync connected lead sources periodically."""
    settings: Settings = app.state.settings
    while True:
        try:
            totals = await sync_all(
                app.state.db, settings, getattr(app.state, "lead_source_transport", None)
            )
            if totals["integrations"]:
                log.info("local_lead_poll", **totals)
        except Exception:
            log.exception("local_lead_poll_failed")
        await asyncio.sleep(settings.LEAD_SYNC_INTERVAL_SECONDS)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    # httpx logs full request URLs at INFO; IndiaMART puts the API key in the URL.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.db = Database(settings.DATABASE_URL)
        app.state.llm_provider = build_provider(settings)
        poller: asyncio.Task[None] | None = None
        if settings.LEAD_SYNC_LOCAL_POLLER and not settings.is_production:
            poller = asyncio.create_task(_local_lead_poller(app))
        yield
        if poller:
            poller.cancel()
        await app.state.db.dispose()

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-BP-CSRF"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        # Never return stack traces or internals to callers.
        log.exception("unhandled_error", path=request.url.path)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)

    @app.get("/health/live", tags=["health"])
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"])
    async def ready(request: Request) -> JSONResponse:
        checks: dict[str, str] = {}
        try:
            async with request.app.state.db.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception:
            checks["database"] = "error"
        if settings.REDIS_URL:
            try:
                from redis.asyncio import Redis

                client = Redis.from_url(settings.REDIS_URL, socket_timeout=2)
                try:
                    await client.ping()
                finally:
                    await client.aclose()
                checks["redis"] = "ok"
            except Exception:
                checks["redis"] = "error"
        else:
            checks["redis"] = "not_configured"
        healthy = all(v != "error" for v in checks.values())
        return JSONResponse(
            {"status": "ok" if healthy else "degraded", "checks": checks},
            status_code=200 if healthy else 503,
        )

    for router in (
        auth_router,
        tenants_router,
        products_router,
        customers_router,
        leads_router,
        compliance_router,
        integrations_router,
        members_router,
        ai_router,
        enquiry_forms_router,
        calendar_router,
    ):
        app.include_router(router)
    return app


# Run with: uvicorn app.main:create_app --factory  (settings are read at startup, not import)
