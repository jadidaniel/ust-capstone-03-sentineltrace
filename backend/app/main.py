"""Application factory (TECH_SPEC section 2).

Run with: ``uvicorn app.main:create_app --factory``

S0.1 has no business routes. Only the platform probes are served here, and both
are public: they take no token and return no data.

Telemetry (TECH_SPEC section 10) is configured here: JSON logs, OpenTelemetry
providers, and the HTTP timing middleware. Telemetry is flushed on shutdown.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final, Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.composition import Composed, compose, shutdown
from app.core.errors import register_problem_handlers
from app.core.http_metrics import HttpMetricsMiddleware
from app.core.json_logging import configure_json_logging
from app.core.security_headers import SecurityHeadersMiddleware
from app.core.settings import Settings
from app.core.telemetry import Telemetry, activate_telemetry, configure_telemetry
from app.modules.detection.api import include_detection
from app.modules.identity.api import include_identity
from app.modules.ingestion.api import router as ingestion_router
from app.modules.kyc.api import router as kyc_router
from app.modules.sar.api import include_sar

API_PREFIX: Final[str] = "/api/v1"


class StatusResponse(BaseModel):
    status: Literal["ok", "unavailable"]


def create_app(settings: Settings | None = None, *, telemetry: Telemetry | None = None) -> FastAPI:
    """Build the application.

    ``telemetry`` lets a caller (tests) supply a configuration built with in-memory
    exporters. When omitted, the configuration is built from ``settings``.

    Raises SettingsError if the configuration is invalid, so the service refuses to start.
    """
    resolved = settings if settings is not None else Settings()
    configure_json_logging()
    if telemetry is None:
        active = configure_telemetry(resolved)
    else:
        active = telemetry
        activate_telemetry(active)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        composed: Composed | None = getattr(_app.state, "composed", None)
        if composed is not None:
            shutdown(composed)
        active.shutdown()

    # Docs UI is off: its scripts would be blocked by the strict CSP.
    app = FastAPI(
        title="SentinelTrace API",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.telemetry = active
    app.add_middleware(SecurityHeadersMiddleware)
    # Added last, so it is the outermost middleware and times the whole request.
    app.add_middleware(HttpMetricsMiddleware, instruments=active.instruments)
    register_problem_handlers(app)

    @app.get("/healthz", response_model=StatusResponse, tags=["platform"])
    def healthz() -> StatusResponse:
        """Liveness: the process is up. No auth, no data."""
        return StatusResponse(status="ok")

    @app.get("/readyz", response_model=StatusResponse, tags=["platform"])
    def readyz(request: Request) -> JSONResponse:
        """Readiness: reports ok when settings are loaded. No auth, no data."""
        loaded = isinstance(getattr(request.app.state, "settings", None), Settings)
        return JSONResponse(
            content={"status": "ok" if loaded else "unavailable"},
            status_code=200 if loaded else 503,
        )

    app.include_router(kyc_router, prefix=f"{API_PREFIX}/kyc")
    app.include_router(ingestion_router, prefix=API_PREFIX)
    include_sar(app, API_PREFIX)
    include_detection(app, API_PREFIX)
    include_identity(app, API_PREFIX)

    # With no database configured the module routes stay unwired and answer 503.
    if resolved.database_url is not None:
        compose(app, resolved)

    return app
