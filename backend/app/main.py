"""Application factory (TECH_SPEC section 2).

Run with: ``uvicorn app.main:create_app --factory``

S0.1 has no business routes. Only the platform probes are served here, and both
are public: they take no token and return no data.
"""

from typing import Final, Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.errors import register_problem_handlers
from app.core.security_headers import SecurityHeadersMiddleware
from app.core.settings import Settings

API_PREFIX: Final[str] = "/api/v1"


class StatusResponse(BaseModel):
    status: Literal["ok", "unavailable"]


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application.

    Raises SettingsError if the configuration is invalid, so the service refuses to start.
    """
    resolved = settings if settings is not None else Settings()

    # Docs UI is off: its scripts would be blocked by the strict CSP.
    app = FastAPI(
        title="SentinelTrace API",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
    )
    app.state.settings = resolved
    app.add_middleware(SecurityHeadersMiddleware)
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

    return app
