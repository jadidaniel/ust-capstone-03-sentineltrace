# ruff: noqa: PT018  (compact assertions; the checks are independent)
"""Export contract (FR-SAR-06, FR-AI-05), retention and legal hold (FR-SAR-09)."""

import json
from datetime import timedelta

from sqlalchemy import select

from app.modules.audit.models import AuditEvent
from app.modules.sar.models import SarDraftMeta, SarVersion
from tests.sar.conftest import World


def _approved(world: World) -> str:
    draft_id = world.draft_via_job()
    response = world.client.post(
        f"/api/v1/sar-drafts/{draft_id}/approvals",
        json={"decision": "approved"},
        headers=world.headers("officer1"),
    )
    assert response.status_code == 201
    return draft_id


def _export(world: World, draft_id: str, fmt: str, who: str = "analyst"):  # noqa: ANN202
    return world.client.get(
        f"/api/v1/sar-drafts/{draft_id}/export?format={fmt}", headers=world.headers(who)
    )


def test_export_requires_approval(world: World) -> None:
    draft_id = world.draft_via_job()

    assert _export(world, draft_id, "json").status_code == 409


def test_json_export_carries_label_prompt_provider_model_and_hitl(world: World) -> None:
    draft_id = _approved(world)

    response = _export(world, draft_id, "json")

    assert response.status_code == 200 and response.headers["content-type"] == "application/json"
    body = json.loads(response.content)
    assert body["ai_generated"] is True and body["ai_label"].startswith("AI-generated")
    assert body["prompt_version"] and body["prompt_id"] == "sar_5ws_draft"
    assert body["provider"] == "claude" and body["model_id"] == "claude-sonnet-5-gama"
    assert body["requires_compliance_hitl"] is True and body["transmitted"] is False
    assert set(body["narrative"]) == {"who", "what", "when", "where", "why"}
    assert body["version_hash"]


def test_pdf_export_is_a_pdf_with_the_label_and_provenance(world: World) -> None:
    draft_id = _approved(world)

    response = _export(world, draft_id, "pdf")

    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
    pdf = response.content
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    for needle in (b"AI-generated content", b"Prompt version", b"claude-sonnet-5-gama", b"HITL"):
        assert needle in pdf


def test_export_rejects_other_formats_and_unassigned_users(world: World) -> None:
    draft_id = _approved(world)

    assert _export(world, draft_id, "xml").status_code == 422
    assert _export(world, draft_id, "json", "outsider").status_code == 403


def test_every_draft_row_has_prompt_version_and_model_id(world: World) -> None:
    world.draft_via_job()

    with world.session() as session:
        for meta in session.scalars(select(SarDraftMeta)):
            assert meta.prompt_version and meta.model_id and meta.provider_label


def _hold(world: World, draft_id: str, held: bool, who: str = "officer1"):  # noqa: ANN202
    return world.client.put(
        f"/api/v1/sar-drafts/{draft_id}/legal-hold", json={"held": held}, headers=world.headers(who)
    )


def _erase(world: World, draft_id: str, who: str = "officer1"):  # noqa: ANN202
    return world.client.delete(f"/api/v1/sar-drafts/{draft_id}", headers=world.headers(who))


def test_erase_inside_the_retention_period_is_refused_with_a_reason_and_changes_nothing(
    world: World,
) -> None:
    draft_id = world.draft_via_job()

    response = _erase(world, draft_id)

    assert response.status_code == 409
    assert response.json()["errors"] == [{"field": "draft", "reason": "retention_period"}]
    assert (
        world.client.get(
            f"/api/v1/sar-drafts/{draft_id}", headers=world.headers("analyst")
        ).status_code
        == 200
    )


def test_legal_hold_blocks_erase_even_after_retention_ends(world: World) -> None:
    draft_id = world.draft_via_job()
    assert _hold(world, draft_id, True).json()["legal_hold"] is True
    world.clock_now[0] += timedelta(days=366 * 6)

    response = _erase(world, draft_id)

    assert response.status_code == 409
    assert response.json()["errors"] == [{"field": "draft", "reason": "legal_hold"}]
    with world.session() as session:
        assert session.scalars(select(SarDraftMeta)).one().erased_at is None
        assert len(list(session.scalars(select(SarVersion)))) == 1


def test_erase_after_retention_and_hold_release_stops_serving_the_content(world: World) -> None:
    draft_id = world.draft_via_job()
    _hold(world, draft_id, True)
    _hold(world, draft_id, False)
    world.clock_now[0] += timedelta(days=366 * 6)

    assert _erase(world, draft_id).status_code == 204
    assert (
        world.client.get(
            f"/api/v1/sar-drafts/{draft_id}", headers=world.headers("analyst")
        ).status_code
        == 410
    )
    with world.session() as session:
        assert "case.erased" in [e.event_type for e in session.scalars(select(AuditEvent))]


def test_only_a_listed_officer_can_hold_or_erase(world: World) -> None:
    draft_id = world.draft_via_job()

    assert _hold(world, draft_id, True, "analyst").status_code == 403
    assert _erase(world, draft_id, "analyst").status_code == 403
