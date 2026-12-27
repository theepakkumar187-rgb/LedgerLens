import { useQueryClient } from '@tanstack/react-query';
import type { User, UserManager } from 'oidc-client-ts';
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';

import { setAccessTokenProvider, setUnauthenticatedHandler } from '../../api/client';
import { AuthContext, type AuthContextValue, type AuthStatus, type AuthUser } from './authContext';
import { getUserManager } from './oidc';
import { safeReturnTo } from './returnTo';

function toAuthUser(user: User): AuthUser {
  const p = user.profile;
  return {
    subject: p.sub,
    name: p.name ?? p.preferred_username ?? p.email ?? p.sub,
    email: p.email ?? '',
  };
}

interface SignInState {
  returnTo?: string;
}

// The callback URL carries a one-time code; React StrictMode runs effects twice, so the exchange is
// shared per URL instead of being attempted twice.
const callbackExchanges = new Map<string, Promise<User>>();

export function AuthProvider({
  children,
  userManager,
}: {
  children: ReactNode;
  userManager?: UserManager;
}) {
  const manager = useMemo(() => userManager ?? getUserManager(), [userManager]);
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<AuthStatus>('loading');
  const [user, setUser] = useState<User | null>(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const userRef = useRef<User | null>(null);

  const applyUser = useCallback((next: User | null) => {
    userRef.current = next;
    setUser(next);
    setStatus(next && !next.expired ? 'authenticated' : 'unauthenticated');
  }, []);

  const expire = useCallback(async () => {
    await manager.removeUser();
    queryClient.clear();
    setSessionExpired(true);
    applyUser(null);
  }, [manager, queryClient, applyUser]);

  useEffect(() => {
    setAccessTokenProvider(() => userRef.current?.access_token ?? null);
    setUnauthenticatedHandler(() => {
      if (userRef.current) void expire();
    });
  }, [expire]);

  useEffect(() => {
    let cancelled = false;
    const restore = async () => {
      const stored = await manager.getUser();
      if (stored && !stored.expired) return stored;
      if (stored?.refresh_token) {
        try {
          return await manager.signinSilent();
        } catch {
          await manager.removeUser();
        }
      }
      return null;
    };
    restore()
      .catch(() => null)
      .then((restored) => {
        if (!cancelled) applyUser(restored);
      });

    const onLoaded = (loaded: User) => applyUser(loaded);
    const onExpired = () => {
      manager.signinSilent().catch(() => void expire());
    };
    manager.events.addUserLoaded(onLoaded);
    manager.events.addAccessTokenExpired(onExpired);
    return () => {
      cancelled = true;
      manager.events.removeUserLoaded(onLoaded);
      manager.events.removeAccessTokenExpired(onExpired);
    };
  }, [manager, applyUser, expire]);

  const signIn = useCallback(
    async (returnTo?: string) => {
      const state: SignInState = { returnTo: safeReturnTo(returnTo) };
      await manager.signinRedirect({ state });
    },
    [manager],
  );

  const completeSignIn = useCallback(async () => {
    const url = window.location.href;
    let exchange = callbackExchanges.get(url);
    if (!exchange) {
      exchange = manager.signinRedirectCallback(url);
      callbackExchanges.set(url, exchange);
    }
    const signedIn = await exchange;
    setSessionExpired(false);
    applyUser(signedIn);
    return safeReturnTo((signedIn.state as SignInState | undefined)?.returnTo);
  }, [manager, applyUser]);

  const signOut = useCallback(async () => {
    const idToken = userRef.current?.id_token;
    queryClient.clear();
    setSessionExpired(false);
    try {
      await manager.signoutRedirect({ id_token_hint: idToken });
    } catch {
      // Identity provider unreachable: still end the local session.
      await manager.removeUser();
      applyUser(null);
    }
  }, [manager, queryClient, applyUser]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user: user ? toAuthUser(user) : null,
      sessionExpired,
      signIn,
      completeSignIn,
      signOut,
    }),
    [status, user, sessionExpired, signIn, completeSignIn, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
