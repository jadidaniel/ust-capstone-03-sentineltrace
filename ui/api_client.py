"""Thin HTTP client the Streamlit UI uses to talk to the backend.

The UI never imports backend code or calls a model directly: everything goes
through these methods, which return the shapes in contract/schemas.py.
"""

from __future__ import annotations

import os

import httpx

from contract.schemas import (
    AuditEvent,
    CaseDetail,
    CaseSummary,
    DecisionRequest,
    FilingReceipt,
    Health,
    SARDraft,
    SARSections,
)

# 127.0.0.1, not localhost: on Windows "localhost" adds ~2 s per request (IPv6 tried first).
DEFAULT_API_URL = "http://127.0.0.1:8001"
TIMEOUT_S = 200.0  # investigation may take up to the 3-minute target

# Mock OIDC users: label -> (token, role). The real login replaces this list.
MOCK_USERS: dict[str, tuple[str, str]] = {
    "analyst-1 (Investigator, ACC-9042)": ("mock-investigator-1", "investigator"),
    "analyst-2 (Investigator, ACC-1177)": ("mock-investigator-2", "investigator"),
    "officer-1 (Compliance Officer)": ("mock-officer-1", "compliance_officer"),
}


class ApiError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


def make_client() -> httpx.Client:
    """Build the HTTP client. Tests replace this to talk to the mock in-process."""
    return httpx.Client(base_url=os.getenv("API_URL", DEFAULT_API_URL), timeout=TIMEOUT_S)


class ApiClient:
    def __init__(self, token: str, http: httpx.Client | None = None) -> None:
        self._http = http or make_client()
        self._headers = {"Authorization": f"Bearer {token}"}

    def _call(self, method: str, path: str, **kwargs) -> object:
        try:
            r = self._http.request(method, path, headers=self._headers, **kwargs)
        except httpx.HTTPError as exc:
            raise ApiError(0, f"backend unreachable ({type(exc).__name__})") from exc
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            raise ApiError(r.status_code, str(detail))
        return r.json()

    def health(self) -> Health:
        return Health.model_validate(self._call("GET", "/health"))

    def cases(self) -> list[CaseSummary]:
        return [CaseSummary.model_validate(c) for c in self._call("GET", "/cases")]

    def case(self, case_id: str) -> CaseDetail:
        return CaseDetail.model_validate(self._call("GET", f"/cases/{case_id}"))

    def investigate(self, case_id: str, simulate_outage: bool = False) -> SARDraft:
        params = {"simulate_outage": "true"} if simulate_outage else None
        return SARDraft.model_validate(self._call("POST", f"/cases/{case_id}/investigate", params=params))

    def decide(
        self, case_id: str, action: str, sections: SARSections | None = None, comment: str | None = None
    ) -> SARDraft:
        body = DecisionRequest(action=action, sections=sections, comment=comment or None)
        return SARDraft.model_validate(
            self._call("POST", f"/cases/{case_id}/decision", json=body.model_dump(mode="json"))
        )

    def file(self, case_id: str) -> FilingReceipt:
        return FilingReceipt.model_validate(self._call("POST", f"/cases/{case_id}/file"))

    def audit(self, case_id: str) -> list[AuditEvent]:
        return [AuditEvent.model_validate(e) for e in self._call("GET", f"/cases/{case_id}/audit")]
