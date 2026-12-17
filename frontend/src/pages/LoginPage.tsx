import { Alert, Box, Button, Typography } from '@mui/material';
import { useSearch } from '@tanstack/react-router';
import { usePageTitle } from '../components/usePageTitle';
import { tokens } from '../theme/tokens';

// Sign-in starts a full page navigation to the BFF (ARCHITECTURE 7.1); it is
// not a fetch. The BFF runs the OIDC flow and sets the session cookie.
export const LOGIN_PATH = '/api/v1/auth/login';

export function LoginPage() {
  usePageTitle('Sign in');
  const { reason } = useSearch({ from: '/login' });

  return (
    <Box>
      <Box component="header" sx={{ px: 3, py: 1.5, borderBottom: `1px solid ${tokens.border}` }}>
        <Typography component="p" sx={{ fontWeight: 700, color: tokens.navy }}>
          SentinelTrace
        </Typography>
      </Box>
      <Box component="main" id="main-content" tabIndex={-1} sx={{ maxWidth: 420, mx: 'auto', mt: 8, px: 3, outline: 'none' }}>
        <Typography variant="h1" id="page-title">
          Sign in to SentinelTrace
        </Typography>
        {reason === 'unavailable' && (
          <Alert severity="warning" sx={{ mt: 2 }}>
            The sign-in service could not be reached, so your session could not be checked. Make sure the
            backend is running, then try again.
          </Alert>
        )}
        <Typography sx={{ mt: 2 }} color="text.secondary">
          You will be redirected to your organisation's identity provider.
        </Typography>
        <Button variant="contained" href={LOGIN_PATH} sx={{ mt: 3 }}>
          Sign in
        </Button>
      </Box>
    </Box>
  );
}
