# ruff: noqa: PT018  (compact assertions; the checks are independent)
"""Asynchronous drafting (FR-SAR-03, FR-SAR-01, FR-AI-03): 202, job states, failures, masking."""

import json
import time
import uuid
from datetime import timedelta

from sqlalchemy import select

from app.modules.ai_gateway.router import LLMRouterError
from app.modules.audit.models import AuditEvent
from app.modules.audit.service import AuditWriter
from app.modules.sar.models import SarDraft, SarDraftMeta, SarJob
from app.modules.sar.service.prompts import PROMPT_VERSION
from app.modules.sar.service.worker import requeue_stale_jobs
from tests.sar.conftest import GOOD_NARRATIVE, World


def _start(world: World, who: str = "analyst", **headers: str):  # noqa: ANN202
    return world.client.post(
        f"/api/v1/cases/{world.case_id}/sar-drafts", headers=world.headers(who, **headers)
    )


def test_post_returns_202_with_location_and_a_queued_job(world: World) -> None:
    started = time.perf_counter()
    response = _start(world)
    elapsed = time.perf_counter() - started

    assert response.status_code == 202
    assert response.headers["Location"].endswith(f"/sar-jobs/{response.json()['id']}")
    assert response.json()["status"] == "queued" and response.json()["progress"] == 0
    assert world.router.sent == []  # nothing ran in the request
    assert elapsed < 0.3


def test_job_runs_to_succeeded_and_stores_prompt_version_and_model(world: World) -> None:
    draft_id = world.draft_via_job()

    draft = world.client.get(f"/api/v1/sar-drafts/{draft_id}", headers=world.headers("analyst"))
    body = draft.json()
    assert draft.headers["ETag"] == '"1"'
    assert body["requires_compliance_hitl"] is True and body["ai_generated"] is True
    assert body["status"] == "pending_officer_approval"
    assert body["prompt_version"] == PROMPT_VERSION and body["model_id"] == "claude-sonnet-5-gama"
    assert body["provider_label"] == "claude"
    assert set(body["sections"]) == {"who", "what", "when", "where", "why"}
    assert body["cited_txn_ids"] == ["T001", "T002", "T003"]
    with world.session() as session:
        meta = session.get(SarDraftMeta, uuid.UUID(draft_id))
        assert meta is not None and meta.prompt_version == PROMPT_VERSION and meta.model_id


def test_job_reports_running_progress_while_the_model_works(world: World) -> None:
    seen: list[tuple[str, int]] = []
    original = world.router.chat

    def spying_chat(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        job = world.client.get(
            f"/api/v1/sar-jobs/{job_id}", headers=world.headers("analyst")
        ).json()
        seen.append((job["status"], job["progress"]))
        return original(*args, **kwargs)

    job_id = _start(world).json()["id"]
    world.router.chat = spying_chat  # type: ignore[method-assign]
    world.queue.run_all()

    assert seen == [("running", 30)]
    final = world.client.get(f"/api/v1/sar-jobs/{job_id}", headers=world.headers("analyst")).json()
    assert (final["status"], final["progress"]) == ("succeeded", 100)


def test_fabricated_txn_id_fails_the_job_and_creates_no_draft(world: World) -> None:
    world.router.script = [GOOD_NARRATIVE.replace("T003", "T999")]
    job_id = _start(world).json()["id"]
    world.queue.run_all()

    job = world.client.get(f"/api/v1/sar-jobs/{job_id}", headers=world.headers("analyst")).json()
    assert job["status"] == "failed" and job["failure"]["code"] == "grounding_failed"
    assert "T999" not in json.dumps(job)
    with world.session() as session:
        assert session.scalars(select(SarDraft)).first() is None


def test_missing_sections_get_one_reask_then_fail_with_the_partial_text(world: World) -> None:
    partial = "Who: holder (T001).\nWhat: deposits (T002).\nWhen: 2026-11-02."
    world.router.script = [partial]
    job_id = _start(world).json()["id"]
    world.queue.run_all()

    job = world.client.get(f"/api/v1/sar-jobs/{job_id}", headers=world.headers("analyst")).json()
    assert len(world.router.sent) == 2 and "missing these labelled parts" in world.router.sent[1]
    assert job["failure"]["code"] == "incomplete_sections"
    assert job["failure"]["missing_sections"] == ["where", "why"]
    assert job["failure"]["partial_text"] == partial
    assert job["draft_id"] is None


def test_reask_can_repair_a_draft(world: World) -> None:
    world.router.script = ["Who: holder (T001).\nWhat: deposits (T002).", GOOD_NARRATIVE]
    job_id = _start(world).json()["id"]
    world.queue.run_all()

    job = world.client.get(f"/api/v1/sar-jobs/{job_id}", headers=world.headers("analyst")).json()
    assert job["status"] == "succeeded"


def test_provider_outage_fails_the_job_with_a_code(world: World) -> None:
    world.router.script = [LLMRouterError("Both providers failed (claude: X, ollama: Y)")]
    job_id = _start(world).json()["id"]
    world.queue.run_all()

    job = world.client.get(f"/api/v1/sar-jobs/{job_id}", headers=world.headers("analyst")).json()
    assert job["failure"]["code"] == "provider_unavailable"


def test_ungrounded_reply_is_blocked_by_the_output_guardrail(world: World) -> None:
    chatter = "The weather is lovely and the garden has beautiful roses blooming nearby " * 6
    world.router.script = [f"Who: T001. {chatter}"]
    job_id = _start(world).json()["id"]
    world.queue.run_all()

    job = world.client.get(f"/api/v1/sar-jobs/{job_id}", headers=world.headers("analyst")).json()
    assert job["failure"]["code"] == "guardrail_blocked"
    assert job["failure"]["control_id"] == "P20"
    assert "roses" not in json.dumps(job)


def test_email_in_a_reply_is_masked_before_it_is_stored(world: World) -> None:
    world.router.script = [GOOD_NARRATIVE + "\nContact: someone@example.com"]

    draft_id = world.draft_via_job()

    body = world.client.get(
        f"/api/v1/sar-drafts/{draft_id}", headers=world.headers("analyst")
    ).json()
    assert "someone@example.com" not in json.dumps(body)


def test_no_findings_fails_the_job(world: World) -> None:
    world.ledger.snapshot = type(world.ledger.snapshot)(world.ledger.snapshot.transactions, ())
    job_id = _start(world).json()["id"]
    world.queue.run_all()

    job = world.client.get(f"/api/v1/sar-jobs/{job_id}", headers=world.headers("analyst")).json()
    assert job["failure"]["code"] == "no_findings"


def test_card_number_in_the_ledger_never_reaches_the_model(world: World) -> None:
    from dataclasses import replace

    ledger = world.ledger.snapshot
    first = replace(ledger.transactions[0], memo="paid with card 4111 1111 1111 1111")
    world.ledger.snapshot = type(ledger)((first, *ledger.transactions[1:]), ledger.findings)

    world.draft_via_job()

    assert world.router.sent
    assert all("4111 1111 1111 1111" not in text for text in world.router.sent)
    assert all("4111111111111111" not in text for text in world.router.sent)


def test_job_is_idempotent_by_key_and_by_job_id(world: World) -> None:
    first = _start(world, **{"Idempotency-Key": "k-1"})
    second = _start(world, **{"Idempotency-Key": "k-1"})

    assert first.json()["id"] == second.json()["id"]
    assert len(world.queue.pending) == 1
    world.queue.run_all()
    world.queue.enqueue(world.tenant_id, uuid.UUID(first.json()["id"]))  # a duplicate delivery
    world.queue.run_all()
    with world.session() as session:
        assert len(list(session.scalars(select(SarDraft)))) == 1


def test_unassigned_user_gets_403_and_an_access_denied_audit_event(world: World) -> None:
    response = _start(world, "outsider")

    assert response.status_code == 403
    assert world.queue.pending == []
    with world.session() as session:
        events = [e.event_type for e in session.scalars(select(AuditEvent))]
        assert events == ["access.denied"]


def test_unauthenticated_request_gets_401(world: World) -> None:
    response = world.client.post(f"/api/v1/cases/{world.case_id}/sar-drafts")

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")


def test_draft_and_version_events_are_audited_and_the_chain_verifies(world: World) -> None:
    world.draft_via_job()

    with world.session() as session:
        events = [
            e.event_type
            for e in session.scalars(select(AuditEvent).order_by(AuditEvent.sequence_no))
        ]
        assert events == ["sar.draft_created", "sar.version_created"]
        assert AuditWriter(session).verify_chain(world.tenant_id).ok


def test_reaper_requeues_an_expired_lease_then_gives_up(world: World) -> None:
    job_id = uuid.UUID(_start(world).json()["id"])
    world.queue.pending.clear()
    now = world.clock_now[0]
    with world.session() as session:
        job = session.get(SarJob, job_id)
        assert job is not None
        job.status, job.attempts = "running", 1
        job.lease_expires_at = now - timedelta(minutes=1)
        session.commit()

    again = requeue_stale_jobs(world.runtime.session_factory, now=now)
    assert again == [(world.tenant_id, job_id)]

    with world.session() as session:
        job = session.get(SarJob, job_id)
        assert job is not None
        job.status, job.attempts = "running", 2
        job.lease_expires_at = now - timedelta(minutes=1)
        session.commit()
    assert requeue_stale_jobs(world.runtime.session_factory, now=now) == []
    with world.session() as session:
        failed = session.get(SarJob, job_id)
        assert failed is not None and failed.failure_code == "worker_lost"
