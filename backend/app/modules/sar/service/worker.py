"""Drafting worker: runs one SAR drafting job (FR-SAR-03, FR-SAR-01, FR-SAR-02, FR-AI-03).

Steps, each committed so a poller sees progress: claim (running, 10%), load verified findings
(30%), call the model through the gateway (60%), grounding gate (85%), save the draft and its
first version with audit events in one transaction (100%).

The job ID is the idempotency key: a job that is not ``queued`` is skipped. A guardrail block,
an unavailable provider, an ungrounded draft or a draft still missing a W after one re-ask
fails the job with a code. No failure text carries a prompt, a model reply or an identifier,
except ``partial_text`` for incomplete sections, which already passed the output guardrails
and is shown read-only.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.modules.audit.schemas import AuditRecorder
from app.modules.sar.models import SarDraftMeta, SarJob
from app.modules.sar.repository import SarRepository
from app.modules.sar.schemas.ports import (
    GatewayBlockedError,
    GatewayUnavailableError,
    GuidanceResult,
    GuidanceRetriever,
    LedgerFinding,
    LedgerReader,
    ModelGateway,
    ModelOutput,
)
from app.modules.sar.service import append_version, create_draft
from app.modules.sar.service.grounding import (
    GroundingError,
    check_narrative,
    document_texts,
    normalise_narrative,
)
from app.modules.sar.service.prompts import (
    GUIDANCE_SUFFIX,
    NARRATIVE_MAX_TOKENS,
    PROMPT_ID,
    PROMPT_TEMPLATE,
    PROMPT_VERSION,
    RETRY_SUFFIX,
)

log = logging.getLogger(__name__)

LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 2


class JobFailedError(Exception):
    def __init__(self, code: str, detail: dict[str, object]) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass
class DraftingWorker:
    session_factory: Callable[[], Session]
    audit_factory: Callable[[Session], AuditRecorder]
    ledger: LedgerReader
    model: ModelGateway
    retention_years: int = 5
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    guidance: GuidanceRetriever | None = None

    def run(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> None:
        """Entry point for a queue handler. Never raises for an expected failure."""
        claimed = self._claim(tenant_id, job_id)
        if claimed is None:
            return
        case_id, requester_id = claimed
        try:
            self._execute(tenant_id, job_id, case_id, requester_id)
        except JobFailedError as failure:
            self._fail(tenant_id, job_id, failure.code, failure.detail)
        except Exception as exc:
            log.error("drafting job failed: %s", type(exc).__name__)
            self._fail(tenant_id, job_id, "internal_error", {"message": "Drafting failed."})

    # ------------------------------------------------------------------ steps

    def _claim(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID] | None:
        with self.session_factory() as session:
            job = SarRepository(session).get_job(tenant_id, job_id)
            if job is None or job.status != "queued":
                return None
            now = self.clock()
            job.status, job.progress, job.attempts = "running", 10, job.attempts + 1
            job.lease_expires_at, job.updated_at = now + LEASE, now
            session.commit()
            return job.case_id, job.requested_by_id

    def _progress(self, tenant_id: uuid.UUID, job_id: uuid.UUID, value: int) -> None:
        with self.session_factory() as session:
            job = SarRepository(session).get_job(tenant_id, job_id)
            if job is not None and job.status == "running":
                job.progress, job.updated_at = value, self.clock()
                session.commit()

    def _execute(
        self, tenant_id: uuid.UUID, job_id: uuid.UUID, case_id: uuid.UUID, requester_id: uuid.UUID
    ) -> None:
        snapshot = self.ledger.load(tenant_id, case_id)
        if not snapshot.findings:
            raise JobFailedError("no_findings", {"message": "The case has no verified findings."})
        self._progress(tenant_id, job_id, 30)

        txn_text, finding_text = document_texts(snapshot)
        documents = [("transactions", txn_text), ("findings", finding_text)]
        guidance_status, shown = self._guidance_for(snapshot.findings)
        prompt_template = PROMPT_TEMPLATE
        if shown:
            # Untrusted reference text. It travels as a gateway document, so P09 and P10 run on
            # it, and the grounding gate below still checks only against the ledger.
            documents.append(
                ("guidance", "\n".join(f"[{p.passage_id}] {p.text}" for p in shown.passages))
            )
            prompt_template += GUIDANCE_SUFFIX

        def attempt(prompt: str) -> ModelOutput:
            try:
                return self.model.complete(
                    tenant_id=tenant_id,
                    actor_id=requester_id,
                    case_id=case_id,
                    prompt=prompt,
                    documents=documents,
                    max_tokens=NARRATIVE_MAX_TOKENS,
                )
            except GatewayBlockedError as exc:
                raise JobFailedError(
                    "guardrail_blocked",
                    {"message": "A guardrail blocked the draft.", "control_id": exc.control_id},
                ) from None
            except GatewayUnavailableError:
                raise JobFailedError(
                    "provider_unavailable", {"message": "No model provider answered."}
                ) from None

        output = attempt(prompt_template)
        self._progress(tenant_id, job_id, 60)
        try:
            check_narrative(output.text, snapshot)
        except GroundingError as first:
            if first.code != "missing_sections":
                raise self._grounding_failure(first) from None
            # One re-ask that names only the missing labels; the same guardrails run again.
            retry = prompt_template + RETRY_SUFFIX.format(missing=", ".join(first.missing))
            output = attempt(retry)
            try:
                check_narrative(output.text, snapshot)
            except GroundingError as second:
                if second.code != "missing_sections":
                    raise self._grounding_failure(second) from None
                raise JobFailedError(
                    "incomplete_sections",
                    {
                        "message": "The draft is still missing sections after one retry.",
                        "missing_sections": list(second.missing),
                        "partial_text": output.text,
                    },
                ) from None
        self._progress(tenant_id, job_id, 85)
        self._save(tenant_id, job_id, case_id, requester_id, output, guidance_status, shown)

    def _guidance_for(self, findings: Sequence[LedgerFinding]) -> tuple[str, GuidanceResult | None]:
        """Retrieve guidance by typology only. A failure never fails the draft; it is recorded."""
        if self.guidance is None:
            return "not_configured", None
        try:
            result = self.guidance.retrieve([f.typology for f in findings])
        except Exception as exc:
            log.warning("guidance retrieval failed: %s", type(exc).__name__)
            return "unavailable", None
        return result.status, (result if result.passages else None)

    @staticmethod
    def _grounding_failure(error: GroundingError) -> JobFailedError:
        return JobFailedError(
            "grounding_failed",
            {
                "message": "The draft failed the grounding gate.",
                "rule": error.code,
                "count": error.count,
            },
        )

    def _save(
        self,
        tenant_id: uuid.UUID,
        job_id: uuid.UUID,
        case_id: uuid.UUID,
        requester_id: uuid.UUID,
        output: ModelOutput,
        guidance_status: str,
        shown: GuidanceResult | None,
    ) -> None:
        with self.session_factory() as session:
            try:
                audit = self.audit_factory(session)
                repo = SarRepository(session)
                draft = create_draft(
                    session,
                    tenant_id=tenant_id,
                    case_id=case_id,
                    author_id=requester_id,
                    audit=audit,
                )
                now = self.clock()
                repo.add_meta(
                    SarDraftMeta(
                        draft_id=draft.id,
                        tenant_id=tenant_id,
                        prompt_id=PROMPT_ID,
                        prompt_version=PROMPT_VERSION,
                        model_id=output.model_id,
                        provider=output.provider,
                        provider_label=output.provider_label,
                        legal_hold=False,
                        retain_until=add_years(now, self.retention_years),
                    )
                )
                append_version(
                    session,
                    tenant_id=tenant_id,
                    draft_id=draft.id,
                    author_id=requester_id,
                    content=normalise_narrative(output.text),
                    audit=audit,
                )
                repo.add_guidance(
                    tenant_id,
                    draft.id,
                    guidance_status,
                    [(p.doc_id, p.version, p.passage_id) for p in shown.passages] if shown else [],
                )
                job = repo.get_job(tenant_id, job_id)
                if job is None:
                    raise LookupError("job vanished")
                job.status, job.progress, job.draft_id = "succeeded", 100, draft.id
                job.lease_expires_at, job.updated_at = None, now
                session.commit()
            except Exception:
                session.rollback()
                raise

    def _fail(
        self, tenant_id: uuid.UUID, job_id: uuid.UUID, code: str, detail: dict[str, object]
    ) -> None:
        with self.session_factory() as session:
            job = SarRepository(session).get_job(tenant_id, job_id)
            if job is None:
                return
            job.status, job.failure_code = "failed", code
            job.failure_detail = json.dumps(detail)
            job.lease_expires_at, job.updated_at = None, self.clock()
            session.commit()


def add_years(moment: datetime, years: int) -> datetime:
    try:
        return moment.replace(year=moment.year + years)
    except ValueError:  # 29 February
        return moment.replace(year=moment.year + years, day=28)


def requeue_stale_jobs(
    session_factory: Callable[[], Session],
    *,
    now: datetime,
    queued_grace: timedelta = timedelta(minutes=2),
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Reaper (ADR-004): return expired running jobs to queued, fail those out of attempts.

    Returns (tenant_id, job_id) pairs the caller must enqueue again, including jobs that sat
    queued past ``queued_grace`` (an enqueue that was lost).
    """
    to_enqueue: list[tuple[uuid.UUID, uuid.UUID]] = []
    with session_factory() as session:
        for job in SarRepository(session).stale_jobs(now, now - queued_grace):
            if job.status == "running" and job.attempts >= MAX_ATTEMPTS:
                job.status, job.failure_code = "failed", "worker_lost"
                job.failure_detail = json.dumps({"message": "The worker stopped responding."})
                job.lease_expires_at, job.updated_at = None, now
                continue
            job.status, job.progress, job.lease_expires_at, job.updated_at = (
                "queued",
                0,
                None,
                now,
            )
            to_enqueue.append((job.tenant_id, job.id))
        session.commit()
    return to_enqueue


def failure_view_detail(job: SarJob) -> dict[str, object]:
    return json.loads(job.failure_detail) if job.failure_detail else {}
