import { QueryCache, QueryClient } from '@tanstack/react-query';
import { createRouter, type RouterHistory } from '@tanstack/react-router';
import { ApiError } from '../api/client';
import { SESSION_QUERY_KEY } from '../api/session';
import { routeTree } from './routes';

export function createAppQueryClient(onUnauthorised: () => void): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false } },
    queryCache: new QueryCache({
      // Any 401 from a data call ends the session. The session query has its
      // own handling in the route guard, so it is skipped here.
      onError: (error, query) => {
        if (error instanceof ApiError && error.status === 401 && query.queryKey[0] !== SESSION_QUERY_KEY[0]) {
          onUnauthorised();
        }
      },
    }),
  });
}

export function createAppRouter(options: { history?: RouterHistory; queryClient?: QueryClient } = {}) {
  const queryClient =
    options.queryClient ?? createAppQueryClient(() => void router.navigate({ to: '/login' }));
  const router = createRouter({
    routeTree,
    context: { queryClient },
    history: options.history,
    defaultPreload: false,
  });
  return { router, queryClient };
}

export type AppRouter = ReturnType<typeof createAppRouter>['router'];
