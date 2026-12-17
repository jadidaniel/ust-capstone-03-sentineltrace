"""KYC API: intake, screening, attestation, rating, decisions, four-eyes, roles, audit."""

import base64
import uuid
from collections.abc import Callable
from datetime import date

import pytest
from httpx import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent
from app.modules.kyc.models import KycApplication
from app.modules.kyc.service.image import CnnFaceScreener
from app.modules.kyc.service.risk import KycPolicy, rating_from_factors
from app.modules.kyc.service.screening import WatchEntry
from tests.kyc.conftest import API, Rig
from tests.kyc.kyc_support import WidthEmbedder, form, photo_png, watchlist

ANALYST = "analyst"
OFFICER = "compliance_officer"


def _create(rig: Rig, role: str = ANALYST, **overrides: object) -> dict:
    response = rig.client.post(
        f"{API}/applications", json=form(**overrides), headers=rig.headers(role)
    )
    assert response.status_code == 201, response.text
    return response.json()


def _events(rig: Rig) -> list[str]:
    with Session(rig.engine) as session:
        rows = session.scalars(select(AuditEvent).order_by(AuditEvent.sequence_no)).all()
        return [row.event_type for row in rows]


# ------------------------------------------------------------------ authentication and roles
def test_no_principal_is_401_and_missing_service_is_503(rig: Rig) -> None:
    assert rig.client.get(f"{API}/applications").status_code == 401

    del rig.app.state.kyc_service
    assert rig.client.get(f"{API}/applications", headers=rig.headers(ANALYST)).status_code == 503


@pytest.mark.parametrize("role", ["auditor", "admin", "platform_operator", "made_up_role", ""])
def test_unlisted_roles_are_denied_everywhere_and_audited(rig: Rig, role: str) -> None:
    app_id = _create(rig)["id"]
    headers = rig.headers(role) if role else {**rig.headers(ANALYST), "X-Role": "nobody"}
    calls = [
        ("GET", f"{API}/applications", None),
        ("GET", f"{API}/applications/{app_id}", None),
        ("POST", f"{API}/applications", form()),
        ("POST", f"{API}/applications/{app_id}/decisions", {"decision": "escalate", "reason": "x"}),
        ("DELETE", f"{API}/applications/{app_id}", None),
        ("GET", f"{API}/reviews/due", None),
    ]

    for method, url, body in calls:
        response = rig.client.request(method, url, json=body, headers=headers)
        assert response.status_code == 403, (method, url)

    assert _events(rig).count("access.denied") == len(calls)


def test_analyst_cannot_decide_hold_or_erase(rig: Rig) -> None:
    app_id = _create(rig)["id"]
    headers = rig.headers(ANALYST)

    decide = rig.client.post(
        f"{API}/applications/{app_id}/decisions",
        json={"decision": "clear", "reason": "looks fine"},
        headers=headers,
    )
    hold = rig.client.put(
        f"{API}/applications/{app_id}/legal-hold", json={"legal_hold": True}, headers=headers
    )
    erase = rig.client.delete(f"{API}/applications/{app_id}", headers=headers)

    assert (decide.status_code, hold.status_code, erase.status_code) == (403, 403, 403)


def test_other_tenant_cannot_see_the_application(rig: Rig) -> None:
    app_id = _create(rig)["id"]
    other = rig.headers(ANALYST, tenant=rig.seed.other_tenant_id)

    assert rig.client.get(f"{API}/applications/{app_id}", headers=other).status_code == 404
    assert rig.client.get(f"{API}/applications", headers=other).json()["total"] == 0


# ------------------------------------------------------------------ intake and screening
def test_clean_customer_is_screened_rated_low_masked_and_audited(rig: Rig) -> None:
    body = _create(rig)

    assert body["status"] == "screened"
    assert body["alert"] is False
    assert body["requires_human_decision"] is True
    assert body["rating"]["rating"] == "low"
    assert body["mobile_masked"] == "+********3210"
    assert "98765" not in str(body)
    assert _events(rig) == ["kyc.application_created"]


def test_name_alias_and_customer_alias_are_screened_separately(rig: Rig) -> None:
    by_name = _create(rig, full_name="D. Argent Trading")
    by_alias = _create(rig, aliases=["Ilse M. Kantor"])

    assert by_name["alert"] is True
    assert by_name["screening"]["attributes"][0]["matches"][0]["entity_id"] == "WL-002"
    name_matches = by_alias["screening"]["attributes"][0]["matches"]
    assert name_matches[0]["entity_id"] == "WL-006"
    assert name_matches[0]["queried_as"] == "alias"
    assert by_alias["rating"]["factors"]


def test_watchlist_address_under_another_name_flags_alternate_identity(rig: Rig) -> None:
    body = _create(rig, address="7 Mill Row, Sampleford")

    assert body["alert"] is True
    assert body["alternate_identity"] is True


def test_nothing_is_cleared_automatically_even_without_an_alert(rig: Rig) -> None:
    body = _create(rig)

    assert body["status"] == "screened"
    assert body["decisions"] == []
    assert body["next_review_due"] is None


@pytest.mark.parametrize(("field", "value"), [("full_name", "Priya R2D2"), ("country", "XX")])
def test_validation_errors_name_the_field_not_the_value(rig: Rig, field: str, value: str) -> None:
    response = rig.client.post(
        f"{API}/applications", json=form(**{field: value}), headers=rig.headers(ANALYST)
    )

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == field
    assert value not in response.text


def test_bad_product_alias_and_photo_are_field_errors(rig: Rig) -> None:
    response = rig.client.post(
        f"{API}/applications",
        json=form(product="nope", aliases=["R2D2"], photo_base64="!!!"),
        headers=rig.headers(ANALYST),
    )

    assert response.status_code == 422
    assert {e["field"] for e in response.json()["errors"]} == {"product", "aliases", "photo"}


def test_nothing_is_stored_when_validation_fails(rig: Rig) -> None:
    rig.client.post(f"{API}/applications", json=form(full_name=""), headers=rig.headers(ANALYST))

    with Session(rig.engine) as session:
        assert session.scalar(select(func.count()).select_from(KycApplication)) == 0
    assert _events(rig) == []


# ------------------------------------------------------------------ photo triage
def test_photo_match_is_a_lead_only_and_the_photo_is_not_stored(
    make_rig: Callable[..., Rig],
) -> None:
    screener = CnnFaceScreener(
        WidthEmbedder(), watchlist().entries(), {"WL-002": photo_png(seed=2)}
    )
    rig = make_rig(face_screener=screener)
    photo = base64.b64encode(photo_png(seed=3)).decode()

    body = _create(rig, photo_base64=photo)

    image = next(a for a in body["screening"]["attributes"] if a["attribute"] == "image")
    assert image["status"] == "match"
    assert image["triggers_alert"] is True
    assert body["status"] == "screened"  # a human still decides
    assert photo[:40] not in str(body)
    with Session(rig.engine) as session:
        stored = session.scalars(select(KycApplication)).one()
        assert photo[:40] not in str(stored.screening_result)


def test_poor_photo_is_refused(rig: Rig) -> None:
    photo = base64.b64encode(photo_png(size=(120, 120))).decode()

    response = rig.client.post(
        f"{API}/applications", json=form(photo_base64=photo), headers=rig.headers(ANALYST)
    )

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "photo"


# ------------------------------------------------------------------ attestation and rating
def test_attestation_stores_vendor_fields_and_rerates(rig: Rig) -> None:
    body = _create(rig)
    before = body["rating"]["score"]

    response = rig.client.post(
        f"{API}/applications/{body['id']}/attestations",
        json={"status": "failed", "vendor_ref": "VND-2026-0001", "attested_on": "2026-12-16"},
        headers=rig.headers(ANALYST),
    )

    assert response.status_code == 200
    after = response.json()
    assert after["attestations"] == [
        {
            "id": after["attestations"][0]["id"],
            "status": "failed",
            "vendor_ref": "VND-2026-0001",
            "attested_on": "2026-12-16",
        }
    ]
    assert after["rating"]["score"] == before + 2
    assert "kyc.attestation_recorded" in _events(rig)


@pytest.mark.parametrize("vendor_ref", ["123456789012", "ab", "has space", "x" * 80])
def test_vendor_ref_must_be_a_reference_not_a_number(rig: Rig, vendor_ref: str) -> None:
    app_id = _create(rig)["id"]

    response = rig.client.post(
        f"{API}/applications/{app_id}/attestations",
        json={"status": "verified", "vendor_ref": vendor_ref, "attested_on": "2026-12-16"},
        headers=rig.headers(ANALYST),
    )

    assert response.status_code == 422
    assert vendor_ref not in response.text


def test_stored_rating_is_reproducible_from_the_stored_factors(rig: Rig) -> None:
    body = _create(rig, country="IR", product="trade_finance", channel="online", pep_declared=True)

    stored = body["rating"]
    rating, score = rating_from_factors(KycPolicy(), stored["factors"])

    assert (rating, score) == (stored["rating"], stored["score"])
    assert stored["rating"] == "high"
    assert {f["factor"] for f in stored["factors"]} >= {
        "country",
        "screening_outcome",
        "pep_status",
        "product",
        "channel",
    }


def test_sanctioned_list_hit_forces_a_high_rating(rig: Rig) -> None:
    body = _create(rig, full_name="Desmond Argent Trading Co")

    assert body["rating"]["rating"] == "high"
    assert any(f["forces_high"] for f in body["rating"]["factors"])


# ------------------------------------------------------------------ decisions and four-eyes
def _decide(
    rig: Rig, app_id: str, decision: str, role: str = OFFICER, user: uuid.UUID | None = None
) -> Response:
    return rig.client.post(
        f"{API}/applications/{app_id}/decisions",
        json={"decision": decision, "reason": "reviewed the screening evidence"},
        headers=rig.headers(role, user),
    )


def test_officer_clears_low_risk_and_review_is_scheduled_36_months_out(rig: Rig) -> None:
    app_id = _create(rig)["id"]

    body = _decide(rig, app_id, "clear").json()

    assert body["status"] == "cleared"
    assert body["decisions"][0]["status"] == "final"
    assert body["next_review_due"][:4] == str(date.today().year + 3)


def test_escalate_needs_no_second_approver_and_schedules_nothing(rig: Rig) -> None:
    app_id = _create(rig, full_name="D. Argent Trading")["id"]

    body = _decide(rig, app_id, "escalate").json()

    assert body["status"] == "escalated"
    assert body["next_review_due"] is None


def test_high_risk_clear_needs_a_different_officer(rig: Rig) -> None:
    app_id = _create(rig, full_name="Desmond Argent Trading Co")["id"]

    pending = _decide(rig, app_id, "clear").json()
    decision_id = pending["decisions"][0]["id"]
    url = f"{API}/applications/{app_id}/decisions/{decision_id}/approve"

    assert pending["status"] == "clear_pending_approval"
    assert pending["decisions"][0]["status"] == "pending_second_approval"
    same = rig.client.post(url, headers=rig.headers(OFFICER))
    assert same.status_code == 403
    assert (
        rig.client.get(f"{API}/applications/{app_id}", headers=rig.headers(OFFICER)).json()[
            "status"
        ]
        == "clear_pending_approval"
    )
    analyst = rig.client.post(url, headers=rig.headers(ANALYST))
    assert analyst.status_code == 403
    done = rig.client.post(url, headers=rig.headers(OFFICER, rig.officer_two))
    assert done.status_code == 200
    assert done.json()["status"] == "cleared"
    assert done.json()["next_review_due"][:4] == str(date.today().year + 1)  # high: 12 months
    kyc_events = [e for e in _events(rig) if e.startswith("kyc.")]
    assert kyc_events[-2:] == ["kyc.decision_recorded", "kyc.decision_approved"]


def test_decision_twice_is_a_conflict_and_reason_cannot_hold_an_id_shape(rig: Rig) -> None:
    app_id = _create(rig)["id"]
    bad = rig.client.post(
        f"{API}/applications/{app_id}/decisions",
        json={"decision": "clear", "reason": "ID is ABCDE1234F"},
        headers=rig.headers(OFFICER),
    )

    assert bad.status_code == 422
    assert "ABCDE1234F" not in bad.text
    assert _decide(rig, app_id, "clear").status_code == 200
    assert _decide(rig, app_id, "escalate").status_code == 409


# ------------------------------------------------------------------ periodic review
def test_due_review_queue_and_completion(rig: Rig) -> None:
    app_id = _create(rig)["id"]
    _decide(rig, app_id, "clear")
    queue = f"{API}/reviews/due"
    headers = rig.headers(ANALYST)

    assert rig.client.get(queue, headers=headers).json()["total"] == 0
    due = rig.client.get(queue, params={"as_of": "2099-01-01"}, headers=headers).json()
    assert [item["id"] for item in due["items"]] == [app_id]

    done = rig.client.post(f"{API}/applications/{app_id}/review", headers=rig.headers(OFFICER))
    assert done.status_code == 200
    assert done.json()["status"] == "cleared"
    assert "kyc.review_completed" in _events(rig)
    assert (
        rig.client.post(f"{API}/applications/{app_id}/review", headers=headers).status_code == 403
    )


def test_review_intervals_are_configurable(make_rig: Callable[..., Rig]) -> None:
    rig = make_rig(policy=KycPolicy(review_months={"high": 3, "medium": 6, "low": 9}))
    app_id = _create(rig)["id"]

    body = _decide(rig, app_id, "clear").json()

    expected = date.today()
    assert body["next_review_due"] > expected.isoformat()
    assert body["next_review_due"] < date(expected.year + 1, expected.month, 1).isoformat()


class _GrowingWatchlist:
    """A list whose content changes between intake and review."""

    version = "growing"

    def __init__(self) -> None:
        self.extra: list[WatchEntry] = []

    def entries(self) -> list[WatchEntry]:
        return watchlist().entries() + self.extra


def test_a_new_alert_at_review_reopens_the_application(make_rig: Callable[..., Rig]) -> None:
    growing = _GrowingWatchlist()
    rig = make_rig(watchlist=growing)
    app_id = _create(rig, full_name="Rowan Fairclough")["id"]
    assert _decide(rig, app_id, "clear").json()["status"] == "cleared"
    growing.extra.append(
        WatchEntry(
            "WL-900", "Rowan Fairclough", (), (), ("XX",), "INDIVIDUAL", "SANCTIONED", "x.png"
        )
    )

    body = rig.client.post(
        f"{API}/applications/{app_id}/review", headers=rig.headers(OFFICER)
    ).json()

    assert body["status"] == "screened"
    assert body["alert"] is True
    assert body["next_review_due"] is None
    assert len(body["decisions"]) == 1  # the earlier clear stays on record


# ------------------------------------------------------------------ legal hold and erasure
def test_erasure_is_blocked_by_legal_hold_with_a_reason_then_succeeds(rig: Rig) -> None:
    body = _create(rig, full_name="Priya Sample")
    app_id = body["id"]
    headers = rig.headers(OFFICER)
    held = rig.client.put(
        f"{API}/applications/{app_id}/legal-hold", json={"legal_hold": True}, headers=headers
    )

    blocked = rig.client.delete(f"{API}/applications/{app_id}", headers=headers)

    assert held.json()["legal_hold"] is True
    assert blocked.status_code == 409
    assert blocked.json()["errors"] == [{"field": "erasure", "reason": "legal_hold"}]
    rig.client.put(
        f"{API}/applications/{app_id}/legal-hold", json={"legal_hold": False}, headers=headers
    )
    erased = rig.client.delete(f"{API}/applications/{app_id}", headers=headers)
    assert erased.status_code == 200
    assert erased.json()["status"] == "erased"
    again = rig.client.delete(f"{API}/applications/{app_id}", headers=headers)
    assert again.json()["errors"] == [{"field": "erasure", "reason": "already_erased"}]


def test_erasure_clears_the_record_and_derived_data_and_audit_keeps_ids_only(rig: Rig) -> None:
    app_id = _create(rig, full_name="Priya Sample", address="1 Test Street, Nowhere")["id"]
    rig.client.post(
        f"{API}/applications/{app_id}/attestations",
        json={"status": "verified", "vendor_ref": "VND-2026-0002", "attested_on": "2026-12-16"},
        headers=rig.headers(ANALYST),
    )
    _decide(rig, app_id, "escalate")
    rig.client.delete(f"{API}/applications/{app_id}", headers=rig.headers(OFFICER))

    body = rig.client.get(f"{API}/applications/{app_id}", headers=rig.headers(ANALYST)).json()

    assert body["status"] == "erased"
    assert body["full_name"] == ""
    assert body["address"] == ""
    assert body["mobile_masked"] == ""
    assert body["screening"] == {}
    assert body["rating"] is None
    assert body["attestations"] == []
    assert body["decisions"][0]["reason"] == ""
    with Session(rig.engine) as session:
        refs = [e.payload_ref for e in session.scalars(select(AuditEvent)).all() if e.payload_ref]
    assert refs
    assert all(ref.split(":", 1)[1].count("-") == 4 for ref in refs)  # '<kind>:<uuid>' only
    assert "kyc.erased" in _events(rig)


def test_erasure_is_blocked_inside_the_retention_period(make_rig: Callable[..., Rig]) -> None:
    rig = make_rig(policy=KycPolicy(retention_years=5))
    app_id = _create(rig)["id"]

    blocked = rig.client.delete(f"{API}/applications/{app_id}", headers=rig.headers(OFFICER))

    assert blocked.status_code == 409
    assert blocked.json()["errors"] == [{"field": "erasure", "reason": "retention"}]


# ------------------------------------------------------------------ audit, fail closed
class _FailingAudit:
    def record(self, **_: object) -> None:
        raise RuntimeError("audit store down")


def test_a_failed_audit_write_rolls_the_action_back(make_rig: Callable[..., Rig]) -> None:
    rig = make_rig()
    rig.app.state.kyc_service._audit_factory = lambda _session: _FailingAudit()

    response = rig.client.post(f"{API}/applications", json=form(), headers=rig.headers(ANALYST))

    assert response.status_code == 500
    with Session(rig.engine) as session:
        assert session.scalar(select(func.count()).select_from(KycApplication)) == 0


def test_audit_chain_stays_valid_across_a_full_lifecycle(rig: Rig) -> None:
    from app.modules.audit.service import AuditWriter

    app_id = _create(rig)["id"]
    _decide(rig, app_id, "clear")
    rig.client.post(f"{API}/applications/{app_id}/review", headers=rig.headers(OFFICER))

    with Session(rig.engine) as session:
        assert AuditWriter(session).verify_chain(rig.seed.tenant_id).ok is True


def test_database_also_refuses_self_approval(rig: Rig) -> None:
    from datetime import UTC, datetime

    from sqlalchemy.exc import IntegrityError

    from app.modules.kyc.models import KycDecision

    app_id = uuid.UUID(_create(rig)["id"])
    user = uuid.uuid4()
    with Session(rig.engine) as session:
        session.add(
            KycDecision(
                id=uuid.uuid4(),
                tenant_id=rig.seed.tenant_id,
                application_id=app_id,
                decision="clear",
                status="final",
                reason="",
                decided_by_id=user,
                approver_id=user,
                decided_at=datetime.now(UTC),
            )
        )
        with pytest.raises(IntegrityError):
            session.flush()
