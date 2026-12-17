import type { QueryClient } from '@tanstack/react-query';
import { createRootRouteWithContext, createRoute, Outlet, redirect } from '@tanstack/react-router';
import { sessionQueryOptions } from '../api/session';
import { AppShell } from '../components/AppShell';
import { PlaceholderPage } from '../components/PlaceholderPage';
import { SkipLink } from '../components/SkipLink';
import { LoginPage } from '../pages/LoginPage';
import { CasesPage } from '../pages/CasesPage';
import { CaseWorkspacePage } from '../pages/CaseWorkspacePage';
import { FindingsPage } from '../pages/FindingsPage';
import { KycCasePage } from '../pages/KycCasePage';
import { KycListPage } from '../pages/KycListPage';
import { KycNewPage } from '../pages/KycNewPage';
import { SarEditorPage } from '../pages/SarEditorPage';
import { ScreeningPage } from '../pages/ScreeningPage';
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

// Sign-in page.
export const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/login',
  component: LoginPage,
});

// Pathless layout for every signed-in screen. Without a session in memory
// (signed out, or the page was reloaded), the user goes to /login.
const shellRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: 'shell',
  beforeLoad: async ({ context }) => {
    try {
      await context.queryClient.fetchQuery(sessionQueryOptions);
    } catch {
      throw redirect({ to: '/login' });
    }
  },
  component: AppShell,
});

const alertsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/alerts',
  component: FindingsPage,
});
const casesRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/cases',
  component: CasesPage,
});
const caseRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/cases/$caseId',
  component: CaseWorkspacePage,
});
const sarDraftRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/cases/$caseId/sar/$draftId',
  component: SarEditorPage,
});
const screeningRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/screening',
  component: ScreeningPage,
});
const kycRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/kyc',
  component: KycListPage,
});
const kycNewRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/kyc/new',
  component: KycNewPage,
});
const kycCaseRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: '/kyc/$kycId',
  component: KycCasePage,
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
    casesRoute,
    caseRoute,
    sarDraftRoute,
    screeningRoute,
    kycRoute,
    kycNewRoute,
    kycCaseRoute,
    auditRoute,
    adminRoute,
    platformRoute,
  ]),
]);
