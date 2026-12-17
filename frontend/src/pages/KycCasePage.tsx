import { Alert, Box, Button, Checkbox, FormControlLabel, Paper, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Typography } from '@mui/material';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from '@tanstack/react-router';
import { useState } from 'react';
import { api } from '../api/endpoints';
import { sessionQueryOptions } from '../api/session';
import { isOfficer } from '../auth/roles';
import { ErrorNotice } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import { nice } from '../lib/format';
import { SCREENS } from '../routes/screens';

// Reason limits from app/api.py (DECISION_REASON_MIN / MAX).
export const KYC_REASON_MIN = 10;
export const KYC_REASON_MAX = 500;

export function KycCasePage() {
  usePageTitle(SCREENS.kycCase.title);
  const { kycId } = useParams({ from: '/shell/kyc/$kycId' });
  const queryClient = useQueryClient();
  const { data: session } = useQuery(sessionQueryOptions);
  const officer = isOfficer(session?.roles ?? []);

  const { data: record, error } = useQuery({
    queryKey: ['kyc-record', kycId],
    queryFn: () => api.kycRecord(kycId),
  });

  const [reason, setReason] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const decide = useMutation({
    mutationFn: (decision: 'clear' | 'escalate') => api.kycDecide(kycId, decision, reason.trim()),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['kyc-record', kycId] });
      void queryClient.invalidateQueries({ queryKey: ['kyc'] });
    },
  });

  if (error) {
    return (
      <Box component="section" aria-labelledby="page-title">
        <Typography variant="h1" id="page-title">
          {SCREENS.kycCase.title}
        </Typography>
        <ErrorNotice error={error} />
        <Typography>
          <Link to="/kyc">Back to KYC</Link>
        </Typography>
      </Box>
    );
  }
  if (!record) {
    return <Typography>Loading record...</Typography>;
  }

  const length = reason.trim().length;
  const ready = length >= KYC_REASON_MIN && length <= KYC_REASON_MAX && confirmed;

  return (
    <Box component="section" aria-labelledby="page-title">
      <Typography variant="h1" id="page-title">
        Onboarding record {record.id}
      </Typography>
      <Typography color="text.secondary" sx={{ mt: 0.5 }}>
        No ID numbers are collected or shown. The record view shows the customer's name as entered at intake.
      </Typography>

      <Box sx={{ display: 'grid', gap: 3, gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' }, mt: 3 }}>
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="h2" sx={{ fontSize: '1.125rem', fontWeight: 700, mb: 1 }}>
            Customer
          </Typography>
          <Field label="Full name" value={record.customer.full_name} />
          <Field label="Mobile (masked)" value={record.customer.mobile} />
          <Field label="Address" value={record.customer.address} />
          <Field label="Country" value={record.customer.country} />
          <Field label="Document" value={nice(record.customer.document_type)} />
          <Field label="Issuing country" value={record.customer.issuing_country} />
          <Field label="Document expiry" value={record.customer.document_expiry} />
          <Field label="KYC status" value={nice(record.customer.kyc_status)} />
          <Field label="ID verification" value={nice(record.customer.id_verification)} />
        </Paper>

        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="h2" sx={{ fontSize: '1.125rem', fontWeight: 700, mb: 1 }}>
            Screening result
          </Typography>
          <Typography sx={{ mb: 1 }}>{record.result.alert ? 'Alert raised' : 'No alert'}</Typography>
          <TableContainer>
            <Table size="small" aria-label="Attribute results">
              <TableHead>
                <TableRow>
                  <TableCell>Attribute</TableCell>
                  <TableCell>Status</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {record.result.attributes.map((a) => (
                  <TableRow key={a.attribute}>
                    <TableCell>{nice(a.attribute)}</TableCell>
                    <TableCell>{nice(a.status)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </Paper>
      </Box>

      <Box sx={{ mt: 3 }}>
        {record.decision ? (
          <Alert severity="info">
            Decision: {nice(record.decision.decision)} by {record.decision.by}
            {record.decision.reason ? `. Officer reason: ${record.decision.reason}` : ''}
          </Alert>
        ) : !record.result.alert ? null : !officer ? (
          <Alert severity="info">Awaiting officer decision</Alert>
        ) : (
          <Paper variant="outlined" sx={{ p: 2 }}>
            <TextField
              label={`Reason for the decision (${KYC_REASON_MIN} to ${KYC_REASON_MAX} characters, no personal data)`}
              multiline
              minRows={3}
              fullWidth
              value={reason}
              onChange={(event) => setReason(event.target.value.slice(0, KYC_REASON_MAX))}
              helperText={
                length > 0 && length < KYC_REASON_MIN
                  ? `The reason needs at least ${KYC_REASON_MIN} characters (${length} so far).`
                  : `${length} of ${KYC_REASON_MAX}`
              }
            />
            <FormControlLabel
              sx={{ display: 'block', mt: 1 }}
              control={<Checkbox checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />}
              label="I confirm this is my decision and the reason is accurate"
            />
            <Box sx={{ display: 'flex', gap: 1, mt: 1 }}>
              <Button variant="contained" disabled={!ready || decide.isPending} onClick={() => decide.mutate('clear')}>
                Clear (officer)
              </Button>
              <Button variant="outlined" disabled={!ready || decide.isPending} onClick={() => decide.mutate('escalate')}>
                Escalate (officer)
              </Button>
            </Box>
            <ErrorNotice error={decide.error} />
          </Paper>
        )}
      </Box>

      <Typography variant="body2" sx={{ mt: 3 }}>
        <Link to="/kyc">Back to KYC</Link>
      </Typography>
    </Box>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <Typography sx={{ mb: 0.5 }}>
      <Box component="span" sx={{ fontWeight: 700 }}>
        {label}:{' '}
      </Box>
      {value || '—'}
    </Typography>
  );
}
