import { createContext, useContext } from 'react';

export type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated';

export interface AuthUser {
  subject: string;
  name: string;
  email: string;
}

export interface AuthContextValue {
  status: AuthStatus;
  user: AuthUser | null;
  /** True when the session ended on its own (expired or rejected), not by signing out. */
  sessionExpired: boolean;
  signIn: (returnTo?: string) => Promise<void>;
  /** Completes the redirect from the identity provider and returns the post-login path. */
  completeSignIn: () => Promise<string>;
  signOut: () => Promise<void>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error('useAuth must be used inside AuthProvider');
  return value;
}
