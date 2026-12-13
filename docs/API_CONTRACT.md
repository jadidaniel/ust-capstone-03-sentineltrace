# API Contract: Investigator UI ↔ Backend

Status: **draft for team agreement** · Owner: Member 4 (UI & DevOps)

The source of truth is [`contract/schemas.py`](../contract/schemas.py). The machine-readable spec is [`openapi.json`](openapi.json), generated from the mock. If you change a shape, change `schemas.py`, regenerate `openapi.json`, and tell the team.

## How it works

1. The UI sends every request with a login token: `Authorization: Bearer <token>`.
2. The backend works out who the user is and what they may see.
3. Investigators see **only their assigned accounts**. Compliance Officers see all of them.
4. Only a Compliance Officer can approve, edit, reject or file a SAR.

## Endpoints

| Method | Path | Who | What it does | Main errors |
|---|---|---|---|---|
| GET | `/health` | anyone | Whether Claude and Ollama are reachable | – |
| GET | `/cases` | logged in | Flagged accounts the user may see (`CaseSummary[]`) | 401 |
| GET | `/cases/{case_id}` | logged in | Findings, masked transactions, sanctions hits and the current draft (`CaseDetail`) | 401, 404 |
| POST | `/cases/{case_id}/investigate` | logged in | Runs the 3 agents and returns a `SARDraft` | 401, 404, 409 (a draft is already pending, approved or filed) |
| POST | `/cases/{case_id}/decision` | officer | `{"action": "approve" \| "edit" \| "reject", "sections"?, "comment"?}` → `SARDraft` | 403 (not an officer, or own draft), 409 (already decided or not grounded), 422 (edit not grounded) |
| POST | `/cases/{case_id}/file` | officer | Marks an **approved** SAR as filed and returns the export text (`FilingReceipt`). Nothing is sent to a regulator. | **403 unless approved** |
| GET | `/cases/{case_id}/audit` | logged in | Every action taken on the case (`AuditEvent[]`) | 401, 404 |

`case_id` is `CASE-<account_id>`, for example `CASE-ACC-9042`.

**Unassigned cases return 404, not 403.** An investigator can't even tell that another account's case exists.

## The SAR draft (what the UI shows)

| Field | Meaning |
|---|---|
| `sections.who/what/when/where/why` | The 5Ws narrative; each part cites txn_ids such as `T001` |
| `cited_txn_ids` | Every txn_id found in the narrative |
| `grounded`, `grounding_issues` | False with reasons if any cited ID or `$` amount isn't in the ledger |
| `provider` | `claude` or `ollama_fallback` |
| `fallback_reason` | Why Claude wasn't used (only set on fallback) |
| `requires_compliance_hitl` | **Always `true`**; the schema rejects anything else |
| `ai_generated`, `ai_label` | Always set; the UI must show the label |
| `status` | `pending_officer_approval` → `approved` / `rejected` → `filed` |
| `edited_by_officer`, `drafted_by`, `decided_by` | Who did what |

## Rules the real backend must keep

- The same masked data as the mock: no raw card numbers, IBANs, Aadhaar or SSN values in any response.
- An officer's edit is re-checked for groundedness before it's accepted.
- Every endpoint call writes an audit event (later an OTel span).
- `simulate_outage` is **mock-only**. The real API must not expose it. `GET /health` returns `simulated: true` on the mock only; the UI shows the "Simulate Claude outage" toggle only then.

## Mock server (for UI development)

```powershell
uvicorn ui.mock_api:app --port 8001 --reload
```

Open http://localhost:8001/docs to try it. Mock tokens:

| Token | User | Role | Can see |
|---|---|---|---|
| `mock-investigator-1` | analyst-1 | investigator | ACC-9042 |
| `mock-investigator-2` | analyst-2 | investigator | ACC-1177 |
| `mock-officer-1` | officer-1 | compliance_officer | all |

The transactions and findings in the mock are **real output** from `app/aml_engine.py`. Only the login and the narrative text are canned.

Contract tests: `pytest tests/test_api_contract.py`. The real backend must pass the same tests.

## Open points for the team

1. **Member 2:** add 1–2 transactions to near-matching sanctions names. Today the sanctions panel is always empty.
2. **Member 3:** the mock's amount check (`check_grounding` in `ui/mock_api.py`) can be reused for guardrail #20. Today the real `sar_assistant.py` checks IDs only.
3. **Member 1:** confirm the model string. The mock reports `claude-sonnet-4-5`.
