import { notifications } from '@mantine/notifications';
import { MutationCache, QueryClient } from '@tanstack/react-query';

import { ApiError, describeProblem } from '../api/problem';

declare module '@tanstack/react-query' {
  interface Register {
    mutationMeta: {
      /** Skip the global error notification (the caller shows the error inline). */
      silent?: boolean;
      /** Notification shown on success. */
      successMessage?: string;
    };
  }
}

/** Retry only failures a retry can fix: 5xx and network errors, twice. */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  return (error.kind === 'server' || error.kind === 'network') && failureCount < 2;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: shouldRetry,
        refetchOnWindowFocus: false,
        staleTime: 30_000,
      },
      mutations: { retry: false },
    },
    mutationCache: new MutationCache({
      onError: (error, _vars, _ctx, mutation) => {
        if (mutation.meta?.silent) return;
        const problem = describeProblem(error);
        if (problem.kind === 'unauthenticated') return;
        notifications.show({
          color: 'red',
          title: problem.title,
          message: problem.requestId
            ? `${problem.message} Reference: ${problem.requestId}`
            : problem.message,
        });
      },
      onSuccess: (_data, _vars, _ctx, mutation) => {
        const message = mutation.meta?.successMessage;
        if (message) notifications.show({ color: 'green', message });
      },
    }),
  });
}
