import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, it } from 'vitest';
import { stubApi } from '../../test/mockApi';
import { DraftGuidanceNote } from './DraftGuidanceNote';
import { GuidancePanel } from './GuidancePanel';
import type { GuidancePanelData } from './types';

// Synthetic data only. IDs and text are invented fixtures.
const CASE_ID = '11111111-1111-4111-8111-111111111111';
const PATH = `GET /cases/${CASE_ID}/guidance`;

const used: GuidancePanelData = {
  status: 'used',
  passages: [
    {
      doc_id: 'typology-structuring',
      version: 2,
      passage_id: 'typology-structuring#p01',
      title: 'Structuring',
      source: 'Project fixture source',
      usage_terms: 'Project-authored, internal use (fixture)',
      text: 'Structuring means keeping deposits under a reporting threshold.',
      score: 0.71,
    },
  ],
};

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <GuidancePanel caseId={CASE_ID} />
    </QueryClientProvider>,
  );
}

describe('guidance panel', () => {
  it('shows each passage with its source, licence, document, version and passage ID', async () => {
    stubApi(['Analyst'], { [PATH]: used });
    renderPanel();

    const list = await screen.findByRole('list', { name: 'Guidance passages' });
    expect(list).toHaveTextContent('Structuring means keeping deposits under a reporting threshold.');
    expect(list).toHaveTextContent('Source: Project fixture source');
    expect(list).toHaveTextContent('Licence: Project-authored, internal use (fixture)');
    expect(list).toHaveTextContent('Document typology-structuring, version 2, passage typology-structuring#p01');
    expect(screen.getByText(/It is not evidence/)).toBeInTheDocument();
  });

  it('only reads: it makes one GET and never posts to a model route', async () => {
    const { calls } = stubApi(['Analyst'], { [PATH]: used });
    renderPanel();
    await screen.findByRole('list', { name: 'Guidance passages' });

    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([PATH]);
  });

  it('says so when nothing was similar enough', async () => {
    stubApi(['Analyst'], { [PATH]: { status: 'below_floor', passages: [] } });
    renderPanel();

    expect(await screen.findByText('No passage was similar enough to show.')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Guidance passages' })).not.toBeInTheDocument();
  });

  it('says retrieval is off when it is not configured', async () => {
    stubApi(['Analyst'], { [PATH]: { status: 'not_configured', passages: [] } });
    renderPanel();

    expect(await screen.findByText('Guidance retrieval is not turned on.')).toBeInTheDocument();
  });

  it('explains a refused role and a failed call without a stack of detail', async () => {
    stubApi(['Analyst'], { [PATH]: [403, { detail: 'case_not_assigned' }] });
    renderPanel();
    await waitFor(() =>
      expect(screen.getByText('Your role does not allow viewing guidance for this case.')).toBeInTheDocument(),
    );
  });

  it('shows a quiet unavailable note when the API answers 404', async () => {
    stubApi(['Analyst'], {});
    renderPanel();
    expect(await screen.findByText('Guidance is temporarily unavailable.')).toBeInTheDocument();
  });
});

describe('draft guidance note', () => {
  it('lists the passages the model was shown', () => {
    render(
      <DraftGuidanceNote
        guidance={{
          status: 'used',
          passages: [{ doc_id: 'typology-structuring', version: 1, passage_id: 'typology-structuring#p01' }],
        }}
      />,
    );
    expect(screen.getByText(/typology-structuring v1 \(typology-structuring#p01\)/)).toBeInTheDocument();
  });

  it('says when no guidance was added', () => {
    render(<DraftGuidanceNote guidance={{ status: 'below_floor', passages: [] }} />);
    expect(screen.getByText('Guidance: none was added (below floor).')).toBeInTheDocument();
  });

  it('treats a draft from before guidance existed as having none', () => {
    render(<DraftGuidanceNote guidance={undefined} />);
    expect(screen.getByText('Guidance: none was added to the prompt.')).toBeInTheDocument();
  });
});
