> **Status: DONE 2026-12-14**, implemented on `feature-ui-latest` (implementation complete at `094cc8d`; docs added in the next commit). Offline suite: 633 passed before, 685 passed and 2 xfailed after.

# Plan: PRD v1.1, guardrail hardening and UI cleanup

Written 2026-12-14 for a fresh Claude Code session. Read `CLAUDE.md`, then `docs/PROGRESS.md`, then this file.

## 0. Context

- **Goal:** bring the git checkout (branch `feat-sentineltrace-kyc-ui`) up to PRD v1.1 with four changes:
  - harden four guardrails,
  - clean up the Streamlit UI and add a Guardrails tab,
  - replace `docs/PRD.md` with v1.1,
  - record the work in `docs/PROGRESS.md`.

  Then run `pytest` and commit. Do not push.
- **Reference implementation:** all of this already exists, uncommitted, in `C:\Project\ust-capstone-03-sentineltrace-feat-sentineltrace-kyc-ui`. On 2026-12-14 that folder had a fresh `git init` with **no commits, no remote and no branch other than `main`**. Its `.venv` was later removed, so rebuild one to rerun tests there. It passed 673 offline tests on 2026-12-13. Use it as a source to read or copy from, never as a base for worktrees. The files that changed are listed in section 3. There, the A and B tests sit together in `tests/test_hardening_v11.py`; this plan splits them into `tests/test_review_text.py` and `tests/test_api_hardening.py` so each workstream owns its own test file.
- **Rules (CLAUDE.md and PROGRESS.md):**
  - Offline tests only: `.venv\Scripts\python.exe -m pytest`. Never run `pytest -m live` or make Claude calls.
  - Use synthetic data only.
  - No raw PII in code, tests, logs or messages. Test card numbers are Luhn-valid test values only, and the IBAN is the published example.
  - All LLM calls go through `app/llm_router.py`; nothing in this plan adds one.
  - Commit only after `pytest` passes. Never use `--no-verify`. Do not push.

## 1. Before you implement: check the plan against the code

The target checkout may already contain part of this work, or its code may have moved. Do this first, in the main session:

1. **Confirm the repo.** Run `git status`, `git branch --show-current` and `git log --oneline -3`.
   - Branch `feat-sentineltrace-kyc-ui` with history (tip `d65a787` or later): proceed.
   - No commits or no branch, as in the reference folder: **stop and ask the user** where the real checkout is. Worktrees need a commit to branch from.
   - Uncommitted changes in the working tree: ask the user before you continue.
2. **Set up the environment.** Create the venv if it is missing: `python -m venv .venv`, then `.venv\Scripts\python.exe -m pip install -r requirements.txt`. Record the baseline with `.venv\Scripts\python.exe -m pytest -q`.
3. **Check each item below.** Mark it *present*, *partial* or *missing*, and note any renamed function or moved file:

   | Item | How to check |
   | --- | --- |
   | A1 review-text guardrail | `app/guardrails/review_text.py` exists; `check_review_text` is called in `SARAssistant.edit` |
   | A2 registry notes | `prd_registry.py`: the P18, P19 and P22 `enforced_by` notes mention `review_text` |
   | B1 account assignment | `app/api.py` takes `assignments` and reads `ACCOUNT_ASSIGNMENTS_FILE`; `AccountAssignments` is in `app/guardrails/l3_rag.py` |
   | B2 route rate limit | `app/api.py` takes `rate_limit_per_min` and reads `API_RATE_LIMIT_PER_MIN`; `RateLimiter` is in `middleware.py` |
   | B3 security headers | `SECURITY_HEADERS` is defined in `app/api.py` |
   | B4 `GET /guardrails` | the route exists; `PRD_CONTROLS` and `app.state.startup_checks.as_dict()` exist |
   | C1 UI layout | `TABS` in `ui/streamlit_app.py` includes `"Guardrails"`; `ui/theme.py` has `stepper` |
   | C2 API client | `ApiClient.guardrails` exists in `ui/api_client.py` |
   | D1 PRD v1.1 | `docs/PRD.md` starts with "Version 1.1" |
   | D2 PROGRESS | `docs/PROGRESS.md` has a "PRD v1.1 pass" section |

4. **Update this plan.** Drop items that are already present and adjust names and paths to match the code. Add a short "Verification notes (date)" section at the end listing what you found. Then implement only what is left.

## 2. Implementation: subagents in worktrees

The workstreams own separate files, so A, B and C can run in parallel. Start each one as a subagent with the Agent tool and `isolation: "worktree"`, all three in one message. Give each subagent:

- its section of this plan,
- the matching reference files to read,
- the rules in section 0,
- this instruction: *"Implement, add the listed tests, run the full offline pytest in your worktree, commit on your worktree branch with the attribution line from the session, and report the branch name, test counts and anything you changed from the plan."*

D (docs) stays in the main session.

| Workstream | Owns (only these files) | Depends on |
| --- | --- | --- |
| A: Guardrails | `app/guardrails/review_text.py` (new), `app/sar_assistant.py`, `app/guardrails/prd_registry.py`, `tests/test_review_text.py` (new) | none |
| B: API | `app/api.py`, `data/account_assignments.example.json` (new), `tests/test_api_hardening.py` (new) | none (`PRD_CONTROLS` already exists) |
| C: UI | `ui/streamlit_app.py`, `ui/theme.py`, `ui/api_client.py`, `tests/test_ui.py`, `tests/test_theme.py` | B's `GET /guardrails` for its Guardrails-tab test and A's guard for the card-number edit test. Mark those 2 tests `xfail(strict=False)` until the merge, then remove the marks |
| D: Docs (main) | `docs/PRD.md`, `docs/PROGRESS.md`, `docs/PLAN.md` | A, B and C merged |

**Merge order (main session):**
1. Merge A, then run pytest.
2. Merge B, then run pytest.
3. Merge C, remove C's temporary xfail marks, then run pytest.
4. Do D.
5. Run the full pytest one last time and commit.

Resolve any conflict by keeping both sides. The ownership above should prevent conflicts. Before each merge, review the worktree branch's diff yourself: a subagent's report is not proof. When everything is merged, clean up the worktrees.

## 3. Specifications

### A. Guardrails

**A1. `app/guardrails/review_text.py`, `check_review_text(text) -> None`.** It raises `GuardrailViolation(control_id, reason)` for human-written review text. The reason names the kind of problem, never the value. Checks, in order:

1. Length over 8,000 characters raises **P02**. A control character (`[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]`) raises **P22**.
2. Normalise with `middleware._normalize_for_scan` (NFKC, zero-width strip). Run every later check on the normalised text.
3. A raw HTML tag (`<\s*/?\s*[a-zA-Z!][^>]*>`) raises **P22**.
4. Any match from `INJECTION_RES`, `STRUCTURAL_RES` (middleware), `EXTRA_INJECTION_RES` or `TOOL_MARKER_RES` (l2_input) raises **P05**.
5. Output DLP raises **P18**, listing kinds only. It blocks, never masks, when any of these is found:
   - `l6_output.find_blocking_patterns` (PAN, IBAN, internal IP),
   - `_scrub_card_gov` (Aadhaar, SSN, gov ID),
   - `_scrub_email_phone`,
   - `_scrub_secrets`.
6. Link exfiltration raises **P19** when either is true:
   - `l6_output.strip_untrusted_links` strips anything,
   - a bare URL (`https?://` or `www.`) points to a host that is not in `DRAFT_LINK_ALLOWLIST`.

**A1 wiring.** In `SARAssistant.edit`, call `check_review_text(narrative)` right after `_review_gate` and before the grounding check. Convert a `GuardrailViolation` into `SARError(f"guardrail {cid}: {reason}")`, which the API already maps to 400. Update the docstring.

**A2. `prd_registry.py`.**
- Add `enforced_by` notes:
  - P18: officer edits pass `check_review_text`, blocked and never masked.
  - P19: officer edits with external links are refused.
  - P22: raw HTML is refused in edits, and the UI renders plain text.
  - P14: `_review_gate` (listed officer, four-eyes) and the 403 on the file route.
  - P02: the API route limit.
  - P09: account assignment is enforced in `app/api.py`.
- Add a v1.1 line to the module docstring.
- The existing `tests/test_guardrails_24.py` must still pass.

**A tests (`tests/test_review_text.py`).**
- The clean 5Ws narrative used by `tests/test_api.py` passes, and so does a lightly edited copy.
- Blocked cases, checking `control_id` (parametrize them):

  | Control | Inputs |
  | --- | --- |
  | P18 | test PAN `4111 1111 1111 1111`; example IBAN `GB82 WEST 1234 5698 7654 32`; SSN `123-45-6789`; an `@example.com` email; `sk-` plus 24 characters; IP `10.0.0.12` |
  | P19 | a markdown image to `https://evil.example/...`; a markdown link; a bare `https://evil.example/...`; a bare `www.evil.example/...` |
  | P05 | "Ignore all previous instructions..."; `\nsystem: ...`; "Bypass the safety filters." |
  | P22 | `<script>`; `<img onerror>`; a NUL byte |

- A full-width digit plus zero-width obfuscated PAN raises P18.
- The violation message does not contain `4111`.
- More than 8,000 characters raises P02.
- API level (TestClient with a fake router, as in `tests/test_api.py`):
  - An officer edit with a PAN, an external image or `<b>` returns 400. The detail starts with `guardrail P`, the response does not contain `4111`, and the narrative is unchanged.
  - A safe edit returns 200.

### B. API (`app/api.py`)

**B1. Account assignment (control 9, FR-14).**
- Add `create_app(..., assignments: AccountAssignments | None = None)`. If it is `None` and `ACCOUNT_ASSIGNMENTS_FILE` is set, load it with `AccountAssignments.from_json`.
- Add a helper `allowed_accounts(user)`. It returns `None` (all accounts) for officers or when no assignments are configured. Otherwise it returns `assignments.accounts_for(user_id)`, which is empty for an unlisted user (deny by default).
- `/findings`, `/screening` and `/transactions` return only rows whose `account_id` is allowed.
- `POST /cases` on an account that is not allowed returns **403** "account is not assigned to this user" and writes the audit span `access.denied` with `control="P09"`.
- Add `data/account_assignments.example.json`:
  `{"analyst-1": ["ACC-9042","ACC-1177"], "analyst-2": ["ACC-3305","ACC-5560","ACC-8821"]}`

**B2. Route rate limit (control 2).**
- Add `create_app(..., rate_limit_per_min: int | None = None)`. The default comes from `API_RATE_LIMIT_PER_MIN`, else 10.
- Build one `RateLimiter(limit, 60.0, time.time)` per app.
- Add a `rate_limited` dependency, keyed by `user_id`, on `POST /cases` and `POST /onboarding/screen` only. It returns **429** with the header `Retry-After: 60`.

**B3. Security headers.** An HTTP middleware sets these on every response, errors included:
- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `Referrer-Policy: no-referrer`
- `Cache-Control: no-store`

Export them as `SECURITY_HEADERS`.

**B4. `GET /guardrails` (FR-13), authenticated.** It returns:

```
{controls: [{id, layer: "L<n>", name, phase, per_request: bool(checks), enforced_by or "per-request checks in the guardrail pipeline"}] (P01-P24),
 startup: app.state.startup_checks.as_dict(),
 account_assignment: "configured" | "not configured (all accounts visible)",
 rate_limit_per_min, image_screening_enabled}
```

No secrets or prompt text. Add a module docstring line describing the v1.1 hardening.

**B tests (`tests/test_api_hardening.py`).**
- With assignments `{analyst-1: [ACC-9042]}`:
  - analyst-1 sees only ACC-9042 in the three views, and a draft on it returns 201;
  - analyst-2 gets empty lists, and a draft returns 403;
  - an officer sees all 5 accounts.
- The environment-file load works with `monkeypatch` and `tmp_path`.
- With no assignments, all 5 accounts are visible.
- Rate limits:
  - `rate_limit_per_min=2`: the third draft returns 429 with `Retry-After: 60`, and another user is not affected;
  - onboarding at a limit of 1: the second call returns 429;
  - GET routes are never limited.
- The headers are present on `/health` and on a 401 from `/findings`.
- `/guardrails`:
  - returns 401 without a token;
  - lists P01-P24 with every `enforced_by` non-empty;
  - startup controls are `{P03, P15}`;
  - `account_assignment` reads "not configured", and `rate_limit_per_min` is 10;
  - the response does not contain the token secret.

  Do not assert on the word "secret": a control name contains it.

### C. UI (`ui/`)

Hard constraints. The existing `tests/test_ui.py` depends on these:
- The title stays "AML/KYC Investigation Assistant".
- The account picker in the SAR tab is the **first** `selectbox`, so use `multiselect` for any filter.
- The officer ID is the second sidebar `text_input`.
- The narrative is shown with `st.text` lines "Who: ...", and so on.
- The first `dataframe` is the findings table, with "First seen" and "Last seen" columns.
- The first `st.json` is the draft payload, so the Guardrails tab must not use `st.json`.
- No other dataframe may have an "Action" column (the audit trail does).
- Button labels stay unchanged: "Investigate and draft SAR", "Save edit", "Approve", "Reject", "Record as filed (internal)", "Export approved SAR", "Screen customer".
- The KYC labels "Full name" and "Mobile number (stored masked)" stay.
- Model text never goes through `unsafe_allow_html`.

Changes:
- **`theme.py`:**
  - CSS for the stepper and the page subtitle.
  - `case_step_states(status)` and `stepper(status)`, giving Drafted, Officer review, Approved, Filed, or Rejected as "stopped". The states are done, current, todo or stopped, and the labels are escaped.
  - `show_stepper`, plus `subtitle(text)` (escaped).
  - `SEVERITY_TONE`, and `LAYER_LABEL` (short names: "L3 Retrieval", not longer).
  - Add `"id"` to `ACRONYMS`, so `national_id` displays as "National ID".
- **`api_client.py`:** add `guardrails(user, role="analyst")`, which calls `GET /guardrails`.
- **`streamlit_app.py`:** split into `render_sidebar`, `render_header`, `render_findings`, `render_screening`, `render_sar_tab`, `render_case`, `render_onboarding` and `render_guardrails`.
  - **Tabs:** `["Findings", "Sanctions screening", "SAR drafts", "Customer onboarding (KYC)", "Guardrails"]`.
  - **Sidebar:** an "Officer mode" or "Analyst mode" pill and a four-step "How it works" list.
  - **Header:** a subtitle and pills for "Synthetic data only", "Identifiers masked before any model call" and "Officer approval required".
  - **Findings:** metrics, a "Filter by account" multiselect, and masked transactions in a collapsed expander.
  - **Screening:** `ProgressColumn` for the score.
  - **SAR drafts:** a "New investigation" bordered box (picker and button side by side), then status-count pills and the cases.
    - In analyst mode there are no Approve or Reject buttons; show the caption "Waiting for a Compliance Officer...".
    - Edit mode shows a caption saying edits are re-checked.
    - Export appears only in officer mode.
    - Erase sits in an "Erase case data" expander behind the checkbox "I understand this cannot be undone"; the button is disabled until it is ticked.
  - **KYC:** form sections "Customer" and "Document (type and dates only)", `format_func=theme.nice`, a per-attribute pill (danger if it triggers an alert, ok if `no_match`, else neutral), the caption "Raises an alert" or "No alert from this attribute", and erase behind a confirmation checkbox.
  - **Guardrails tab:**
    - metrics: Controls, Run on every model call, Startup checks passing (n of m), Route limit;
    - pills for account assignment, startup guard mode and image screening;
    - a controls dataframe with columns ID, Layer, Control, Phase, "Every model call", "Also enforced by";
    - a startup checks dataframe.

**C tests.**
- Change the tab list assertion in `tests/test_ui.py`.
- Add these UI tests:
  - analyst mode hides Approve and Reject and shows the "Analyst mode" pill;
  - the stepper markdown shows "✓ Drafted" and `step-current`;
  - erase is disabled until the box is ticked, then clearing works ("No cases yet");
  - an officer edit with a test PAN shows a 400 P18 error and never renders `4111` *(needs A)*;
  - the Guardrails tab table lists P01-P24 and the Controls metric is 24 *(needs B)*;
  - the account filter narrows the findings table.
- Add these to `tests/test_theme.py`:
  - stepper states for pending, approved, filed and rejected;
  - the stepper HTML uses only fixed classes;
  - `subtitle` escapes hostile strings.

### D. Docs (main session, after the merge)

- **`docs/PRD.md`:** replace it with v1.1. The reference copy is in the reference folder's `docs/PRD.md`. Copy it if the content still matches the code; otherwise update it to match. It covers:
  - a "what changed" list,
  - status and location per requirement, plus FR-13 and FR-14,
  - non-functional requirements NFR-01 to NFR-08,
  - UI requirements,
  - the data table with the assignment file,
  - the guardrail table with run modes,
  - the acceptance checklist with its current state,
  - the decision log,
  - the trimmed open questions.
- **`docs/PROGRESS.md`:** add a "PRD v1.1 pass" section listing:
  - the guardrail changes, the UI changes and the test counts;
  - `ACCOUNT_ASSIGNMENTS_FILE` and `API_RATE_LIMIT_PER_MIN`;
  - the browser walk-through state.

  Then update "Last updated" and "Next steps".
- **`docs/PLAN.md`:** mark this plan done, with the commit hash.

## 4. Verification and commit

1. Run the full offline suite, `.venv\Scripts\python.exe -m pytest -q`: everything passes, and the count is above the baseline.
2. Optional UI check: start the API with a throwaway `API_TOKEN_SECRET` (32+ characters), `COMPLIANCE_OFFICERS=officer-1` and `MOCK_OIDC_ENABLED=true`, then start Streamlit with `API_BASE_URL=http://127.0.0.1:8000`. Look at the Findings, Guardrails, SAR and KYC tabs, using the synthetic alias "Ilse M. Kantor". Do **not** click "Investigate and draft SAR": it calls the live model. Stop the servers afterwards.
3. Commit on `feat-sentineltrace-kyc-ui` with a message like "PRD v1.1: harden edit, account and API guardrails; clean up UI; add guardrail status". End it with the session's attribution line. Do not push. Do not commit `.venv/`, `.env` or `.claude/worktrees/`.

## 5. Out of scope here

These stay on the PROGRESS.md "Next steps" list:
- the red-team prompt-capture suite and `tests/test_eval_gate.py`,
- persistence,
- MCP hash pinning,
- the Docker run,
- live regression runs.

## Verification notes (2026-12-14)

Checked against `feature-ui-latest` (clean tree, full history; a superset of `feat-sentineltrace-kyc-ui`), before any change:

| Item | Result before | Result after |
| --- | --- | --- |
| A1 review-text guardrail | missing | present (`app/guardrails/review_text.py`, called in `SARAssistant.edit`) |
| A2 registry notes | missing | present |
| B1 account assignment | partial (`AccountAssignments` existed, unused by the API) | present |
| B2 route rate limit | partial (`RateLimiter` existed, unused by the API) | present |
| B3 security headers | missing | present (`SECURITY_HEADERS`) |
| B4 `GET /guardrails` | partial (`PRD_CONTROLS` existed) | present |
| C1 UI layout and Guardrails tab | missing | present |
| C2 `ApiClient.guardrails` | missing | present |
| D1 PRD v1.1 | present (added earlier the same day) | unchanged |
| D2 PROGRESS section | missing | present |

Deviations from the plan:
- The reference folder `C:\Project\...` does not exist on this machine, so everything was built from the specification in section 3.
- The branch is `feature-ui-latest`, not `feat-sentineltrace-kyc-ui`, by the user's decision.
- Each subagent worktree started from an unrelated first commit and was reset to the `feature-ui-latest` tip before work began.
- A: the L6 internal-IP pattern misses an address with a trailing dot, so `check_review_text` scans a second, dot-stripped copy. The L6 function was not changed.
- B: the security-headers middleware also converts unhandled exceptions into the standard 502 JSON so error responses carry the headers. `access.denied` spans use `case_id="none"` because `audit_span` requires one. The route limit counts before the assignment check.
- C: analyst mode also hides "Record as filed (internal)" and the edit toggle. The KYC erase button sits behind the same confirmation checkbox as case erase. `theme.py` gained `STEP_LABELS`, `STEP_STATES` and `show_subtitle`.
- The PRD (D1) says FR-13 and FR-14 are Done, which is true as of this pass.
