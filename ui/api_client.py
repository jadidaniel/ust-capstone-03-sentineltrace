"""HTTP client for the SentinelTrace API. The UI uses only this; it never imports the pipeline or a model.

One ApiClient belongs to one signed-in browser session. ``login`` posts the user name and password to the
API, which decides the role and returns a token; every later call sends that token. The UI never picks a role.
"""

import os
import re
from typing import Any

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DRAFT_TIMEOUT_S = 300.0  # pipeline run: Claude, or the slower Ollama fallback


class ApiError(Exception):
    """An HTTP error from the API. ``fields`` maps a form field to its reason when the API returns a 422
    ``detail`` list of ``{"field", "reason"}``; ``detail`` is always a readable string."""

    def __init__(self, status: int, detail: str, fields: dict[str, str] | None = None) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail
        self.fields: dict[str, str] = dict(fields or {})


def _field_errors(detail: Any) -> dict[str, str]:
    """``[{"field": "mobile", "reason": "..."}, ...]`` -> ``{"mobile": "..."}``; anything else -> ``{}``."""
    if not isinstance(detail, list):
        return {}
    fields: dict[str, str] = {}
    for item in detail:
        if isinstance(item, dict) and isinstance(item.get("field"), str) and isinstance(item.get("reason"), str):
            fields.setdefault(item["field"], item["reason"])
    return fields


class ApiClient:
    def __init__(self, base_url: str | None = None, http: httpx.Client | None = None) -> None:
        self.http = http or httpx.Client(
            base_url=base_url or os.getenv("API_BASE_URL", DEFAULT_BASE_URL), timeout=DRAFT_TIMEOUT_S
        )
        self.token: str | None = None
        self.user_id = ""
        self.display_name = ""
        self.role = ""

    # ---- session
    @property
    def signed_in(self) -> bool:
        return self.token is not None

    @property
    def is_officer(self) -> bool:
        return self.role == "officer"

    def login(self, username: str, password: str) -> None:
        response = self.http.post("/auth/login", json={"username": username, "password": password})
        self._raise(response)
        body = response.json()
        self.token, self.user_id, self.role = body["access_token"], body["user_id"], body["role"]
        self.display_name = body.get("display_name") or body["user_id"]

    def logout(self) -> None:
        self.token, self.user_id, self.display_name, self.role = None, "", "", ""

    @staticmethod
    def _raise(response: httpx.Response) -> None:
        if response.status_code >= 400:
            try:
                raw = response.json().get("detail", "")
            except (ValueError, AttributeError):
                raw = ""
            fields = _field_errors(raw)
            detail = "; ".join(f"{k}: {v}" for k, v in fields.items()) if fields else str(raw or "")
            raise ApiError(response.status_code, detail or f"HTTP {response.status_code}", fields)

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        if not self.token:
            raise ApiError(401, "Not signed in")
        response = self.http.request(method, path, headers={"Authorization": f"Bearer {self.token}"}, **kwargs)
        self._raise(response)
        return response.json()

    # ledger views
    def findings(self) -> list[dict]:
        return self._call("GET", "/findings")

    def screening(self) -> list[dict]:
        return self._call("GET", "/screening")

    def transactions(self) -> list[dict]:
        return self._call("GET", "/transactions")

    # cases
    def create_case(self, account_id: str) -> dict:
        return self._call("POST", "/cases", json={"account_id": account_id})

    def list_cases(self) -> list[dict]:
        return self._call("GET", "/cases")

    def draft_failures(self) -> list[dict]:
        """Drafts that stayed incomplete after the automatic re-ask (read-only, not approvable)."""
        return self._call("GET", "/draft-failures")

    def dismiss_draft_failure(self, case_id: str) -> dict:
        return self._call("DELETE", f"/draft-failures/{case_id}")

    def edit(self, case_id: str, narrative: str) -> dict:
        return self._call("POST", f"/cases/{case_id}/edit", json={"narrative": narrative})

    def approve(self, case_id: str) -> dict:
        return self._call("POST", f"/cases/{case_id}/approve")

    def reject(self, case_id: str) -> dict:
        return self._call("POST", f"/cases/{case_id}/reject")

    def file(self, case_id: str) -> dict:
        return self._call("POST", f"/cases/{case_id}/file")

    def erase(self, case_id: str) -> dict:
        return self._call("DELETE", f"/cases/{case_id}")

    def export(self, case_id: str) -> str:
        return self._call("GET", f"/cases/{case_id}/export")["text"]

    def audit(self, case_id: str) -> list[dict]:
        """Audit events for a case: action, actor_id, timestamp, status."""
        return self._call("GET", f"/cases/{case_id}/audit")

    def provider_status(self) -> dict[str, str]:
        """Claude and Ollama health words (ready, up, down, ...); no model call is made."""
        return self._call("GET", "/health/providers")

    # customer onboarding (KYC)
    def onboarding_meta(self) -> dict:
        """Countries, document types, document rules and allowed values for the onboarding form."""
        return self._call("GET", "/onboarding/meta")

    def onboarding_screen(self, fields: dict[str, str], photo: tuple[str, bytes, str] | None = None) -> dict:
        if not self.token:
            raise ApiError(401, "Not signed in")
        response = self.http.post(
            "/onboarding/screen",
            data=fields,
            files={"photo": photo} if photo else None,
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self._raise(response)
        return response.json()

    def watchlist_photo(self, entity_id: str) -> bytes | None:
        """Reference photo (PNG bytes) of a watchlist entity, or ``None`` when there is none or it cannot be read."""
        if not self.token:
            raise ApiError(401, "Not signed in")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", entity_id or ""):
            return None  # never build a URL from an odd id
        response = self.http.get(
            f"/onboarding/watchlist-photo/{entity_id}", headers={"Authorization": f"Bearer {self.token}"}
        )
        if response.status_code == 404:
            return None
        self._raise(response)
        return response.content

    def onboarding_list(self, alert: bool | None = None, decision: str | None = None) -> dict:
        """Masked summaries ``{"items", "total", "pending_review"}``; optional alert and decision filters."""
        params = {}
        if alert is not None:
            params["alert"] = "true" if alert else "false"
        if decision:
            params["decision"] = decision
        return self._call("GET", "/onboarding", params=params or None)

    def onboarding_get(self, kyc_id: str) -> dict:
        return self._call("GET", f"/onboarding/{kyc_id}")

    def onboarding_decide(self, kyc_id: str, decision: str, reason: str = "") -> dict:
        return self._call("POST", f"/onboarding/{kyc_id}/decision", json={"decision": decision, "reason": reason})

    def onboarding_erase(self, kyc_id: str) -> dict:
        return self._call("DELETE", f"/onboarding/{kyc_id}")
