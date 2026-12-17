import { Alert, AlertTitle, Box, Button, List, ListItem, Paper, Typography } from '@mui/material';
import { SECTION_LABELS } from '../../lib/format';
import { failureAdvice, failureTitle } from './sarMessages';
import type { JobFailure } from './types';

const LABELS = SECTION_LABELS as Record<string, string>;

interface Props {
  failure: JobFailure;
  onRetry?: () => void;
  retrying?: boolean;
}

/**
 * Shown when a drafting job fails (FR-SAR-03). It says what failed and why, using codes
 * from the API only. Any model text is shown read-only and is never a draft: it cannot be
 * approved, exported or filed.
 */
export function DraftFailurePanel({ failure, onRetry, retrying = false }: Props) {
  return (
    <Box component="section" aria-labelledby="draft-failure-title" sx={{ mt: 2 }}>
      <Alert severity="error" role="alert">
        <AlertTitle id="draft-failure-title">{failureTitle(failure.code)}</AlertTitle>
        {failureAdvice(failure.code)}
      </Alert>

      {failure.control_id && (
        <Typography sx={{ mt: 1 }}>Blocked by guardrail {failure.control_id}.</Typography>
      )}

      {failure.missing_sections.length > 0 && (
        <>
          <Typography sx={{ mt: 1, fontWeight: 700 }}>Missing sections</Typography>
          <List dense aria-label="Missing sections" sx={{ listStyle: 'disc', pl: 3 }}>
            {failure.missing_sections.map((name) => (
              <ListItem key={name} sx={{ display: 'list-item', py: 0 }}>
                {LABELS[name] ?? name}
              </ListItem>
            ))}
          </List>
        </>
      )}

      {failure.partial_text && (
        <Paper variant="outlined" sx={{ p: 2, mt: 2 }} component="section" aria-labelledby="partial-title">
          <Typography id="partial-title" sx={{ fontWeight: 700 }}>
            Partial model output (read-only, not a draft)
          </Typography>
          <Typography
            component="pre"
            sx={{ whiteSpace: 'pre-wrap', fontFamily: 'inherit', m: 0, mt: 1 }}
            data-testid="partial-text"
          >
            {failure.partial_text}
          </Typography>
        </Paper>
      )}

      {onRetry && (
        <Button sx={{ mt: 2 }} variant="outlined" disabled={retrying} onClick={onRetry}>
          Start drafting again
        </Button>
      )}
    </Box>
  );
}
