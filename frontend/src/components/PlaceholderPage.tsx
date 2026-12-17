import { Alert, Box, Typography } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { sessionQueryOptions } from '../api/session';
import { hasAnyRole } from '../auth/roles';
import type { ScreenSpec } from '../routes/screens';
import { usePageTitle } from './usePageTitle';

// Placeholder only: no data and no actions. Real screens replace this component.
export function PlaceholderPage({ screen }: { screen: ScreenSpec }) {
  usePageTitle(screen.title);
  const { data: session } = useQuery(sessionQueryOptions);

  const rolesText =
    screen.allowedRoles === 'all' ? 'All signed-in users' : screen.allowedRoles.join(', ');
  // UI convenience only: the server decides access (TECH_SPEC 8.2).
  const roleMismatch =
    screen.allowedRoles !== 'all' && session !== undefined && !hasAnyRole(session.roles, screen.allowedRoles);

  return (
    <Box component="section" aria-labelledby="page-title">
      <Typography variant="h1" id="page-title">
        {screen.title}
      </Typography>
      <Typography sx={{ mt: 1 }}>
        This screen is a placeholder. It is not built yet and shows no data.
      </Typography>
      <Typography sx={{ mt: 1 }}>Roles allowed: {rolesText}</Typography>
      {roleMismatch && (
        <Alert severity="info" sx={{ mt: 2 }}>
          Your role does not include this screen. The server enforces access; this notice is only a convenience.
        </Alert>
      )}
    </Box>
  );
}
