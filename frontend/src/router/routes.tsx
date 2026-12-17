import type { QueryClient } from '@tanstack/react-query';
import { createRootRouteWithContext, createRoute, Outlet, redirect } from '@tanstack/react-router';
import { ApiError } from '../api/client';
import { sessionQueryOptions } from '../api/session';
import { AppShell } from '../components/AppShell';
import { PlaceholderPage } from '../components/PlaceholderPage';
import { SkipLink } from '../components/SkipLink';
import { LoginPage } from '../pages/LoginPage';
import { SCREENS } from '../routes/screens';

export interface RouterContext {
  queryClient: QueryClient;
}

const rootRoute = createRootRouteWithContext<RouterContext>()({
  component: () => (
    <>
      <SkipLink />
      <Outlet />
    </>
  ),
  notFoundComponent: () => <PlaceholderPage screen={{ title: 'Page not found', allowedRoles: 'all' }} />,
});

const indexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  beforeLoad: () => {
    throw redirect({ to: '/alerts' });
  },
});

// Sign-in page. The reason search parameter tells the user why they landed here.
export const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/login',
  validateSearch: (search: Record<string, unknown>): { reason?: 'unavailable' } =>
    search.reason === 'unavailable' ? { reason: 'unavailable' } : {},
  component: LoginPage,
});

// Pathless layout for every signed-in screen. The session is checked before
// any child loads. A 401 goes to /login. Any other failure (404 from a backend
// that has no session route yet, or a network error) also goes to /login, with
// a message, so the app never crashes.
const shellRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: 'shell',
  beforeLoad: async ({ context }) => {
    try {
      await context.queryClient.fetchQuery(sessionQueryOptions);
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        throw redirect({ to: '/login' });
      }
      throw redirect({ to: '/login', search: { reason: 'unavailable' } });
    }
  },
  component: AppShell,
});

const alertsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/alerts',
  component: () => <PlaceholderPage screen={SCREENS.alerts} />,
});
const caseRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/cases/$caseId',
  component: () => <PlaceholderPage screen={SCREENS.case} />,
});
const sarDraftRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/cases/$caseId/sar/$draftId',
  component: () => <PlaceholderPage screen={SCREENS.sarDraft} />,
});
const screeningRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/screening',
  component: () => <PlaceholderPage screen={SCREENS.screening} />,
});
const kycRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/kyc',
  component: () => <PlaceholderPage screen={SCREENS.kyc} />,
});
const kycCaseRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/kyc/$kycId',
  component: () => <PlaceholderPage screen={SCREENS.kycCase} />,
});
const auditRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/audit',
  component: () => <PlaceholderPage screen={SCREENS.audit} />,
});
const adminRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/admin',
  component: () => <PlaceholderPage screen={SCREENS.admin} />,
});
const platformRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/platform',
  component: () => <PlaceholderPage screen={SCREENS.platform} />,
});

export const routeTree = rootRoute.addChildren([
  indexRoute,
  loginRoute,
  shellRoute.addChildren([
    alertsRoute,
    caseRoute,
    sarDraftRoute,
    screeningRoute,
    kycRoute,
    kycCaseRoute,
    auditRoute,
    adminRoute,
    platformRoute,
  ]),
]);
