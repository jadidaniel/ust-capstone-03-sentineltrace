import { Alert, Box, Button, LinearProgress, Typography } from '@mui/material';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useEffect, useState } from 'react';
import { ErrorNotice } from '../../components/Notice';
import { DraftFailurePanel } from './DraftFailurePanel';
import { sarApi } from './sarApi';
import { sarErrorText } from './sarMessages';

const POLL_MS = 1500;
const STATUS_TEXT: Record<string, string> = {
  queued: 'Queued',
  running: 'Drafting',
  succeeded: 'Done',
  failed: 'Failed',
};

/** Starts a drafting job for a case, shows its progress, and opens the editor when it succeeds. */
export function DraftingJobPanel({ caseId }: { caseId: string }) {
  const navigate = useNavigate();
  const [jobId, setJobId] = useState<string | null>(null);

  const start = useMutation({
    // A new key per click: a retry after a failure must create a new job, not replay the old one.
    mutationFn: () => sarApi.startDrafting(caseId, crypto.randomUUID()),
    onSuccess: (job) => setJobId(job.id),
  });

  const jobQuery = useQuery({
    queryKey: ['sar-job', jobId],
    queryFn: () => sarApi.job(jobId as string),
    enabled: jobId !== null,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === 'queued' || status === 'running' ? POLL_MS : false;
    },
  });
  const job = jobQuery.data;

  useEffect(() => {
    if (job?.status === 'succeeded' && job.draft_id) {
      void navigate({
        to: '/cases/$caseId/sar/$draftId',
        params: { caseId, draftId: job.draft_id },
        replace: true,
      });
    }
  }, [job?.status, job?.draft_id, caseId, navigate]);

  const working = start.isPending || job?.status === 'queued' || job?.status === 'running';

  return (
    <Box>
      <Typography color="text.secondary" sx={{ mt: 0.5, mb: 2 }}>
        The draft is written in the background from the verified findings only. A Compliance Officer
        must approve it. Nothing is sent to a regulator.
      </Typography>

      {!job && (
        <Button variant="contained" disabled={working} onClick={() => start.mutate()}>
          Start drafting
        </Button>
      )}
      {start.error && <Alert severity="error" sx={{ mt: 2 }}>{sarErrorText(start.error)}</Alert>}
      <ErrorNotice error={jobQuery.error} />

      {job && (job.status === 'queued' || job.status === 'running') && (
        <Box sx={{ mt: 2 }} role="status" aria-live="polite">
          <Typography>
            {STATUS_TEXT[job.status]}: {job.progress}%
          </Typography>
          <LinearProgress
            variant="determinate"
            value={job.progress}
            aria-label="Drafting progress"
            sx={{ mt: 1 }}
          />
        </Box>
      )}

      {job?.status === 'failed' && job.failure && (
        <DraftFailurePanel
          failure={job.failure}
          retrying={working}
          onRetry={() => {
            setJobId(null);
            start.mutate();
          }}
        />
      )}
    </Box>
  );
}
