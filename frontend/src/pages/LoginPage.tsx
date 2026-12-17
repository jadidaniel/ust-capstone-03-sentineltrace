import { Alert, Box, Button, TextField, Typography } from '@mui/material';
import { useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useState, type FormEvent } from 'react';
import { ApiError } from '../api/client';
import { SESSION_QUERY_KEY, setSession, signIn } from '../api/session';
import { errorText } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import { tokens } from '../theme/tokens';

// Demo sign-in: the user name and password go to the existing POST /auth/login.
// The role comes back from the API; the browser never chooses it.
export function LoginPage() {
  usePageTitle('Sign in');
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    setError(null);
    try {
      const session = await signIn(username.trim(), password);
      setSession(session);
      queryClient.setQueryData(SESSION_QUERY_KEY, session);
      setPassword('');
      await navigate({ to: '/alerts' });
    } catch (caught) {
      // The API's own reason only (for example, a wrong password). Never a field value.
      setError(caught instanceof ApiError && caught.status === 401 ? 'Incorrect user name or password.' : errorText(caught));
    } finally {
      setPending(false);
    }
  }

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
          Demo sign-in with a user name and password. The session ends when the page is reloaded.
        </Typography>
        {error && (
          <Alert severity="error" sx={{ mt: 2 }}>
            {error}
          </Alert>
        )}
        <Box component="form" onSubmit={(event) => void onSubmit(event)} noValidate sx={{ mt: 3 }}>
          <TextField
            label="User name"
            name="username"
            autoComplete="username"
            fullWidth
            required
            value={username}
            onChange={(event) => setUsername(event.target.value)}
          />
          <TextField
            label="Password"
            name="password"
            type="password"
            autoComplete="current-password"
            fullWidth
            required
            sx={{ mt: 2 }}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          <Button type="submit" variant="contained" disabled={pending || !username || !password} sx={{ mt: 3 }}>
            {pending ? 'Signing in...' : 'Sign in'}
          </Button>
        </Box>
      </Box>
    </Box>
  );
}
