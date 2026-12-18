import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  Paper,
  TextField,
  Typography,
} from '@mui/material';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { ApiError } from '../api/client';
import { kycApplications, type KycDecision, type KycDecisionValue } from '../api/kycApplications';
import { ErrorNotice } from '../components/Notice';
import { nice } from '../lib/format';

// Reason limits from app/api.py (DECISION_REASON_MIN / MAX).
export const KYC_REASON_MIN = 10;
export const KYC_REASON_MAX = 500;

interface Props {
  id: string;
  decision: KycDecision | null;
  officer: boolean;
  /** Called after a successful erasure. */
  onErased: () => void;
}

/** Officer decision (clear or escalate) with confirm dialog, read-only for others, plus erasure. */
export function KycDecisionPanel({ id, decision, officer, onErased }: Props) {
  const queryClient = useQueryClient();
  const [reason, setReason] = useState('');
  const [pending, setPending] = useState<KycDecisionValue | null>(null);
  const [confirmErase, setConfirmErase] = useState(false);

  const decide = useMutation({
    mutationFn: (value: KycDecisionValue) => kycApplications.decide(id, value, reason.trim()),
    onSuccess: () => {
      setPending(null);
      void queryClient.invalidateQueries({ queryKey: ['onboarding'] });
    },
    onError: () => setPending(null),
  });
  const erase = useMutation({
    mutationFn: () => kycApplications.erase(id),
    onSuccess: () => {
      setConfirmErase(false);
      void queryClient.invalidateQueries({ queryKey: ['onboarding'] });
      onErased();
    },
    onError: () => setConfirmErase(false),
  });

  const reasonError = decide.error instanceof ApiError ? decide.error.fieldErrors.find((e) => e.field === 'reason') : undefined;
  const placed = reasonError !== undefined;
  const length = reason.trim().length;
  const ready = length >= 1 && length <= KYC_REASON_MAX;

  return (
    <Paper variant="outlined" sx={{ p: 2, mt: 3 }} component="section" aria-label="Officer decision">
      <Typography variant="h2" sx={{ fontSize: '1.25rem', mb: 1 }}>
        Officer decision
      </Typography>
      <Alert severity="info" sx={{ mb: 2 }}>
        Neither Clear nor Escalate accepts or rejects the customer. It records that a Compliance Officer reviewed
        this screening; onboarding itself is decided elsewhere.
      </Alert>

      {decision ? (
        <Alert severity="success">
          Decision recorded: {nice(decision.decision)} by {decision.by}. Reason: {decision.reason}
        </Alert>
      ) : !officer ? (
        <Alert severity="info">Awaiting a Compliance Officer decision. Your role can view it only.</Alert>
      ) : (
        <>
          <TextField
            label="Reason for the decision (required, no personal data)"
            multiline
            minRows={3}
            fullWidth
            value={reason}
            onChange={(event) => setReason(event.target.value.slice(0, KYC_REASON_MAX))}
            error={placed}
            helperText={reasonError?.reason ?? `${length} of ${KYC_REASON_MAX}`}
          />
          <Box sx={{ display: 'flex', gap: 1, mt: 1 }}>
            <Button variant="contained" disabled={!ready || decide.isPending} onClick={() => setPending('clear')}>
              Clear
            </Button>
            <Button variant="outlined" disabled={!ready || decide.isPending} onClick={() => setPending('escalate')}>
              Escalate
            </Button>
          </Box>
          <ErrorNotice error={placed ? null : decide.error} />
        </>
      )}

      {officer && (
        <Box sx={{ mt: 3 }}>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            Erasure removes this screening record permanently (data-protection request).
          </Typography>
          <Button color="error" variant="outlined" disabled={erase.isPending} onClick={() => setConfirmErase(true)}>
            Erase record
          </Button>
          <ErrorNotice error={erase.error} />
        </Box>
      )}

      <Dialog open={pending !== null} onClose={() => setPending(null)}>
        <DialogTitle>Confirm decision: {pending ? nice(pending) : ''}</DialogTitle>
        <DialogContent>
          <DialogContentText>
            Record "{pending ? nice(pending) : ''}" for this screening. This cannot be changed afterwards and does
            not accept or reject the customer.
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setPending(null)}>Cancel</Button>
          <Button variant="contained" disabled={decide.isPending} onClick={() => pending && decide.mutate(pending)}>
            Confirm decision
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={confirmErase} onClose={() => setConfirmErase(false)}>
        <DialogTitle>Erase this record?</DialogTitle>
        <DialogContent>
          <DialogContentText>
            The screening record and any stored photo are deleted and cannot be recovered.
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirmErase(false)}>Cancel</Button>
          <Button color="error" variant="contained" disabled={erase.isPending} onClick={() => erase.mutate()}>
            Confirm erase
          </Button>
        </DialogActions>
      </Dialog>
    </Paper>
  );
}
