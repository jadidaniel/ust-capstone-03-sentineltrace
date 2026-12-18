import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { KycAttribute } from '../api/kycApplications';
import { stubApi } from '../test/mockApi';
import { PhotoComparison, PhotoPreview } from './PhotoComparison';

const image: KycAttribute = {
  attribute: 'image',
  triggers_alert: true,
  status: 'match',
  matches: [{ entity_id: 'WL-002', list_name: 'Synthetic Subject', confidence: 0.91, score: 0.91, match_type: 'image' }],
  note: '',
};
const photo = new File([new Uint8Array(10)], 'face.png', { type: 'image/png' });

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

afterEach(() => vi.restoreAllMocks());

function stubUrls() {
  const create = vi.fn((blob: Blob) => `blob:${blob.size}-${Math.random()}`);
  const revoke = vi.fn();
  Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
  return { create, revoke };
}

describe('PhotoPreview', () => {
  it('shows the photo with alt text, removes it, and revokes the URL', () => {
    const { revoke } = stubUrls();
    const onRemove = vi.fn();
    const { unmount } = wrap(<PhotoPreview file={photo} onRemove={onRemove} />);

    expect(screen.getByAltText('Preview of the chosen customer photo')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove photo' }));
    expect(onRemove).toHaveBeenCalled();
    unmount();
    expect(revoke).toHaveBeenCalled();
  });

  it('renders nothing when object URLs are unavailable', () => {
    Object.assign(URL, { createObjectURL: undefined });
    wrap(<PhotoPreview file={photo} onRemove={() => undefined} />);
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });
});

describe('PhotoComparison', () => {
  it('shows both photos side by side with similarity, threshold, entity and a human-decides notice', async () => {
    stubUrls();
    const { calls } = stubApi(['Analyst'], {
      'GET /onboarding/watchlist-photo/WL-002': new Blob([new Uint8Array(8)], { type: 'image/png' }),
    });
    wrap(<PhotoComparison image={image} photo={photo} />);

    expect(await screen.findByAltText('Watchlist reference photo for Synthetic Subject')).toBeInTheDocument();
    expect(screen.getByAltText('Customer photo (uploaded)')).toBeInTheDocument();
    expect(screen.getByText(/Entity WL-002 \(Synthetic Subject\)\. Similarity 91%; match threshold 85%/)).toBeInTheDocument();
    expect(screen.getByText(/Compliance Officer must compare the photos and decide/)).toBeInTheDocument();
    expect(calls[0]?.credentials).toBe('same-origin');
    expect(calls[0]?.csrf).toBeNull(); // a GET carries no CSRF header
  });

  it('says so when the reference photo cannot be loaded', async () => {
    stubUrls();
    stubApi(['Analyst'], {});
    wrap(<PhotoComparison image={image} photo={photo} />);

    expect(await screen.findByText('Reference photo could not be loaded.')).toBeInTheDocument();
  });

  it('renders nothing and calls nothing without an image match', async () => {
    const { calls } = stubApi(['Analyst'], {});
    wrap(<PhotoComparison image={{ ...image, status: 'no_match', matches: [] }} photo={photo} />);

    await waitFor(() => expect(screen.queryByLabelText('Photo comparison')).not.toBeInTheDocument());
    expect(calls).toEqual([]);
  });
});
