import { Alert, Box, Button, Typography } from '@mui/material';
import { useSearch } from '@tanstack/react-router';
import { startSignIn } from '../api/session';
import { usePageTitle } from '../components/usePageTitle';
import { tokens } from '../theme/tokens';

// Sign-in goes through the organisation's identity provider (OIDC, handled by the backend as
// the BFF). This page holds no password field and no token: the button leaves for the backend,
// which redirects to the provider and, on success, sets the session cookie and returns here.
export function LoginPage() {
  usePageTitle('Sign in');
  const search = useSearch({ strict: false }) as { error?: unknown };
  const failed = search.error === 'signin_failed';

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
        <Typography sx={{ mt: 2 }} color="text.secondary">
          You sign in with your organisation account. Sessions end after a period of inactivity and after eight hours.
        </Typography>
        {failed && (
          <Alert severity="error" sx={{ mt: 2 }}>
            Sign-in did not complete. Try again, or contact your administrator if it keeps failing.
          </Alert>
        )}
        <Button variant="contained" sx={{ mt: 3 }} onClick={() => startSignIn()}>
          Sign in
        </Button>
      </Box>
    </Box>
  );
}
