import { MantineProvider } from '@mantine/core';
import { ModalsProvider } from '@mantine/modals';
import { Notifications } from '@mantine/notifications';
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import type { UserManager } from 'oidc-client-ts';
import { useState, type ReactNode } from 'react';

import { AuthProvider } from './auth/AuthProvider';
import { createQueryClient } from './queryClient';
import { cssVariablesResolver, theme } from './theme';

export function AppProviders({
  children,
  queryClient,
  userManager,
}: {
  children: ReactNode;
  queryClient?: QueryClient;
  userManager?: UserManager;
}) {
  const [client] = useState(() => queryClient ?? createQueryClient());
  return (
    <MantineProvider
      theme={theme}
      cssVariablesResolver={cssVariablesResolver}
      defaultColorScheme="light"
    >
      <Notifications position="top-right" limit={4} />
      <QueryClientProvider client={client}>
        <AuthProvider userManager={userManager}>
          <ModalsProvider>{children}</ModalsProvider>
        </AuthProvider>
      </QueryClientProvider>
    </MantineProvider>
  );
}
