import { Box, FormControl, InputLabel, MenuItem, Paper, Select, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { api } from '../api/endpoints';
import { ErrorNotice } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import { nice } from '../lib/format';
import { tokens } from '../theme/tokens';
import { SCREENS } from '../routes/screens';

type AlertFilter = 'all' | 'alert' | 'no_alert';
type DecisionFilter = 'all' | 'pending' | 'clear' | 'escalate';

export function KycListPage() {
  usePageTitle(SCREENS.kyc.title);
  const [alertFilter, setAlertFilter] = useState<AlertFilter>('all');
  const [decisionFilter, setDecisionFilter] = useState<DecisionFilter>('all');

  const { data, error, isSuccess } = useQuery({
    queryKey: ['kyc', alertFilter, decisionFilter],
    queryFn: () =>
      api.kycList({
        alert: alertFilter === 'all' ? undefined : alertFilter === 'alert',
        decision: decisionFilter === 'all' ? undefined : decisionFilter,
      }),
  });
  const items = data?.items ?? [];

  return (
    <Box component="section" aria-labelledby="page-title">
      <Typography variant="h1" id="page-title">
        {SCREENS.kyc.title}
      </Typography>
      <Typography color="text.secondary" sx={{ mt: 0.5, mb: 2 }}>
        Customers screened at onboarding. An alert is a lead for an officer; nothing is decided automatically.
      </Typography>

      <Typography sx={{ mb: 2 }}>
        <Link to="/kyc/new" style={{ color: tokens.accent, fontWeight: 600 }}>
          Screen a new customer
        </Link>
      </Typography>

      <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', mb: 3 }}>
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="body2" color="text.secondary">
            Awaiting officer decision
          </Typography>
          <Typography variant="h3" sx={{ fontWeight: 700 }}>
            {data?.pending_review ?? 0}
          </Typography>
        </Paper>
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="body2" color="text.secondary">
            Records visible to you
          </Typography>
          <Typography variant="h3" sx={{ fontWeight: 700 }}>
            {data?.total ?? 0}
          </Typography>
        </Paper>
      </Box>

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
            <MenuItem value="alert">Alert</MenuItem>
            <MenuItem value="no_alert">No alert</MenuItem>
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

      <ErrorNotice error={error} />
      {isSuccess && items.length === 0 && <Typography>No onboarding records match these filters.</Typography>}

      {items.length > 0 && (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small" aria-label="Screened customers">
            <TableHead>
              <TableRow>
                <TableCell>Record</TableCell>
                <TableCell>Customer (masked)</TableCell>
                <TableCell>Alert</TableCell>
                <TableCell>Decision</TableCell>
                <TableCell>Created</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {items.map((item) => (
                <TableRow key={item.id} hover>
                  <TableCell>
                    <Link to="/kyc/$kycId" params={{ kycId: item.id }} style={{ color: tokens.accent, fontWeight: 600 }}>
                      {item.id}
                    </Link>
                  </TableCell>
                  <TableCell>{item.customer}</TableCell>
                  <TableCell>{item.alert ? 'Alert' : 'No alert'}</TableCell>
                  <TableCell>{nice(item.decision)}</TableCell>
                  <TableCell>{item.created}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Box>
  );
}
