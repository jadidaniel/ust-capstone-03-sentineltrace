import { Box, List, ListItem, ListItemButton, ListItemText, Typography } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { Link, Outlet, useNavigate } from '@tanstack/react-router';
import { Button } from '@mui/material';
import { signOut } from '../api/session';
import { useQueryClient } from '@tanstack/react-query';
import { sessionQueryOptions } from '../api/session';
import { hasAnyRole } from '../auth/roles';
import { tokens } from '../theme/tokens';
import { SCREENS } from '../routes/screens';

// Side navigation entries, one per top-level screen that has a navLabel.
const NAV_ITEMS = [
  { label: SCREENS.alerts.navLabel, to: '/alerts', roles: SCREENS.alerts.allowedRoles },
  { label: SCREENS.cases.navLabel, to: '/cases', roles: SCREENS.cases.allowedRoles },
  { label: SCREENS.screening.navLabel, to: '/screening', roles: SCREENS.screening.allowedRoles },
  { label: SCREENS.kyc.navLabel, to: '/kyc', roles: SCREENS.kyc.allowedRoles },
  { label: SCREENS.audit.navLabel, to: '/audit', roles: SCREENS.audit.allowedRoles },
  { label: SCREENS.admin.navLabel, to: '/admin', roles: SCREENS.admin.allowedRoles },
  { label: SCREENS.platform.navLabel, to: '/platform', roles: SCREENS.platform.allowedRoles },
] as const;

export function AppShell() {
  const { data: session } = useQuery(sessionQueryOptions);
  const roles = session?.roles ?? [];
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  async function onSignOut() {
    // The backend clears the session cookie. If the identity provider has an end-session page,
    // the browser goes there next so that session ends too; it returns to /login.
    const endSessionUrl = await signOut();
    queryClient.clear();
    if (endSessionUrl !== null) {
      window.location.assign(endSessionUrl);
      return;
    }
    await navigate({ to: '/login' });
  }

  // Nav visibility is a UI convenience only. The server is authoritative for
  // every route and action (TECH_SPEC 8.2); hiding an item is never the check.
  const visibleItems = NAV_ITEMS.filter((item) => hasAnyRole(roles, item.roles));

  return (
    <Box sx={{ minHeight: '100vh', display: 'flex', flexDirection: 'column' }}>
      <Box
        component="header"
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          px: 3,
          py: 1.5,
          bgcolor: 'background.paper',
          borderBottom: `1px solid ${tokens.border}`,
        }}
      >
        <Typography component="p" sx={{ fontWeight: 700, color: tokens.navy }}>
          SentinelTrace
        </Typography>
        {roles.length > 0 && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
            <Typography variant="body2" color="text.secondary">
              Signed in as: {roles.join(', ')}
            </Typography>
            <Button size="small" variant="outlined" onClick={() => void onSignOut()}>
              Sign out
            </Button>
          </Box>
        )}
      </Box>
      <Box sx={{ display: 'flex', flex: 1 }}>
        <Box
          component="nav"
          aria-label="Main"
          sx={{ width: 220, flexShrink: 0, bgcolor: tokens.navy, color: tokens.sidebarText, py: 2 }}
        >
          {visibleItems.length === 0 ? (
            <Typography variant="body2" sx={{ px: 2, color: tokens.sidebarText }}>
              No screens are available for your role.
            </Typography>
          ) : (
            <List disablePadding>
              {visibleItems.map((item) => (
                <ListItem key={item.to} disablePadding>
                  <ListItemButton
                    component={Link}
                    to={item.to}
                    sx={{ color: tokens.sidebarText, '&:hover': { bgcolor: tokens.sidebarHover } }}
                  >
                    <ListItemText primary={item.label} />
                  </ListItemButton>
                </ListItem>
              ))}
            </List>
          )}
        </Box>
        <Box component="main" id="main-content" tabIndex={-1} sx={{ flex: 1, p: 3, outline: 'none' }}>
          <Outlet />
        </Box>
      </Box>
    </Box>
  );
}
