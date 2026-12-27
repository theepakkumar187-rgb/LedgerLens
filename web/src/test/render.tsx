import { MantineProvider } from '@mantine/core';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import type { ReactNode } from 'react';
import { createMemoryRouter, RouterProvider, type RouteObject } from 'react-router-dom';

import { identityKeys } from '../api/queryKeys';
import { AuthContext, type AuthContextValue } from '../app/auth/authContext';
import type { Me } from '../app/auth/sessionContext';
import { cssVariablesResolver, theme } from '../app/theme';

export function fakeAuth(overrides: Partial<AuthContextValue> = {}): AuthContextValue {
  return {
    status: 'authenticated',
    user: { subject: 'mock|test', name: 'Test User', email: 'test@ledgerlens.example' },
    sessionExpired: false,
    signIn: vi.fn(async () => {}),
    completeSignIn: vi.fn(async () => '/'),
    signOut: vi.fn(async () => {}),
    ...overrides,
  };
}

export function testQueryClient(me?: Me): QueryClient {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity }, mutations: { retry: false } },
  });
  if (me) client.setQueryData(identityKeys.me(), me);
  return client;
}

export function TestProviders({
  children,
  auth = fakeAuth(),
  queryClient = testQueryClient(),
}: {
  children: ReactNode;
  auth?: AuthContextValue;
  queryClient?: QueryClient;
}) {
  return (
    <MantineProvider theme={theme} cssVariablesResolver={cssVariablesResolver}>
      <QueryClientProvider client={queryClient}>
        <AuthContext.Provider value={auth}>{children}</AuthContext.Provider>
      </QueryClientProvider>
    </MantineProvider>
  );
}

/** Render a route tree at a URL with fake auth and an optional pre-loaded /me. */
export function renderRoutes(
  routes: RouteObject[],
  { path = '/', auth = fakeAuth(), me }: { path?: string; auth?: AuthContextValue; me?: Me } = {},
) {
  const router = createMemoryRouter(routes, {
    initialEntries: [path],
    future: {
      v7_relativeSplatPath: true,
      v7_fetcherPersist: true,
      v7_normalizeFormMethod: true,
      v7_partialHydration: true,
      v7_skipActionErrorRevalidation: true,
    },
  });
  const utils = render(
    <TestProviders auth={auth} queryClient={testQueryClient(me)}>
      <RouterProvider router={router} future={{ v7_startTransition: true }} />
    </TestProviders>,
  );
  return { ...utils, router };
}

export function renderWithProviders(ui: ReactNode) {
  return render(ui, { wrapper: ({ children }) => <TestProviders>{children}</TestProviders> });
}
