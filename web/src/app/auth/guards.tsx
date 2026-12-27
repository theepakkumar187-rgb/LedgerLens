import type { ReactNode } from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';

import { ForbiddenPage } from '../errors/ForbiddenPage';
import { ShellSkeleton } from '../layout/ShellSkeleton';
import { useAuth } from './authContext';
import { useSession } from './sessionContext';

/** Sends signed-out users to /login and brings them back to where they were afterwards. */
export function RequireAuth({ children }: { children?: ReactNode }) {
  const { status, sessionExpired } = useAuth();
  const location = useLocation();

  if (status === 'loading') return <ShellSkeleton />;
  if (status === 'unauthenticated') {
    const params = new URLSearchParams({
      returnTo: `${location.pathname}${location.search}${location.hash}`,
    });
    if (sessionExpired) params.set('reason', 'expired');
    return <Navigate to={`/login?${params.toString()}`} replace />;
  }
  return children ?? <Outlet />;
}

/**
 * Renders the page only when the user has the permission; otherwise the 403 page. The API is the
 * real enforcement point; this keeps users out of screens that would only show errors.
 */
export function RequirePermission({
  permission,
  children,
}: {
  permission: string;
  children?: ReactNode;
}) {
  const { can } = useSession();
  if (!can(permission)) return <ForbiddenPage />;
  return children ?? <Outlet />;
}
