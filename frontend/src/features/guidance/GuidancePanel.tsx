import { Alert, Box, Paper, Typography } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { ApiError } from '../../api/client';
import { guidanceApi } from './guidanceApi';
import type { GuidanceStatus } from './types';

const STATUS_TEXT: Record<Exclude<GuidanceStatus, 'used'>, string> = {
  below_floor: 'No passage was similar enough to show.',
  no_query: 'No finding on this case maps to a known typology.',
  not_configured: 'Guidance retrieval is not turned on.',
  unavailable: 'Guidance is temporarily unavailable.',
};

/**
 * Passages of public regulatory guidance for the case's typologies, each with its source.
 * It is reference wording only: it generates no text and is never a source of transactions,
 * amounts or dates. Retrieval-only; no model is called.
 */
export function GuidancePanel({ caseId }: { caseId: string }) {
  const query = useQuery({
    queryKey: ['guidance', caseId],
    queryFn: () => guidanceApi.forCase(caseId),
    retry: false,
  });

  let body;
  if (query.isPending) {
    body = <Typography color="text.secondary">Loading guidance...</Typography>;
  } else if (query.error) {
    const status = query.error instanceof ApiError ? query.error.status : 0;
    body = (
      <Typography color="text.secondary">
        {status === 403 ? 'Your role does not allow viewing guidance for this case.' : STATUS_TEXT.unavailable}
      </Typography>
    );
  } else if (query.data.status !== 'used') {
    body = <Typography color="text.secondary">{STATUS_TEXT[query.data.status]}</Typography>;
  } else {
    body = (
      <Box component="ul" aria-label="Guidance passages" sx={{ listStyle: 'none', p: 0, m: 0, display: 'grid', gap: 2 }}>
        {query.data.passages.map((p) => (
          <Box component="li" key={`${p.doc_id}-${p.version}-${p.passage_id}`}>
            <Typography sx={{ fontWeight: 700 }}>{p.title}</Typography>
            <Typography sx={{ whiteSpace: 'pre-line' }}>{p.text}</Typography>
            <Typography variant="body2" color="text.secondary">
              Source: {p.source}. Licence: {p.usage_terms}. Document {p.doc_id}, version {p.version}, passage{' '}
              {p.passage_id}.
            </Typography>
          </Box>
        ))}
      </Box>
    );
  }

  return (
    <Paper variant="outlined" component="section" aria-labelledby="guidance-title" sx={{ p: 2, mt: 3 }}>
      <Typography variant="h2" id="guidance-title" sx={{ fontSize: '1.125rem', fontWeight: 700, mb: 1 }}>
        Guidance
      </Typography>
      <Alert severity="info" sx={{ mb: 2 }}>
        Reference wording from public guidance. It is not evidence: facts, amounts and dates come from the ledger only.
      </Alert>
      {body}
    </Paper>
  );
}
