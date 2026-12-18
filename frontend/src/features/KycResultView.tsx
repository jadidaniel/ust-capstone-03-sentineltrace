import { Box, Typography } from '@mui/material';
import type { KycAttribute, KycScreenResult } from '../api/kycApplications';
import { StatusChip } from '../components/Notice';
import { nice } from '../lib/format';

function statusTone(attribute: KycAttribute): 'danger' | 'warn' | 'ok' | 'neutral' {
  if (attribute.triggers_alert) return 'danger';
  if (attribute.status === 'clear') return 'ok';
  if (attribute.status === 'not_screened') return 'neutral';
  return 'warn';
}

function matchText(match: KycAttribute['matches'][number]): string {
  const label = match.name ?? match.entity_id ?? 'match';
  const score = typeof match.score === 'number' ? ` ${Math.round(match.score * 100)}%` : '';
  const type = match.match_type ? `, ${nice(match.match_type)}` : '';
  const signals = Array.isArray(match.signals) && match.signals.length > 0 ? ` [${match.signals.join(', ')}]` : '';
  return `${label}${score}${type}${signals}`;
}

/** Alert chip, per-attribute results (with matches and notes) and server notes of one screening. */
export function KycResultView({ result }: { result: KycScreenResult['result'] }) {
  const { attributes, notes, alert } = result;
  return (
    <>
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 2 }}>
        <StatusChip label={alert ? 'Alert' : 'No alert'} tone={alert ? 'danger' : 'ok'} />
      </Box>
      <Box component="ul" sx={{ pl: 3, m: 0 }} aria-label="Attribute results">
        {attributes.map((attribute) => (
          <li key={attribute.attribute}>
            <strong>{nice(attribute.attribute)}</strong>{' '}
            <StatusChip label={nice(attribute.status)} tone={statusTone(attribute)} />
            {attribute.matches.length > 0 && <> {attribute.matches.map(matchText).join('; ')}</>}
            {attribute.note ? ` - ${attribute.note}` : ''}
          </li>
        ))}
      </Box>
      {notes.length > 0 && (
        <Box component="ul" sx={{ pl: 3, mt: 1, mb: 0 }} aria-label="Notes">
          {notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </Box>
      )}
      <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
        A result is a lead for a Compliance Officer, not a verdict.
      </Typography>
    </>
  );
}
