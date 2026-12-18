import {
  Alert,
  Box,
  Button,
  CircularProgress,
  FormControl,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';
import { kycApplications, type KycListFilters } from '../api/kycApplications';
import { ErrorNotice, StatusChip } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import { nice } from '../lib/format';
import { SCREENS } from '../routes/screens';
import type { StatusTone } from '../theme/tokens';

type AlertFilter = 'all' | 'yes' | 'no';
type DecisionFilter = 'all' | 'pending' | 'clear' | 'escalate';

const ATTRIBUTE_TONE: Record<string, StatusTone> = {
  clear: 'ok',
  ok: 'ok',
  verified: 'ok',
  alert: 'danger',
  hit: 'danger',
  mismatch: 'danger',
  review: 'warn',
  pending: 'warn',
  skipped: 'neutral',
  not_checked: 'neutral',
};

const DECISION_TONE: Record<string, StatusTone> = { pending: 'warn', clear: 'ok', escalate: 'danger' };

function formatCreated(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toISOString().replace('T', ' ').slice(0, 16) + ' UTC';
}

export function KycListPage() {
  usePageTitle(SCREENS.kyc.title);
  const navigate = useNavigate();
  const [alertFilter, setAlertFilter] = useState<AlertFilter>('all');
  const [decisionFilter, setDecisionFilter] = useState<DecisionFilter>('all');

  const filters: KycListFilters = {
    alert: alertFilter === 'all' ? undefined : alertFilter === 'yes',
    decision: decisionFilter === 'all' ? undefined : decisionFilter,
  };
  const { data, error, isSuccess, isPending } = useQuery({
    queryKey: ['kyc', 'history', alertFilter, decisionFilter],
    queryFn: () => kycApplications.list(filters),
  });
  const items = data?.items ?? [];
  const pendingReview = data?.pending_review ?? 0;

  return (
    <Box component="section" aria-labelledby="page-title">
      <Stack direction="row" sx={{ justifyContent: 'space-between', alignItems: 'flex-start', gap: 2 }}>
        <Box>
          <Typography variant="h1" id="page-title">
            {SCREENS.kyc.title}
          </Typography>
          <Typography color="text.secondary" sx={{ mt: 0.5, mb: 2 }}>
            Screening history. An alert is a lead for an officer; nothing is decided automatically.
          </Typography>
        </Box>
        <Button variant="contained" onClick={() => void navigate({ to: '/kyc/new' })}>
          New screening
        </Button>
      </Stack>

      {isSuccess && pendingReview > 0 && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          {pendingReview} {pendingReview === 1 ? 'screening is' : 'screenings are'} pending review by a Compliance
          Officer.
        </Alert>
      )}

      <Box sx={{ display: 'flex', gap: 2, flexWrap: 'wrap', mb: 2 }}>
        <FormControl size="small" sx={{ minWidth: 180 }}>
          <InputLabel id="kyc-alert-label">Alert</InputLabel>
          <Select
            labelId="kyc-alert-label"
            label="Alert"
            value={alertFilter}
            onChange={(event) => setAlertFilter(event.target.value as AlertFilter)}
          >
            <MenuItem value="all">All</MenuItem>
            <MenuItem value="yes">Alert: yes</MenuItem>
            <MenuItem value="no">Alert: no</MenuItem>
          </Select>
        </FormControl>
        <FormControl size="small" sx={{ minWidth: 180 }}>
          <InputLabel id="kyc-decision-label">Decision</InputLabel>
          <Select
            labelId="kyc-decision-label"
            label="Decision"
            value={decisionFilter}
            onChange={(event) => setDecisionFilter(event.target.value as DecisionFilter)}
          >
            <MenuItem value="all">All</MenuItem>
            <MenuItem value="pending">Pending</MenuItem>
            <MenuItem value="clear">Clear</MenuItem>
            <MenuItem value="escalate">Escalate</MenuItem>
          </Select>
        </FormControl>
      </Box>

      {isPending && !error && (
        <Box role="status" sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
          <CircularProgress size={18} />
          <Typography>Loading screening history...</Typography>
        </Box>
      )}
      <ErrorNotice error={error} />
      {isSuccess && items.length === 0 && <Typography>No screenings match these filters.</Typography>}

      {items.length > 0 && (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small" aria-label="Screening history">
            <TableHead>
              <TableRow>
                <TableCell>Created</TableCell>
                <TableCell>Customer (masked)</TableCell>
                <TableCell>Checks</TableCell>
                <TableCell>Alert</TableCell>
                <TableCell>Decision</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {items.map((item) => (
                <TableRow
                  key={item.id}
                  hover
                  tabIndex={0}
                  aria-label={`Open screening ${item.id}`}
                  sx={{ cursor: 'pointer' }}
                  onClick={() => void navigate({ to: '/kyc/$kycId', params: { kycId: item.id } })}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') void navigate({ to: '/kyc/$kycId', params: { kycId: item.id } });
                  }}
                >
                  <TableCell>{formatCreated(item.created)}</TableCell>
                  <TableCell>{item.customer}</TableCell>
                  <TableCell>
                    <Stack direction="row" sx={{ gap: 0.5, flexWrap: 'wrap' }}>
                      {Object.entries(item.attributes).map(([name, status]) => (
                        <StatusChip
                          key={name}
                          label={`${nice(name)}: ${nice(status)}`}
                          tone={ATTRIBUTE_TONE[status] ?? 'neutral'}
                        />
                      ))}
                    </Stack>
                  </TableCell>
                  <TableCell>
                    <StatusChip label={item.alert ? 'Alert' : 'No alert'} tone={item.alert ? 'danger' : 'ok'} />
                  </TableCell>
                  <TableCell>
                    <StatusChip label={nice(item.decision)} tone={DECISION_TONE[item.decision] ?? 'neutral'} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Box>
  );
}