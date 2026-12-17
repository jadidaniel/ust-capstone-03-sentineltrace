import { Box, Button, Paper, Typography } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { api } from '../api/endpoints';
import { ErrorNotice, StatusChip } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import { caseStatus, statusLabel, statusTone } from '../lib/format';
import { SCREENS } from '../routes/screens';

export function CasesPage() {
  usePageTitle(SCREENS.cases.title);
  const navigate = useNavigate();
  const { data, error, isSuccess } = useQuery({ queryKey: ['cases'], queryFn: api.cases });
  const cases = [...(data ?? [])].reverse();

  return (
    <Box component="section" aria-labelledby="page-title">
      <Typography variant="h1" id="page-title">
        {SCREENS.cases.title}
      </Typography>
      <Typography color="text.secondary" sx={{ mt: 0.5, mb: 2 }}>
        AI-drafted SAR narratives. Each one needs a Compliance Officer's approval before it can be exported.
      </Typography>

      <ErrorNotice error={error} />
      {isSuccess && cases.length === 0 && (
        <Typography>No cases yet. Pick a flagged account on the Alerts screen and draft one.</Typography>
      )}

      {cases.map((c) => (
        <Paper key={c.case_id} variant="outlined" sx={{ p: 2, mb: 2 }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 2, flexWrap: 'wrap' }}>
            <Box>
              <Typography sx={{ fontWeight: 700 }}>
                {c.case_id} · account {c.account_id}
              </Typography>
              <Typography variant="body2" color="text.secondary">
                Drafted via {c.payload.provider} in {c.elapsed_s} s · drafted by {c.payload.drafted_by}
              </Typography>
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
              <StatusChip label={statusLabel(caseStatus(c))} tone={statusTone(caseStatus(c))} />
              <Button
                variant="outlined"
                size="small"
                aria-label={`Open case ${c.case_id}`}
                onClick={() => void navigate({ to: '/cases/$caseId', params: { caseId: c.case_id } })}
              >
                Open case
              </Button>
            </Box>
          </Box>
        </Paper>
      ))}
    </Box>
  );
}
