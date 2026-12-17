import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Paper,
  TextField,
  Typography,
} from '@mui/material';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { ApiError } from '../../api/client';
import { sessionQueryOptions } from '../../api/session';
import { isOfficer } from '../../auth/roles';
import { StatusChip } from '../../components/Notice';
import { SECTION_LABELS, statusLabel, statusTone } from '../../lib/format';
import { sarApi } from './sarApi';
import { sarErrorText } from './sarMessages';
import type { SarDraft } from './types';
import { DraftGuidanceNote } from '../guidance/DraftGuidanceNote';

const SECTION_KEYS = Object.keys(SECTION_LABELS);

/** The SAR editor for one draft: sections, citations, provenance, versions, review actions. */
export function SarDraftEditor({ draftId }: { draftId: string }) {
  const queryClient = useQueryClient();
  const { data: session } = useQuery(sessionQueryOptions);
  const officer = isOfficer(session?.roles ?? []);

  const draftQuery = useQuery({ queryKey: ['sar-draft', draftId], queryFn: () => sarApi.draft(draftId) });
  const [versionsOpen, setVersionsOpen] = useState(false);
  const versionsQuery = useQuery({
    queryKey: ['sar-versions', draftId],
    queryFn: () => sarApi.versions(draftId),
    enabled: versionsOpen,
  });
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState('');

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['sar-draft', draftId] });
    void queryClient.invalidateQueries({ queryKey: ['sar-versions', draftId] });
  };
  const store = (draft: SarDraft) => {
    queryClient.setQueryData(['sar-draft', draftId], draft);
    void queryClient.invalidateQueries({ queryKey: ['sar-versions', draftId] });
  };

  const edit = useMutation({
    mutationFn: (draft: SarDraft) => sarApi.edit(draft, text),
    onSuccess: (draft) => {
      setEditing(false);
      store(draft);
    },
  });
  const decide = useMutation({
    mutationFn: (decision: 'approved' | 'rejected') => sarApi.decide(draftId, decision),
    onSuccess: store,
  });
  const file = useMutation({ mutationFn: () => sarApi.recordFiling(draftId), onSuccess: store });
  const exportJson = useMutation({
    mutationFn: () => sarApi.exportJson(draftId),
    onSuccess: (body) => {
      const url = URL.createObjectURL(new Blob([JSON.stringify(body, null, 2)], { type: 'application/json' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = `sar_${draftId}.json`;
      link.click();
      URL.revokeObjectURL(url);
    },
  });

  const draft = draftQuery.data;
  if (draftQuery.isPending) return <Typography>Loading draft...</Typography>;
  if (!draft) {
    return <Alert severity="error">{sarErrorText(draftQuery.error)}</Alert>;
  }

  const pending = draft.status === 'pending_officer_approval';
  const approved = draft.status === 'approved';
  const busy = edit.isPending || decide.isPending || file.isPending;
  const actionError = edit.error ?? decide.error ?? file.error ?? exportJson.error;
  const stale = edit.error instanceof ApiError && edit.error.status === 412;

  return (
    <Box>
      <Box sx={{ display: 'flex', justifyContent: 'flex-end', mt: 1 }}>
        <StatusChip label={statusLabel(draft.status)} tone={statusTone(draft.status)} />
      </Box>

      <Alert severity="info" sx={{ mt: 2 }}>
        {draft.ai_label} A Compliance Officer must approve it. Nothing is sent to a regulator.
      </Alert>

      <Box sx={{ display: 'grid', gap: 3, gridTemplateColumns: { xs: '1fr', md: '3fr 2fr' }, mt: 3 }}>
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="h2" sx={{ fontSize: '1.125rem', fontWeight: 700, mb: 1 }}>
            Narrative (version {draft.current_version_no})
          </Typography>
          {editing ? (
            <>
              <TextField
                multiline
                minRows={8}
                fullWidth
                label="Narrative"
                value={text}
                onChange={(event) => setText(event.target.value)}
                helperText="Every transaction ID, amount and date must exist in the ledger. Edits are re-checked."
              />
              <Box sx={{ display: 'flex', gap: 1, mt: 1 }}>
                <Button variant="contained" disabled={busy} onClick={() => edit.mutate(draft)}>
                  Save new version
                </Button>
                <Button onClick={() => setEditing(false)}>Cancel</Button>
              </Box>
            </>
          ) : (
            SECTION_KEYS.map((key) => (
              <Typography key={key} sx={{ mb: 1 }}>
                <Box component="span" sx={{ fontWeight: 700 }}>
                  {SECTION_LABELS[key as keyof typeof SECTION_LABELS]}:{' '}
                </Box>
                {draft.sections[key] ?? ''}
              </Typography>
            ))
          )}
        </Paper>

        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="h2" sx={{ fontSize: '1.125rem', fontWeight: 700, mb: 1 }}>
            Provenance
          </Typography>
          <Typography>Cited transactions: {draft.cited_txn_ids.join(', ') || 'none'}</Typography>
          <Typography>Prompt version: {draft.prompt_version}</Typography>
          <Typography>Model: {draft.model_id}</Typography>
          <Typography>Provider: {draft.provider_label}</Typography>
          <DraftGuidanceNote guidance={draft.guidance} />
          <Typography>Human review required: Yes, a Compliance Officer must approve</Typography>
          {draft.decision && (
            <Typography>
              Decision: {draft.decision.decision} by {draft.decision.approver_id}
            </Typography>
          )}
          {draft.filing && (
            <Typography>
              Filing recorded internally at {draft.filing.recorded_at}. Nothing was transmitted.
            </Typography>
          )}
          {draft.legal_hold && <Typography>A legal hold is set on this draft.</Typography>}
        </Paper>
      </Box>

      <Box sx={{ mt: 3, display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        {!editing && draft.status !== 'filed' && (
          <Button
            variant="outlined"
            disabled={busy}
            onClick={() => {
              setText(draft.narrative);
              setEditing(true);
            }}
          >
            Edit narrative
          </Button>
        )}
        {pending && officer && (
          <>
            <Button variant="contained" disabled={busy || editing} onClick={() => decide.mutate('approved')}>
              Approve
            </Button>
            <Button color="error" variant="outlined" disabled={busy || editing} onClick={() => decide.mutate('rejected')}>
              Reject
            </Button>
          </>
        )}
        {approved && officer && (
          <Button variant="contained" disabled={busy} onClick={() => file.mutate()}>
            Record internal filing decision
          </Button>
        )}
        {(approved || draft.status === 'filed') && (
          <Button variant="outlined" disabled={exportJson.isPending} onClick={() => exportJson.mutate()}>
            Export JSON
          </Button>
        )}
      </Box>
      {pending && !officer && (
        <Typography color="text.secondary" sx={{ mt: 1 }}>
          Waiting for a Compliance Officer to review this draft.
        </Typography>
      )}

      {actionError && (
        <Alert severity="error" sx={{ mt: 2 }}>
          {sarErrorText(actionError)}
          {stale && (
            <Button size="small" sx={{ ml: 1 }} onClick={refresh}>
              Reload draft
            </Button>
          )}
        </Alert>
      )}

      <Accordion sx={{ mt: 3 }} onChange={(_, expanded) => setVersionsOpen(expanded)}>
        <AccordionSummary expandIcon={<span aria-hidden="true">▾</span>}>
          <Typography sx={{ fontWeight: 700 }}>Version history</Typography>
        </AccordionSummary>
        <AccordionDetails>
          {versionsQuery.error && <Alert severity="error">{sarErrorText(versionsQuery.error)}</Alert>}
          {(versionsQuery.data ?? []).map((v) => (
            <Box key={v.id} sx={{ mb: 2 }}>
              <Typography sx={{ fontWeight: 700 }}>
                Version {v.version_no} by {v.author_id}
              </Typography>
              <Typography variant="body2" color="text.secondary">
                {v.created_at} · hash {v.content_hash.slice(0, 12)}
              </Typography>
              {v.diff ? (
                <Typography component="pre" variant="body2" sx={{ whiteSpace: 'pre-wrap', m: 0 }}>
                  {v.diff}
                </Typography>
              ) : (
                <Typography variant="body2">First version (no earlier version to compare).</Typography>
              )}
            </Box>
          ))}
        </AccordionDetails>
      </Accordion>
    </Box>
  );
}
