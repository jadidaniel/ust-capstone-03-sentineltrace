import { Alert, Chip } from '@mui/material';
import { ApiError } from '../api/client';
import { tokens, type StatusTone } from '../theme/tokens';

/** A short, readable message for a failed call. Status and the API's own reason only. */
export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 0) return 'The API could not be reached.';
    if (error.status === 401) return 'Your session has ended. Sign in again.';
    if (error.status === 403) return 'Your role does not allow this action.';
    if (error.status === 429) return 'Too many requests. Wait a minute and try again.';
    return error.detail ? `${error.status}: ${error.detail}` : `Request failed (${error.status}).`;
  }
  return 'Something went wrong. Try again.';
}

export function ErrorNotice({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <Alert severity="error" sx={{ my: 2 }}>
      {errorText(error)}
    </Alert>
  );
}

/** Status shown as a word and a colour together, never colour alone (TECH_SPEC 8.2). */
export function StatusChip({ label, tone }: { label: string; tone: StatusTone }) {
  const colours = tokens.tone[tone];
  return (
    <Chip
      label={label}
      size="small"
      sx={{
        bgcolor: colours.bg,
        color: colours.fg,
        border: `1px solid ${colours.border}`,
        fontWeight: 600,
      }}
    />
  );
}
