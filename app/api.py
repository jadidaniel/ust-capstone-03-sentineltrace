"""FastAPI service for the investigator UI (FR-06, FR-08; guardrails #1, #11, #14).

The API only wraps existing code: ``InvestigationPipeline`` drafts, ``SARAssistant`` reviews.
It never calls a model itself (all LLM calls stay in ``app/llm_router.py``).

Auth: ``Authorization: Bearer <JWT>`` signed HS256 with ``API_TOKEN_SECRET``. Claims: ``sub`` (user id),
``role`` (``analyst`` or ``officer``), ``exp``. ``POST /auth/login`` (user name and password against hashed
demo accounts, role decided here from ``COMPLIANCE_OFFICERS``) and ``POST /auth/mock-token`` (tests only) are
stand-ins for an OIDC issuer and exist only when ``MOCK_OIDC_ENABLED=true``.

"Filing" records the case as filed internally. It never submits anything to a regulator and never
touches an account (CLAUDE.md: no auto-filing, no freezes).

v1.1 hardening: per-user account assignment (P09, ``ACCOUNT_ASSIGNMENTS_FILE``), a per-user rate limit on
``POST /cases`` and ``POST /onboarding/screen`` (P02, ``API_RATE_LIMIT_PER_MIN``), security headers on every
response, and ``GET /guardrails`` (control registry and startup status, no secrets).

Run:  uvicorn app.api:create_app --factory --host 0.0.0.0 --port 8000
"""

import os
import threading
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

import jwt
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi import Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.agents import InvestigationPipeline
from app.agents.pipeline import PipelineResult
from app.aml_engine import DATA_DIR, AMLReport, analyze
from app.guardrails.startup import run_startup_checks
from app.audit import audit_span, case_trail, configure_from_env
from app.demo_users import DemoUsers
from app.guardrails.l3_rag import AccountAssignments
from app.guardrails.review_text import check_review_text
from app.guardrails.middleware import GatewayState, GuardrailViolation, RateLimiter
from app.guardrails.prd_registry import PRD_CONTROLS
from app.guardrails import prompt_guard
from app.kyc_cnn import CnnFaceScreener, FaceEmbedder, TorchFaceEmbedder, combine_image_results
from app.kyc_image import screen_face
from app.countries import countries_by_name
from app.kyc_screening import (
    DOC_RULES,
    DOCUMENT_TYPES,
    ID_VERIFICATION,
    KYC_STATUSES,
    KycInputError,
    load_watchlist,
    screen_profile,
    sanitize_photo,
    validate_intake,
    MAX_PHOTO_BYTES,
)
from app.llm_router import LLMRouter
from app.sar_assistant import SARDraftIncomplete, SARError, SARPermissionError, SARStateError, safe_account_ref

MAX_DRAFT_FAILURES = 50

ROLES = ("analyst", "officer")
TOKEN_TTL_S = 3600
MIN_SECRET_LEN = 32
ACCOUNT_PATTERN = r"^[A-Za-z0-9_-]{1,32}$"
DEFAULT_RATE_LIMIT_PER_MIN = 10
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
USER_PATTERN = r"^[A-Za-z0-9_.@-]{1,64}$"


class User(BaseModel):
    user_id: str
    role: str


class CaseRequest(BaseModel):
    account_id: str = Field(pattern=ACCOUNT_PATTERN)


class EditRequest(BaseModel):
    narrative: str = Field(min_length=1, max_length=8000)


DECISION_REASON_MIN = 10
DECISION_REASON_MAX = 500


class DecisionRequest(BaseModel):
    decision: str = Field(pattern=r"^(clear|escalate)$")
    reason: str | None = None  # required; checked in the route so errors use the {"field", "reason"} format


class MockTokenRequest(BaseModel):
    user_id: str = Field(pattern=USER_PATTERN)
    role: str = Field(pattern=r"^(analyst|officer)$")


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)


LOGIN_ATTEMPTS_PER_MIN = 8


class CaseStore:
    """In-memory case records (no long-term memory in the MVP; erase just deletes the entry)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cases: dict[str, PipelineResult] = {}
        self._filed: dict[str, str] = {}  # case_id -> officer who filed it
        self._failures: dict[str, dict[str, Any]] = {}  # drafts that failed the 5W check (read-only, never approvable)

    def add(self, result: PipelineResult) -> None:
        with self._lock:
            self._cases[result.case_id] = result
            # A good draft replaces that analyst's earlier failures for the same account.
            for fid in [
                k for k, v in self._failures.items()
                if v["account_id"] == result.account_id and v["drafted_by"] == result.draft.drafted_by
            ]:
                del self._failures[fid]

    def add_failure(self, exc: SARDraftIncomplete) -> dict[str, Any]:
        record = {
            "case_id": exc.case_id,
            "account_id": exc.account_id,
            "drafted_by": exc.drafted_by,
            "provider": exc.provider,
            "reason": str(exc),
            "missing": list(exc.missing),
            "sections": dict(exc.sections),
            "text": exc.text[:4000],
            "status": "needs_revision",
            "requires_compliance_hitl": True,
        }
        with self._lock:
            self._failures[exc.case_id] = record
            while len(self._failures) > MAX_DRAFT_FAILURES:
                del self._failures[next(iter(self._failures))]
        return record

    def failures(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._failures.values())

    def dismiss_failure(self, case_id: str) -> bool:
        with self._lock:
            return self._failures.pop(case_id, None) is not None

    def get(self, case_id: str) -> PipelineResult | None:
        with self._lock:
            return self._cases.get(case_id)

    def all(self) -> list[PipelineResult]:
        with self._lock:
            return list(self._cases.values())

    def mark_filed(self, case_id: str, officer_id: str) -> bool:
        """Atomically record filing; False if it was already filed."""
        with self._lock:
            if case_id in self._filed:
                return False
            self._filed[case_id] = officer_id
            return True

    def filed_by(self, case_id: str) -> str | None:
        with self._lock:
            return self._filed.get(case_id)

    def erase(self, case_id: str) -> bool:
        with self._lock:
            self._filed.pop(case_id, None)
            return self._cases.pop(case_id, None) is not None


def issue_token(secret: str, user_id: str, role: str, ttl_s: int = TOKEN_TTL_S) -> str:
    return jwt.encode({"sub": user_id, "role": role, "exp": int(time.time()) + ttl_s}, secret, algorithm="HS256")


def _case_view(result: PipelineResult, store: CaseStore) -> dict[str, Any]:
    filed_by = store.filed_by(result.case_id)
    return {
        "case_id": result.case_id,
        "account_id": result.account_id,
        "elapsed_s": round(result.elapsed_s, 2),
        "filed": filed_by is not None,
        "filed_by": filed_by,
        "submitted_to_regulator": False,  # never automatic; out of scope (PRD)
        "payload": result.payload(),
    }


def mask_person_name(name: str) -> str:
    """'Priya Sample' -> 'P*** S***': enough for an analyst to tell rows apart, no usable name."""
    parts = [p for p in name.split() if p]
    return " ".join(p[0] + "***" for p in parts) or "***"


def create_app(
    *,
    secret: str | None = None,
    officers: frozenset[str] | None = None,
    pipeline: InvestigationPipeline | None = None,
    report: AMLReport | None = None,
    mock_issuer: bool | None = None,
    assignments: AccountAssignments | None = None,
    rate_limit_per_min: int | None = None,
    demo_users: DemoUsers | None = None,
    face_embedder: FaceEmbedder | None = None,
) -> FastAPI:
    secret = secret if secret is not None else os.getenv("API_TOKEN_SECRET", "")
    if len(secret) < MIN_SECRET_LEN:
        raise RuntimeError(f"API_TOKEN_SECRET must be set to at least {MIN_SECRET_LEN} characters")
    if officers is None:
        officers = frozenset(o.strip() for o in os.getenv("COMPLIANCE_OFFICERS", "").split(",") if o.strip())
    if mock_issuer is None:
        mock_issuer = os.getenv("MOCK_OIDC_ENABLED", "").lower() == "true"
    if assignments is None and os.getenv("ACCOUNT_ASSIGNMENTS_FILE", "").strip():
        assignments = AccountAssignments.from_json(os.environ["ACCOUNT_ASSIGNMENTS_FILE"].strip())
    if rate_limit_per_min is None:
        rate_limit_per_min = int(os.getenv("API_RATE_LIMIT_PER_MIN", "") or DEFAULT_RATE_LIMIT_PER_MIN)
    limiter = RateLimiter(rate_limit_per_min, 60.0, time.time)
    login_limiter = RateLimiter(LOGIN_ATTEMPTS_PER_MIN, 60.0, time.time)
    if pipeline is None:
        configure_from_env()  # audit spans to AUDIT_SPAN_FILE or OTLP
        pipeline = InvestigationPipeline(router=LLMRouter(), officers=officers, guard_state=GatewayState())

    app = FastAPI(title="SentinelTrace API", docs_url=None, redoc_url=None)
    app.state.startup_checks = run_startup_checks()  # P03 private endpoints, P15 MCP scan; STARTUP_GUARDS=enforce|warn
    store = CaseStore()
    ledger: dict[str, AMLReport] = {}

    def get_report() -> AMLReport:
        if report is not None:
            return report
        if "r" not in ledger:
            ledger["r"] = analyze()
        return ledger["r"]

    def current_user(request: Request) -> User:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, "missing bearer token", headers={"WWW-Authenticate": "Bearer"})
        try:
            claims = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub", "role"]})
        except jwt.PyJWTError:
            raise HTTPException(401, "invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
        if claims["role"] not in ROLES or not isinstance(claims["sub"], str):
            raise HTTPException(401, "invalid token claims", headers={"WWW-Authenticate": "Bearer"})
        return User(user_id=claims["sub"], role=claims["role"])

    Auth = Annotated[User, Depends(current_user)]

    def require_officer(user: Auth) -> User:
        if user.role != "officer":
            raise HTTPException(403, "Compliance Officer role required")
        return user

    Officer = Annotated[User, Depends(require_officer)]

    def allowed_accounts(user: User) -> frozenset[str] | None:
        """None means every account (officer, or no assignments configured); else deny by default."""
        if user.role == "officer" or assignments is None:
            return None
        return assignments.accounts_for(user.user_id)

    def only_allowed(user: User, rows: list[Any], key) -> list[Any]:
        allowed = allowed_accounts(user)
        return rows if allowed is None else [r for r in rows if key(r) in allowed]

    def rate_limited(user: Auth) -> None:
        if not limiter.allow(user.user_id):
            raise HTTPException(429, "rate limit exceeded", headers={"Retry-After": "60"})

    Limited = Annotated[None, Depends(rate_limited)]

    def visible_case(case_id: str, user: User) -> PipelineResult:
        """Analysts see only the cases they drafted; officers see all. Others look like 404."""
        result = store.get(case_id)
        if result is None or (user.role != "officer" and result.draft.drafted_by != user.user_id):
            raise HTTPException(404, "case not found")
        return result

    def unexpected_response(exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": f"internal error: {type(exc).__name__}"}, status_code=502)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception) -> JSONResponse:
        return unexpected_response(exc)

    @app.middleware("http")
    async def security_headers(request: Request, call_next) -> Response:
        try:
            response = await call_next(request)
        except Exception as exc:  # keep headers on errors too
            response = unexpected_response(exc)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    # ------------------------------------------------------------------ public
    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    if mock_issuer:
        users_db = demo_users if demo_users is not None else DemoUsers()

        @app.post("/auth/login")
        def login(body: LoginRequest, request: Request) -> dict[str, Any]:
            """Demo sign-in. The role comes from COMPLIANCE_OFFICERS, never from the caller."""
            source = request.client.host if request.client else "unknown"
            if not login_limiter.allow(f"{source}|{body.username.lower()}"):
                raise HTTPException(429, "too many sign-in attempts, wait a minute", headers={"Retry-After": "60"})
            found = users_db.authenticate(body.username, body.password)
            if found is None:
                raise HTTPException(401, "Incorrect user name or password")
            role = "officer" if found["username"] in officers else "analyst"
            return {
                "access_token": issue_token(secret, found["username"], role),
                "token_type": "bearer",
                "expires_in": TOKEN_TTL_S,
                "user_id": found["username"],
                "display_name": found["display_name"],
                "role": role,
            }

        @app.post("/auth/mock-token")
        def mock_token(body: MockTokenRequest) -> dict[str, Any]:
            """Mock OIDC issuer for the demo. Officer actions still need a listed officer id."""
            return {
                "access_token": issue_token(secret, body.user_id, body.role),
                "token_type": "bearer",
                "expires_in": TOKEN_TTL_S,
            }

    @app.get("/health/providers")
    def provider_health(user: Auth) -> dict[str, str]:
        """Claude and Ollama status words only (no model call, no secrets). ``unknown`` if the router cannot say."""
        router = getattr(getattr(pipeline, "drafter", None), "router", None)
        status = getattr(router, "status", None)
        try:
            result = status() if callable(status) else {}
        except Exception:
            result = {}
        return {k: str(result.get(k, "unknown")) for k in ("claude", "ollama")}

    # ------------------------------------------------------------------ ledger views
    @app.get("/findings")
    def findings(user: Auth) -> list[dict[str, Any]]:
        rows = only_allowed(user, get_report().findings, lambda f: f.account_id)
        return [{**asdict(f), "first_timestamp": f.first_timestamp, "last_timestamp": f.last_timestamp} for f in rows]

    @app.get("/screening")
    def screening(user: Auth) -> list[dict[str, Any]]:
        return [asdict(h) for h in only_allowed(user, get_report().screening_hits, lambda h: h.account_id)]

    @app.get("/transactions")
    def transactions(user: Auth) -> list[dict[str, Any]]:
        return only_allowed(user, get_report().transactions, lambda t: t.get("account_id"))  # masked copies only

    # ------------------------------------------------------------------ cases
    @app.post("/cases", status_code=201)
    def create_case(body: CaseRequest, user: Auth, _limit: Limited) -> dict[str, Any]:
        allowed = allowed_accounts(user)
        if allowed is not None and body.account_id not in allowed:
            with audit_span(
                "access.denied", case_id="none", actor=user.user_id, control="P09", account_id=safe_account_ref(body.account_id)
            ):
                pass
            raise HTTPException(403, "account is not assigned to this user")
        try:
            result = pipeline.run(body.account_id, user.user_id)
        except SARDraftIncomplete as exc:
            store.add_failure(exc)  # keep it so the analyst can see what failed and regenerate
            raise HTTPException(400, str(exc))
        except SARError as exc:
            raise HTTPException(400, str(exc))
        store.add(result)
        return _case_view(result, store)

    @app.get("/draft-failures")
    def draft_failures(user: Auth) -> list[dict[str, Any]]:
        """Drafts that stayed incomplete after one re-ask. Analysts see their own; officers see all."""
        return [f for f in store.failures() if user.role == "officer" or f["drafted_by"] == user.user_id]

    @app.delete("/draft-failures/{case_id}")
    def dismiss_draft_failure(case_id: str, user: Auth) -> dict[str, str]:
        mine = next(
            (f for f in store.failures() if f["case_id"] == case_id and (user.role == "officer" or f["drafted_by"] == user.user_id)),
            None,
        )
        if mine is None or not store.dismiss_failure(case_id):
            raise HTTPException(404, "not found")
        return {"status": "dismissed", "case_id": case_id}

    @app.get("/cases")
    def list_cases(user: Auth) -> list[dict[str, Any]]:
        results = [
            r for r in store.all() if user.role == "officer" or r.draft.drafted_by == user.user_id
        ]
        return [_case_view(r, store) for r in results]

    @app.get("/cases/{case_id}")
    def get_case(case_id: str, user: Auth) -> dict[str, Any]:
        return _case_view(visible_case(case_id, user), store)

    def review(case_id: str, officer: User, action) -> dict[str, Any]:
        result = visible_case(case_id, officer)
        try:
            action(result)
        except SARPermissionError as exc:
            raise HTTPException(403, str(exc))
        except SARStateError as exc:
            raise HTTPException(409, str(exc))
        except SARError as exc:
            raise HTTPException(400, str(exc))
        return _case_view(result, store)

    @app.post("/cases/{case_id}/edit")
    def edit_case(case_id: str, body: EditRequest, officer: Officer) -> dict[str, Any]:
        return review(case_id, officer, lambda r: r.assistant.edit(r.draft, officer.user_id, body.narrative))

    @app.post("/cases/{case_id}/approve")
    def approve_case(case_id: str, officer: Officer) -> dict[str, Any]:
        return review(case_id, officer, lambda r: r.assistant.approve(r.draft, officer.user_id))

    @app.post("/cases/{case_id}/reject")
    def reject_case(case_id: str, officer: Officer) -> dict[str, Any]:
        return review(case_id, officer, lambda r: r.assistant.approve(r.draft, officer.user_id, decision=False))

    @app.post("/cases/{case_id}/file")
    def file_case(case_id: str, user: Auth) -> dict[str, Any]:
        """FR-06: 403 unless a Compliance Officer has approved the draft. Internal record only."""
        result = visible_case(case_id, user)
        if user.role != "officer" or user.user_id not in officers or result.draft.status != "approved":
            raise HTTPException(403, "filing requires Compliance Officer approval")
        with audit_span(
            "sar.file", case_id=result.case_id, actor=user.user_id, account_id=result.account_id
        ):
            if not store.mark_filed(case_id, user.user_id):
                raise HTTPException(409, "case is already filed")
        return _case_view(result, store)

    @app.delete("/cases/{case_id}")
    def erase_case(case_id: str, officer: Officer) -> dict[str, str]:
        """Erase route for case data (guardrail #11, DPDP/GDPR)."""
        with audit_span("case.erase", case_id=case_id, actor=officer.user_id):
            if not store.erase(case_id):
                raise HTTPException(404, "case not found")
        return {"status": "erased", "case_id": case_id}

    @app.get("/cases/{case_id}/audit")
    def case_audit(case_id: str, user: Auth) -> list[dict[str, str]]:
        """Audit trail for a case (FR-09): action, actor_id, timestamp, status. No narratives or PII."""
        visible_case(case_id, user)
        return case_trail(case_id)

    @app.get("/cases/{case_id}/export")
    def export_case(case_id: str, user: Auth) -> dict[str, str]:
        result = visible_case(case_id, user)
        try:
            text = result.assistant.export(result.draft)
        except SARError as exc:
            raise HTTPException(403, str(exc))
        return {"case_id": case_id, "text": text}

    # ------------------------------------------------------------------ customer onboarding (KYC)
    watchlist = load_watchlist()
    watch_photos = {e.entity_id: (DATA_DIR / e.photo_file).read_bytes() for e in watchlist}
    image_enabled = os.getenv("IMAGE_SCREENING_ENABLED", "").lower() == "true"
    image_engine = (os.getenv("IMAGE_ENGINE") or "cnn").strip().lower()  # cnn (default) | llm | both
    if image_engine not in ("cnn", "llm", "both"):
        raise RuntimeError("IMAGE_ENGINE must be cnn, llm or both")
    face_screener = CnnFaceScreener(face_embedder or TorchFaceEmbedder(), watchlist, watch_photos)  # loads lazily
    onboarding: dict[str, dict[str, Any]] = {}
    onboarding_lock = threading.Lock()

    def onboard_view(rec: dict[str, Any]) -> dict[str, Any]:
        intake = rec["intake"]
        return {
            "id": rec["id"],
            "owner": rec["owner"],
            "created": rec.get("created", ""),
            "customer": {
                "full_name": intake.full_name,
                "mobile": intake.mobile_masked,  # masked at intake; the raw number is never kept
                "address": intake.address,
                "country": intake.country,
                "document_type": intake.document_type,
                "issuing_country": intake.issuing_country,
                "document_expiry": intake.document_expiry,
                "kyc_status": intake.kyc_status,
                "id_verification": intake.id_verification,  # analyst attestation only; never an ID number
            },
            "result": rec["result"].as_dict(),
            "photo_stored": rec["photo"] is not None,
            "decision": rec["decision"],
        }

    def onboard_summary(rec: dict[str, Any]) -> dict[str, Any]:
        result = rec["result"]
        decided = rec["decision"]["decision"] if rec["decision"] else "pending"
        return {
            "id": rec["id"],
            "created": rec["created"],
            "customer": mask_person_name(rec["intake"].full_name),
            "alert": bool(result.alert),
            "attributes": {a.attribute: a.status for a in result.attributes},
            "decision": decided,
        }

    def visible_onboarding(kyc_id: str, user: User) -> dict[str, Any]:
        with onboarding_lock:
            rec = onboarding.get(kyc_id)
        if rec is None or (user.role != "officer" and rec["owner"] != user.user_id):
            raise HTTPException(404, "onboarding record not found")
        return rec

    meta = {
        "countries": countries_by_name(),
        "document_types": list(DOCUMENT_TYPES),
        "doc_rules": {t: dict(DOC_RULES[t]) for t in DOCUMENT_TYPES},
        "id_verification": list(ID_VERIFICATION),
        "kyc_statuses": list(KYC_STATUSES),
    }

    @app.get("/onboarding/meta")
    def onboarding_meta(_: Auth) -> dict[str, Any]:
        """Static lists for the onboarding form: countries, document types and rules, allowed values."""
        return meta

    @app.get("/onboarding/watchlist-photo/{entity_id}")
    def watchlist_photo(entity_id: str, _: Auth) -> Response:
        """Reference photo of one watchlist entity, for the reviewer's side-by-side view.

        The id is looked up in the loaded watchlist only (never used as a path), so anything else is a 404.
        """
        photo = watch_photos.get(entity_id)
        if photo is None:
            raise HTTPException(404, "watchlist photo not found")
        return Response(photo, media_type="image/png", headers={"Cache-Control": "private, no-store"})

    @app.post("/onboarding/screen", status_code=201)
    def onboarding_screen(
        user: Auth,
        _limit: Limited,
        full_name: str = Form(""),
        mobile: str = Form(""),
        address: str = Form(""),
        country: str = Form(""),
        document_type: str = Form("other"),
        issuing_country: str = Form(""),
        document_expiry: str = Form(""),
        kyc_status: str = Form("pending"),
        id_verification: str = Form("not_checked"),
        photo: UploadFile | None = File(None),
    ) -> dict[str, Any]:
        """Screen one customer profile. Each attribute is screened independently; any alert needs a human.

        Invalid input returns 422 with ``detail`` as a list of ``{"field", "reason"}`` covering every failing
        field (the photo included). Reasons never echo the submitted value.
        """
        errors: dict[str, str] = {}
        intake = None
        try:
            intake = validate_intake(
                {
                    "full_name": full_name, "mobile": mobile, "address": address, "country": country,
                    "document_type": document_type, "issuing_country": issuing_country,
                    "document_expiry": document_expiry, "kyc_status": kyc_status,
                    "id_verification": id_verification,
                }
            )
        except KycInputError as exc:
            errors.update(exc.fields)
        photo_bytes = None
        if photo is not None and photo.filename:
            try:
                photo_bytes = sanitize_photo(photo.file.read(MAX_PHOTO_BYTES + 1))
            except KycInputError as exc:
                errors.update(exc.fields)
        if errors or intake is None:
            with audit_span(
                "kyc.rejected", case_id="kyc-input", actor=user.user_id,
                fields=",".join(errors), field_count=len(errors),  # field names and a count only
            ):
                pass
            raise HTTPException(422, KycInputError(errors).as_detail())

        kyc_id = f"kyc-{uuid.uuid4().hex[:12]}"
        image = None
        if photo_bytes is not None and image_enabled:
            cnn_result = llm_result = None
            if image_engine in ("cnn", "both"):
                cnn_result = face_screener.screen(sanitize_photo(photo_bytes))
            if image_engine in ("llm", "both"):  # vision-LLM check goes through the router and the guardrails
                image_router = getattr(pipeline.drafter, "router", None) or LLMRouter()
                llm_result = screen_face(
                    photo_bytes, watchlist, watch_photos, image_router, actor=user.user_id, case_id=kyc_id
                )
            image = combine_image_results(cnn_result, llm_result) if cnn_result and llm_result else (cnn_result or llm_result)
        result = screen_profile(intake, watchlist, image=image)

        hit_count = sum(len(a.matches) for a in result.attributes)
        with audit_span("kyc.screen", case_id=kyc_id, actor=user.user_id, alert=result.alert, hit_count=hit_count):
            rec = {
                "id": kyc_id,
                "owner": user.user_id,
                "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "intake": intake,
                "photo": photo_bytes,
                "result": result,
                "decision": None,
            }
            with onboarding_lock:
                onboarding[kyc_id] = rec
        return onboard_view(rec)

    @app.get("/onboarding")
    def list_onboarding(
        user: Auth,
        alert: bool | None = Query(None),
        decision: Literal["pending", "clear", "escalate"] | None = Query(None),
    ) -> dict[str, Any]:
        """Summaries of the onboarding records this user may see (officers: all; analysts: their own).

        Only a masked name, per-attribute statuses and the decision state are returned; open one record with
        ``GET /onboarding/{id}``. ``pending_review`` counts visible alerts with no officer decision yet and
        ignores the filters.
        """
        with onboarding_lock:
            recs = [r for r in onboarding.values() if user.role == "officer" or r["owner"] == user.user_id]
        rows = [onboard_summary(r) for r in recs]
        rows.sort(key=lambda row: row["created"], reverse=True)
        pending = sum(1 for row in rows if row["alert"] and row["decision"] == "pending")
        items = [
            row for row in rows
            if (alert is None or row["alert"] is alert) and (decision is None or row["decision"] == decision)
        ]
        return {"items": items, "total": len(rows), "pending_review": pending}

    @app.get("/onboarding/{kyc_id}")
    def get_onboarding(kyc_id: str, user: Auth) -> dict[str, Any]:
        return onboard_view(visible_onboarding(kyc_id, user))

    @app.post("/onboarding/{kyc_id}/decision")
    def decide_onboarding(kyc_id: str, body: DecisionRequest, officer: Officer) -> dict[str, Any]:
        """Officer decision on an alert. ``clear`` or ``escalate``; neither accepts or rejects the customer."""
        rec = visible_onboarding(kyc_id, officer)
        reason = (body.reason or "").strip()
        if not reason:
            raise HTTPException(422, [{"field": "reason", "reason": "a reason is required"}])
        if not DECISION_REASON_MIN <= len(reason) <= DECISION_REASON_MAX:
            raise HTTPException(
                422,
                [{"field": "reason", "reason": f"must be {DECISION_REASON_MIN} to {DECISION_REASON_MAX} characters"}],
            )
        try:
            check_review_text(reason)  # injection, HTML, control characters, DLP, links: blocks, never masks
        except GuardrailViolation as exc:
            raise HTTPException(400, f"guardrail {exc.control_id}: {exc.reason}") from None
        # The span carries the decision, the officer and the reason length only, never the free text.
        with audit_span(
            "kyc.decision", case_id=kyc_id, actor=officer.user_id, decision=body.decision, reason_length=len(reason)
        ):
            with onboarding_lock:
                if rec["decision"] is not None:
                    raise HTTPException(409, "decision already recorded")
                rec["decision"] = {"decision": body.decision, "by": officer.user_id, "reason": reason}
        return onboard_view(rec)

    @app.delete("/onboarding/{kyc_id}")
    def erase_onboarding(kyc_id: str, officer: Officer) -> dict[str, str]:
        """Erase the profile and photo (guardrail #11, DPDP/GDPR)."""
        visible_onboarding(kyc_id, officer)
        with audit_span("kyc.erase", case_id=kyc_id, actor=officer.user_id):
            with onboarding_lock:
                onboarding.pop(kyc_id, None)
        return {"status": "erased", "id": kyc_id}

    # ------------------------------------------------------------------ guardrail status (FR-13)
    @app.get("/guardrails")
    def guardrails(_: Auth) -> dict[str, Any]:
        controls = [
            {
                "id": c.cid,
                "layer": f"L{c.layer}",
                "name": c.name,
                "phase": c.phase,
                "per_request": bool(c.checks),
                "enforced_by": c.enforced_by or "per-request checks in the guardrail pipeline",
            }
            for c in PRD_CONTROLS
        ]
        return {
            "controls": controls,
            "startup": app.state.startup_checks.as_dict(),
            "account_assignment": "configured" if assignments is not None else "not configured (all accounts visible)",
            "rate_limit_per_min": rate_limit_per_min,
            "image_screening_enabled": image_enabled,
            "image_engine": image_engine,
            "prompt_guard": "active" if prompt_guard.available() else "fallback (regex rules only)",
        }

    return app
