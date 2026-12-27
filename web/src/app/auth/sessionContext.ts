import { createContext, useContext } from 'react';

import type { components } from '../../api/generated/schema';

export type Me = components['schemas']['MeResponse'];

export interface SessionValue {
  me: Me;
  can: (permission: string) => boolean;
}

export const SessionContext = createContext<SessionValue | null>(null);

/** The signed-in user's profile and permissions. Only available inside the authenticated shell. */
export function useSession(): SessionValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error('useSession must be used inside SessionProvider');
  return value;
}

export function makeSession(me: Me): SessionValue {
  const granted = new Set(me.permissions);
  return { me, can: (permission) => granted.has(permission) };
}
