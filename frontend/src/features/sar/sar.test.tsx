import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../api/client';
import { stubApi } from '../../test/mockApi';
import { renderApp } from '../../test/renderApp';
import { DraftFailurePanel } from './DraftFailurePanel';
import { etagFor } from './sarApi';
import { sarErrorText } from './sarMessages';
import type { JobFailure, SarDraft, SarJob } from './types';

// Synthetic data only. IDs are invented.
const CASE_ID = '11111111-1111-4111-8111-111111111111';
const DRAFT_ID = '22222222-2222-4222-8222-222222222222';
const JOB_ID = '33333333-3333-4333-8333-333333333333';

function job(overrides: Partial<SarJob> = {}): SarJob {
  return {
    id: JOB_ID,
    case_id: CASE_ID,
    status: 'queued',
    progress: 0,
    attempts: 0,
    draft_id: null,
    failure: null,
    created_at: '2026-12-17T09:00:00Z',
    updated_at: '2026-12-17T09:00:00Z',
    ...overrides,
  };
}

function draft(overrides: Partial<SarDraft> = {}): SarDraft {
  return {
    id: DRAFT_ID,
    case_id: CASE_ID,
    status: 'pending_officer_approval',
    requires_compliance_hitl: true,
    ai_generated: true,
    ai_label: 'AI-generated content: verify before relying on it.',
    prompt_id: 'sar_5ws_draft',
    prompt_version: '2026-12-17.1',
    provider: 'claude',
    provider_label: 'claude',
    model_id: 'claude-sonnet-5-gama',
    current_version_no: 1,
    current_version_hash: 'a'.repeat(64),
    sections: {
      who: 'The holder of the reviewed account.',
      what: 'Three cash deposits (T001, T002, T003).',
      when: 'Between 2026-11-02 and 2026-11-04.',
      where: 'Branch channel deposits (T001).',
      why: 'Consistent with structuring (T002, T003).',
    },
    narrative: 'Who: The holder of the reviewed account.',
    cited_txn_ids: ['T001', 'T002', 'T003'],
    decision: null,
    filing: null,
    legal_hold: false,
    retain_until: '2031-12-17T09:00:00Z',
    created_at: '2026-12-17T09:00:00Z',
    ...overrides,
  };
}

const failure = (overrides: Partial<JobFailure> = {}): JobFailure => ({
  code: 'incomplete_sections',
  message: 'The draft is still missing sections after one retry.',
  missing_sections: ['where', 'why'],
  control_id: null,
  partial_text: 'Who: holder (T001).\nWhat: deposits (T002).',
  ...overrides,
});

describe('draft failure panel', () => {
  it('names the missing sections and shows the partial text read-only, never as a draft', () => {
    render(<DraftFailurePanel failure={failure()} />);

    expect(screen.getByRole('alert')).toHaveTextContent('The draft is missing sections');
    expect(screen.getByRole('list', { name: 'Missing sections' })).toHaveTextContent('Where');
    expect(screen.getByRole('list', { name: 'Missing sections' })).toHaveTextContent('Why');
    expect(screen.getByTestId('partial-text')).toHaveTextContent('Who: holder (T001).');
    expect(screen.getByText('Partial model output (read-only, not a draft)')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /approve|export|file/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('shows the guardrail that blocked a draft', () => {
    render(
      <DraftFailurePanel
        failure={failure({ code: 'guardrail_blocked', control_id: 'P20', missing_sections: [], partial_text: null })}
      />,
    );

    expect(screen.getByText('A safety guardrail blocked the draft')).toBeInTheDocument();
    expect(screen.getByText('Blocked by guardrail P20.')).toBeInTheDocument();
  });

  it('offers a retry only when the caller supplies one', () => {
    const retry = vi.fn();
    const { rerender } = render(<DraftFailurePanel failure={failure()} />);
    expect(screen.queryByRole('button', { name: 'Start drafting again' })).not.toBeInTheDocument();

    rerender(<DraftFailurePanel failure={failure()} onRetry={retry} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start drafting again' }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it('renders model text as text, not markup', () => {
    render(<DraftFailurePanel failure={failure({ partial_text: '<img src=x onerror=alert(1)>' })} />);

    expect(screen.getByTestId('partial-text').textContent).toBe('<img src=x onerror=alert(1)>');
    expect(document.querySelector('img')).toBeNull();
  });
});

describe('SAR error messages', () => {
  it('turns rule codes into sentences without echoing values', () => {
    expect(sarErrorText(new ApiError(422, 'narrative:unknown_txn_id'))).toBe(
      'A transaction ID in the text is not in the ledger.',
    );
    expect(sarErrorText(new ApiError(422, 'narrative:missing_sections; missing.why:section_missing'))).toContain(
      'why: This part is missing.',
    );
    expect(sarErrorText(new ApiError(422, 'narrative:guardrail_p05'))).toBe('Guardrail P05 refused this text.');
    expect(sarErrorText(new ApiError(403, 'authorization:four_eyes'))).toContain('another officer must approve');
    expect(sarErrorText(new ApiError(412))).toContain('Reload it');
    expect(sarErrorText(new ApiError(0))).toBe('The API could not be reached.');
  });

  it('uses the quoted version number as the ETag', () => {
    expect(etagFor({ current_version_no: 3 })).toBe('"3"');
  });
});

describe('Drafting job panel (route /cases/:caseId/sar/new)', () => {
  it('starts a job with an idempotency key and shows the failure panel when the job fails', async () => {
    const { fetchMock } = stubApi(['Analyst'], {
      [`POST /cases/${CASE_ID}/sar-drafts`]: [202, job()],
      [`GET /sar-jobs/${JOB_ID}`]: job({ status: 'failed', progress: 60, failure: failure() }),
    });
    renderApp(`/cases/${CASE_ID}/sar/new`);

    fireEvent.click(await screen.findByRole('button', { name: 'Start drafting' }));

    expect(await screen.findByText('The draft is missing sections')).toBeInTheDocument();
    const post = fetchMock.mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === 'POST');
    expect(new Headers((post?.[1] as RequestInit).headers).get('Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('shows progress while the job runs', async () => {
    stubApi(['Analyst'], {
      [`POST /cases/${CASE_ID}/sar-drafts`]: [202, job()],
      [`GET /sar-jobs/${JOB_ID}`]: job({ status: 'running', progress: 60 }),
    });
    renderApp(`/cases/${CASE_ID}/sar/new`);

    fireEvent.click(await screen.findByRole('button', { name: 'Start drafting' }));

    expect(await screen.findByText('Drafting: 60%')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'Drafting progress' })).toHaveAttribute('aria-valuenow', '60');
  });

  it('opens the editor when the job succeeds', async () => {
    stubApi(['Analyst'], {
      [`POST /cases/${CASE_ID}/sar-drafts`]: [202, job()],
      [`GET /sar-jobs/${JOB_ID}`]: job({ status: 'succeeded', progress: 100, draft_id: DRAFT_ID }),
      [`GET /sar-drafts/${DRAFT_ID}`]: draft(),
    });
    const { router } = renderApp(`/cases/${CASE_ID}/sar/new`);

    fireEvent.click(await screen.findByRole('button', { name: 'Start drafting' }));

    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/sar/${DRAFT_ID}`));
    expect(await screen.findByText('Narrative (version 1)')).toBeInTheDocument();
  });

  it('explains a refused start (case not assigned)', async () => {
    stubApi(['Analyst'], {
      [`POST /cases/${CASE_ID}/sar-drafts`]: [403, { detail: 'authorization:case_not_assigned' }],
    });
    renderApp(`/cases/${CASE_ID}/sar/new`);

    fireEvent.click(await screen.findByRole('button', { name: 'Start drafting' }));

    expect(await screen.findByText('This case is not assigned to you.')).toBeInTheDocument();
  });
});

describe('SAR editor (route /cases/:caseId/sar/:draftId)', () => {
  const path = `/cases/${CASE_ID}/sar/${DRAFT_ID}`;

  it('shows the AI label, provenance and the human-review requirement', async () => {
    stubApi(['Analyst'], { [`GET /sar-drafts/${DRAFT_ID}`]: draft() });
    renderApp(path);

    expect(await screen.findByRole('heading', { level: 1, name: 'SAR editor' })).toBeInTheDocument();
    expect(await screen.findByText(/AI-generated content: verify before relying on it\./)).toBeInTheDocument();
    expect(screen.getByText('Prompt version: 2026-12-17.1')).toBeInTheDocument();
    expect(screen.getByText('Model: claude-sonnet-5-gama')).toBeInTheDocument();
    expect(screen.getByText('Cited transactions: T001, T002, T003')).toBeInTheDocument();
    expect(screen.getByText('Awaiting officer review')).toBeInTheDocument();
  });

  it('hides review actions from an analyst', async () => {
    stubApi(['Analyst'], { [`GET /sar-drafts/${DRAFT_ID}`]: draft() });
    renderApp(path);

    await screen.findByText('Narrative (version 1)');
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
    expect(screen.getByText('Waiting for a Compliance Officer to review this draft.')).toBeInTheDocument();
  });

  it('sends the edit with If-Match set to the current version', async () => {
    const { fetchMock } = stubApi(['Analyst'], {
      [`GET /sar-drafts/${DRAFT_ID}`]: draft(),
      [`POST /sar-drafts/${DRAFT_ID}/versions`]: [201, draft({ current_version_no: 2 })],
    });
    renderApp(path);

    fireEvent.click(await screen.findByRole('button', { name: 'Edit narrative' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save new version' }));

    expect(await screen.findByText('Narrative (version 2)')).toBeInTheDocument();
    const post = fetchMock.mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === 'POST');
    expect(new Headers((post?.[1] as RequestInit).headers).get('If-Match')).toBe('"1"');
  });

  it('tells the user to reload after a stale write (412)', async () => {
    stubApi(['Analyst'], {
      [`GET /sar-drafts/${DRAFT_ID}`]: draft(),
      [`POST /sar-drafts/${DRAFT_ID}/versions`]: [412, { detail: 'if_match:stale' }],
    });
    renderApp(path);

    fireEvent.click(await screen.findByRole('button', { name: 'Edit narrative' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save new version' }));

    expect(await screen.findByText(/Someone else changed this draft/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload draft' })).toBeInTheDocument();
  });

  it('shows why an edit was refused by the grounding gate', async () => {
    stubApi(['Analyst'], {
      [`GET /sar-drafts/${DRAFT_ID}`]: draft(),
      [`POST /sar-drafts/${DRAFT_ID}/versions`]: [422, { detail: 'narrative:ungrounded_amount' }],
    });
    renderApp(path);

    fireEvent.click(await screen.findByRole('button', { name: 'Edit narrative' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save new version' }));

    expect(await screen.findByText('An amount in the text is not in the ledger.')).toBeInTheDocument();
  });

  it('lets an officer approve and explains a four-eyes refusal', async () => {
    const { calls } = stubApi(['Compliance Officer'], {
      [`GET /sar-drafts/${DRAFT_ID}`]: draft(),
      [`POST /sar-drafts/${DRAFT_ID}/approvals`]: [403, { detail: 'authorization:four_eyes' }],
    });
    renderApp(path);

    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }));

    expect(await screen.findByText(/another officer must approve/)).toBeInTheDocument();
    expect(calls.find((c) => c.path.endsWith('/approvals'))?.body).toEqual({ decision: 'approved' });
  });

  it('offers filing and export only after approval, and says nothing is transmitted', async () => {
    stubApi(['Compliance Officer'], {
      [`GET /sar-drafts/${DRAFT_ID}`]: draft({
        status: 'approved',
        decision: {
          decision: 'approved',
          approver_id: 'officer-1',
          sar_version_id: 'v1',
          decided_at: '2026-12-17T10:00:00Z',
        },
      }),
    });
    renderApp(path);

    expect(await screen.findByRole('button', { name: 'Record internal filing decision' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Export JSON' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  });

  it('shows the version diff in the history', async () => {
    stubApi(['Analyst'], {
      [`GET /sar-drafts/${DRAFT_ID}`]: draft({ current_version_no: 2 }),
      [`GET /sar-drafts/${DRAFT_ID}/versions`]: [
        {
          id: 'v1', version_no: 1, author_id: 'analyst-1', content_hash: 'a'.repeat(64),
          narrative: 'x', diff: '', created_at: '2026-12-17T09:00:00Z',
        },
        {
          id: 'v2', version_no: 2, author_id: 'officer-1', content_hash: 'b'.repeat(64),
          narrative: 'y', diff: '-Why: old\n+Why: new', created_at: '2026-12-17T09:30:00Z',
        },
      ],
    });
    renderApp(path);

    fireEvent.click(await screen.findByText('Version history'));

    expect(await screen.findByText('Version 2 by officer-1')).toBeInTheDocument();
    expect(screen.getByText(/\+Why: new/)).toBeInTheDocument();
  });

  it('shows an error when the draft is not visible', async () => {
    stubApi(['Analyst'], { [`GET /sar-drafts/${DRAFT_ID}`]: [404, { detail: '' }] });
    renderApp(path);

    expect(await screen.findByText('This draft does not exist or is not visible to you.')).toBeInTheDocument();
  });
});
