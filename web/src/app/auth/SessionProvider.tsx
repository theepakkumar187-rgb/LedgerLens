import { useQuery } from '@tanstack/react-query';
import { useMemo, type ReactNode } from 'react';

import { api, unwrap } from '../../api/client';
import { identityKeys } from '../../api/queryKeys';
import { FullPageProblem } from '../errors/FullPageProblem';
import { ShellSkeleton } from '../layout/ShellSkeleton';
import { makeSession, SessionContext } from './sessionContext';

function useMeQuery() {
  return useQuery({
    queryKey: identityKeys.me(),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/me', { signal })),
    staleTime: 5 * 60_000,
  });
}

/** Loads /api/v1/me once signed in and provides roles, departments and permissions. */
export function SessionProvider({ children }: { children: ReactNode }) {
  const me = useMeQuery();
  const session = useMemo(() => (me.data ? makeSession(me.data) : null), [me.data]);

  if (me.isPending) return <ShellSkeleton />;
  if (!session) return <FullPageProblem error={me.error} onRetry={() => void me.refetch()} />;
  return <SessionContext.Provider value={session}>{children}</SessionContext.Provider>;
}
