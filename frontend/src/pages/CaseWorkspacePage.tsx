import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Checkbox,
  FormControlLabel,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useParams } from '@tanstack/react-router';
import { useState } from 'react';
import { api } from '../api/endpoints';
import { sessionQueryOptions } from '../api/session';
import { isOfficer } from '../auth/roles';
import { ErrorNotice, StatusChip } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import { screeningFor } from '../features/findings';
import { GuidancePanel } from '../features/guidance/GuidancePanel';
import { caseStatus, formatUsd, narrativeText, nice, SECTION_LABELS, statusLabel, statusTone } from '../lib/format';
import { SCREENS } from '../routes/screens';
import type { CaseRecord } from '../api/types';

export function CaseWorkspacePage() {
  usePageTitle(SCREENS.case.title);
  const { caseId } = useParams({ from: '/shell/cases/$caseId' });
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { data: session } = useQuery(sessionQueryOptions);
  const officer = isOfficer(session?.roles ?? []);

  const casesQuery = useQuery({ queryKey: ['cases'], queryFn: api.cases });
  const findingsQuery = useQuery({ queryKey: ['findings'], queryFn: api.findings });
  const screeningQuery = useQuery({ queryKey: ['screening'], queryFn: api.screening });
  const transactionsQuery = useQuery({ queryKey: ['transactions'], queryFn: api.transactions });
  const [auditOpen, setAuditOpen] = useState(false);
  const auditQuery = useQuery({
    queryKey: ['audit', caseId],
    queryFn: () => api.caseAudit(caseId),
    enabled: auditOpen,
  });

  const [editing, setEditing] = useState(false);
  const [draftText, setDraftText] = useState('');
  const [eraseConfirmed, setEraseConfirmed] = useState(false);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['cases'] });
    void queryClient.invalidateQueries({ queryKey: ['audit', caseId] });
  };

  const edit = useMutation({
    mutationFn: () => api.editCase(caseId, draftText),
    onSuccess: () => {
      setEditing(false);
      refresh();
    },
  });
  const approve = useMutation({ mutationFn: () => api.approveCase(caseId), onSuccess: refresh });
  const reject = useMutation({ mutationFn: () => api.rejectCase(caseId), onSuccess: refresh });
  const file = useMutation({ mutationFn: () => api.fileCase(caseId), onSuccess: refresh });
  const erase = useMutation({
    mutationFn: () => api.eraseCase(caseId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['cases'] });
      void navigate({ to: '/cases' });
    },
  });

  const cases = casesQuery.data;
  const record: CaseRecord | undefined = cases?.find((c) => c.case_id === caseId);
  const loadError = casesQuery.error ?? findingsQuery.error ?? screeningQuery.error ?? transactionsQuery.error;

  if (casesQuery.isPending) {
    return <Typography>Loading case...</Typography>;
  }
  if (!record) {
    return (
      <Box component="section" aria-labelledby="page-title">
        <Typography variant="h1" id="page-title">
          Case not found
        </Typography>
        <Typography sx={{ mt: 1 }}>
          This case does not exist or is not visible to your role. <Link to="/cases">Back to SAR drafts</Link>
        </Typography>
      </Box>
    );
  }

  const status = caseStatus(record);
  const payload = record.payload;
  const pending = payload.status === 'pending_officer_approval';
  const approved = payload.status === 'approved';
  const findings = (findingsQuery.data ?? []).filter((f) => f.account_id === record.account_id);
  const hits = screeningFor(screeningQuery.data ?? [], record.account_id);
  const ledger = transactionsQuery.data ?? [];
  const cited = payload.cited_txn_ids.map((id) => ledger.find((t) => t.txn_id === id));
  const actionError = edit.error ?? approve.error ?? reject.error ?? file.error ?? erase.error;
  const busy = edit.isPending || approve.isPending || reject.isPending || file.isPending || erase.isPending;

  const exportText = async () => {
    const text = await api.exportCase(caseId);
    const url = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `sar_${caseId}.txt`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <Box component="section" aria-labelledby="page-title">
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 2, flexWrap: 'wrap' }}>
        <Box>
          <Typography variant="h1" id="page-title">
            {record.case_id}
          </Typography>
          <Typography color="text.secondary">Account {record.account_id}</Typography>
        </Box>
        <StatusChip label={statusLabel(status)} tone={statusTone(status)} />
      </Box>

      <ErrorNotice error={loadError} />

      <Alert severity="info" sx={{ mt: 2 }}>
        AI-generated draft. A Compliance Officer must approve it before it can be exported. Nothing is sent to a regulator.
      </Alert>

      <Box sx={{ display: 'grid', gap: 3, gridTemplateColumns: { xs: '1fr', md: '3fr 2fr' }, mt: 3 }}>
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="h2" sx={{ fontSize: '1.125rem', fontWeight: 700, mb: 1 }}>
            Narrative
          </Typography>
          {editing ? (
            <>
              <TextField
                multiline
                minRows={8}
                fullWidth
                label="Narrative"
                value={draftText}
                onChange={(event) => setDraftText(event.target.value)}
                helperText="Edits are re-checked by the guardrails: citations, identifiers and links."
              />
              <Box sx={{ display: 'flex', gap: 1, mt: 1 }}>
                <Button variant="contained" disabled={busy} onClick={() => edit.mutate()}>
                  Save edit
                </Button>
                <Button onClick={() => setEditing(false)}>Cancel</Button>
              </Box>
            </>
          ) : (
            (Object.keys(SECTION_LABELS) as Array<keyof typeof SECTION_LABELS>).map((key) => (
              <Typography key={key} sx={{ mb: 1 }}>
                <Box component="span" sx={{ fontWeight: 700 }}>
                  {SECTION_LABELS[key]}:{' '}
                </Box>
                {payload.narrative[key]}
              </Typography>
            ))
          )}
        </Paper>

        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="h2" sx={{ fontSize: '1.125rem', fontWeight: 700, mb: 1 }}>
            Evidence
          </Typography>
          <TableContainer>
            <Table size="small" aria-label="Cited transactions">
              <TableHead>
                <TableRow>
                  <TableCell>Transaction</TableCell>
                  <TableCell>Date</TableCell>
                  <TableCell>Counterparty</TableCell>
                  <TableCell align="right">Amount</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {cited
                  .filter((t): t is NonNullable<typeof t> => t !== undefined)
                  .map((t) => (
                    <TableRow key={t.txn_id}>
                      <TableCell>{t.txn_id}</TableCell>
                      <TableCell>{t.date}</TableCell>
                      <TableCell>{t.counterparty}</TableCell>
                      <TableCell align="right">{formatUsd(t.amount_usd)}</TableCell>
                    </TableRow>
                  ))}
              </TableBody>
            </Table>
          </TableContainer>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            Cited: {payload.cited_txn_ids.join(', ') || 'none'}
          </Typography>
          {cited.some((t) => t === undefined) && (
            <Typography variant="body2" color="error" sx={{ mt: 0.5 }}>
              Some cited transactions are not in the ledger.
            </Typography>
          )}
          <Typography variant="body2" sx={{ mt: 1 }}>
            Screening hits for this account: {hits.length}
          </Typography>
          {findings.map((f) => (
            <Typography key={f.typology} variant="body2" color="text.secondary">
              {nice(f.typology)} ({nice(f.severity)}): {f.summary}
            </Typography>
          ))}
        </Paper>
      </Box>

      <GuidancePanel caseId={caseId} />

      <Box sx={{ mt: 3 }}>
        {pending && !officer && (
          <Typography color="text.secondary">Waiting for a Compliance Officer to review this draft.</Typography>
        )}
        {pending && officer && (
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
            <Button
              variant="outlined"
              disabled={busy || editing}
              onClick={() => {
                setDraftText(narrativeText(payload.narrative));
                setEditing(true);
              }}
            >
              Edit narrative
            </Button>
            <Button variant="contained" disabled={busy || editing} onClick={() => approve.mutate()}>
              Approve
            </Button>
            <Button color="error" variant="outlined" disabled={busy || editing} onClick={() => reject.mutate()}>
              Reject
            </Button>
          </Box>
        )}
        {approved && officer && (
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
            {!record.filed && (
              <Button variant="contained" disabled={busy} onClick={() => file.mutate()}>
                Record as filed (internal)
              </Button>
            )}
            <Button variant="outlined" onClick={() => void exportText()}>
              Export approved SAR
            </Button>
          </Box>
        )}
        {approved && record.filed && (
          <Alert severity="info" sx={{ mt: 1 }}>
            Filed internally by {record.filed_by}. Nothing was sent to a regulator.
          </Alert>
        )}
        <ErrorNotice error={actionError} />
      </Box>

      <Accordion sx={{ mt: 3 }} onChange={(_, expanded) => setAuditOpen(expanded)}>
        <AccordionSummary expandIcon={<span aria-hidden="true">▾</span>}>
          <Typography sx={{ fontWeight: 700 }}>Audit trail</Typography>
        </AccordionSummary>
        <AccordionDetails>
          {auditQuery.error ? <ErrorNotice error={auditQuery.error} /> : null}
          {auditQuery.data && auditQuery.data.length === 0 && (
            <Typography color="text.secondary">No audit events recorded.</Typography>
          )}
          {auditQuery.data && auditQuery.data.length > 0 && (
            <TableContainer>
              <Table size="small" aria-label="Audit events">
                <TableHead>
                  <TableRow>
                    <TableCell>Time (UTC)</TableCell>
                    <TableCell>Action</TableCell>
                    <TableCell>Actor</TableCell>
                    <TableCell>Status</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {auditQuery.data.map((e, i) => (
                    <TableRow key={`${e.timestamp}-${i}`}>
                      <TableCell>{e.timestamp}</TableCell>
                      <TableCell>{nice(e.action.replace(/\./g, '_'))}</TableCell>
                      <TableCell>{e.actor_id}</TableCell>
                      <TableCell>{nice(e.status)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </AccordionDetails>
      </Accordion>

      <Accordion sx={{ mt: 1 }}>
        <AccordionSummary expandIcon={<span aria-hidden="true">▾</span>}>
          <Typography sx={{ fontWeight: 700 }}>Review record (AI label and review flag)</Typography>
        </AccordionSummary>
        <AccordionDetails>
          <Typography>AI-generated: {payload.ai_generated ? 'Yes' : 'No'}</Typography>
          <Typography>
            Human review required: {payload.requires_compliance_hitl ? 'Yes, a Compliance Officer must approve' : 'No'}
          </Typography>
          <Typography>Drafted via: {payload.provider}</Typography>
          <Typography>Drafted by: {payload.drafted_by}</Typography>
          <Typography>Approved by: {payload.approved_by ?? ''}</Typography>
          <Typography>Labels: {payload.labels.join('; ')}</Typography>
        </AccordionDetails>
      </Accordion>

      {officer && (
        <Accordion sx={{ mt: 1 }}>
          <AccordionSummary expandIcon={<span aria-hidden="true">▾</span>}>
            <Typography sx={{ fontWeight: 700 }}>Erase case data</Typography>
          </AccordionSummary>
          <AccordionDetails>
            <FormControlLabel
              control={
                <Checkbox checked={eraseConfirmed} onChange={(event) => setEraseConfirmed(event.target.checked)} />
              }
              label="I understand this cannot be undone"
            />
            <Box>
              <Button color="error" variant="outlined" disabled={!eraseConfirmed || busy} onClick={() => erase.mutate()}>
                Erase case data
              </Button>
            </Box>
          </AccordionDetails>
        </Accordion>
      )}

      <Typography variant="body2" sx={{ mt: 3 }}>
        <Link to="/cases">Back to SAR drafts</Link>
        {' � '}
        <Link to="/cases/$caseId/sar/$draftId" params={{ caseId, draftId: 'new' }}>
          Draft a SAR in the new editor
        </Link>
      </Typography>
    </Box>
  );
}
