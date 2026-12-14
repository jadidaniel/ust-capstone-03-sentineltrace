"""HTTP client for the SentinelTrace API. The UI uses only this; it never imports the pipeline or a model.

Tokens come from the API's mock OIDC issuer (``MOCK_OIDC_ENABLED=true``), one per (user, role).
"""

import os
import time
from typing import Any

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DRAFT_TIMEOUT_S = 300.0  # pipeline run: Claude, or the slower Ollama fallback


class ApiError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


class ApiClient:
    def __init__(self, base_url: str | None = None, http: httpx.Client | None = None) -> None:
        self.http = http or httpx.Client(
            base_url=base_url or os.getenv("API_BASE_URL", DEFAULT_BASE_URL), timeout=DRAFT_TIMEOUT_S
        )
        self._tokens: dict[tuple[str, str], tuple[str, float]] = {}

    def _token(self, user: str, role: str) -> str:
        cached = self._tokens.get((user, role))
        if cached and cached[1] > time.time() + 30:
            return cached[0]
        response = self.http.post("/auth/mock-token", json={"user_id": user, "role": role})
        self._raise(response)
        body = response.json()
        self._tokens[(user, role)] = (body["access_token"], time.time() + body["expires_in"])
        return body["access_token"]

    @staticmethod
    def _raise(response: httpx.Response) -> None:
        if response.status_code >= 400:
            try:
                detail = str(response.json().get("detail", ""))
            except ValueError:
                detail = ""
            raise ApiError(response.status_code, detail or f"HTTP {response.status_code}")

    def _call(self, method: str, path: str, user: str, role: str, **kwargs: Any) -> Any:
        headers = {"Authorization": f"Bearer {self._token(user, role)}"}
        response = self.http.request(method, path, headers=headers, **kwargs)
        self._raise(response)
        return response.json()

    # ledger views
    def findings(self, user: str, role: str = "analyst") -> list[dict]:
        return self._call("GET", "/findings", user, role)

    def screening(self, user: str, role: str = "analyst") -> list[dict]:
        return self._call("GET", "/screening", user, role)

    def transactions(self, user: str, role: str = "analyst") -> list[dict]:
        return self._call("GET", "/transactions", user, role)

    def guardrails(self, user: str, role: str = "analyst") -> dict:
        """Guardrail status: the P01-P24 control table, startup checks and runtime settings."""
        return self._call("GET", "/guardrails", user, role)

    # cases
    def create_case(self, account_id: str, analyst_id: str) -> dict:
        return self._call("POST", "/cases", analyst_id, "analyst", json={"account_id": account_id})

    def list_cases(self, user: str, role: str) -> list[dict]:
        return self._call("GET", "/cases", user, role)

    def edit(self, case_id: str, officer_id: str, narrative: str) -> dict:
        return self._call("POST", f"/cases/{case_id}/edit", officer_id, "officer", json={"narrative": narrative})

    def approve(self, case_id: str, officer_id: str) -> dict:
        return self._call("POST", f"/cases/{case_id}/approve", officer_id, "officer")

    def reject(self, case_id: str, officer_id: str) -> dict:
        return self._call("POST", f"/cases/{case_id}/reject", officer_id, "officer")

    def file(self, case_id: str, officer_id: str) -> dict:
        return self._call("POST", f"/cases/{case_id}/file", officer_id, "officer")

    def erase(self, case_id: str, officer_id: str) -> dict:
        return self._call("DELETE", f"/cases/{case_id}", officer_id, "officer")

    def export(self, case_id: str, officer_id: str) -> str:
        return self._call("GET", f"/cases/{case_id}/export", officer_id, "officer")["text"]

    def audit(self, case_id: str, user: str, role: str) -> list[dict]:
        """Audit events for a case: action, actor_id, timestamp, status."""
        return self._call("GET", f"/cases/{case_id}/audit", user, role)

    # customer onboarding (KYC)
    def onboarding_screen(self, user: str, fields: dict[str, str], photo: tuple[str, bytes, str] | None = None) -> dict:
        token = self._token(user, "analyst")
        files = {"photo": photo} if photo else None
        response = self.http.post(
            "/onboarding/screen", data=fields, files=files, headers={"Authorization": f"Bearer {token}"}
        )
        self._raise(response)
        return response.json()

    def onboarding_list(self, user: str, role: str) -> list[dict]:
        return self._call("GET", "/onboarding", user, role)

    def onboarding_decide(self, kyc_id: str, officer_id: str, decision: str) -> dict:
        return self._call("POST", f"/onboarding/{kyc_id}/decision", officer_id, "officer", json={"decision": decision})

    def onboarding_erase(self, kyc_id: str, officer_id: str) -> dict:
        return self._call("DELETE", f"/onboarding/{kyc_id}", officer_id, "officer")
