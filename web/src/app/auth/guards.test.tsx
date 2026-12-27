import { screen } from '@testing-library/react';
import { Outlet, useLocation, type RouteObject } from 'react-router-dom';

import { makeMe } from '../../test/fixtures';
import { fakeAuth, renderRoutes } from '../../test/render';
import { RequireAuth, RequirePermission } from './guards';
import { SessionProvider } from './SessionProvider';
import { safeReturnTo } from './returnTo';

function LoginProbe() {
  const location = useLocation();
  return <p>login page {location.search}</p>;
}

const routes: RouteObject[] = [
  { path: '/login', element: <LoginProbe /> },
  {
    path: '/',
    element: (
      <RequireAuth>
        <SessionProvider>
          <Outlet />
        </SessionProvider>
      </RequireAuth>
    ),
    children: [
      { index: true, element: <p>home</p> },
      {
        path: 'admin',
        element: <RequirePermission permission="admin:access" />,
        children: [{ index: true, element: <p>admin area</p> }],
      },
    ],
  },
];

describe('RequireAuth', () => {
  it('redirects signed-out users to /login with the return path', async () => {
    renderRoutes(routes, {
      path: '/admin?tab=audit',
      auth: fakeAuth({ status: 'unauthenticated', user: null }),
    });
    expect(await screen.findByText(/login page/)).toHaveTextContent(
      `?returnTo=${encodeURIComponent('/admin?tab=audit')}`,
    );
  });

  it('marks the redirect when the session expired', async () => {
    renderRoutes(routes, {
      path: '/',
      auth: fakeAuth({ status: 'unauthenticated', user: null, sessionExpired: true }),
    });
    expect(await screen.findByText(/login page/)).toHaveTextContent('reason=expired');
  });

  it('shows a loading state while the session is restored', () => {
    renderRoutes(routes, { auth: fakeAuth({ status: 'loading', user: null }) });
    expect(screen.queryByText('home')).not.toBeInTheDocument();
    expect(screen.queryByText(/login page/)).not.toBeInTheDocument();
  });
});

describe('RequirePermission', () => {
  it('renders the page when the role has the permission', async () => {
    renderRoutes(routes, { path: '/admin', me: makeMe('Admin') });
    expect(await screen.findByText('admin area')).toBeInTheDocument();
  });

  it('renders the 403 page without the content when it does not', async () => {
    renderRoutes(routes, { path: '/admin', me: makeMe('Viewer') });
    expect(
      await screen.findByRole('heading', { name: 'You do not have access to this page' }),
    ).toBeInTheDocument();
    expect(screen.queryByText('admin area')).not.toBeInTheDocument();
  });
});

describe('safeReturnTo', () => {
  it.each([
    ['/contracts?x=1', '/contracts?x=1'],
    ['https://evil.example', '/'],
    ['//evil.example', '/'],
    ['/\\evil.example', '/'],
    ['/login?returnTo=/x', '/'],
    [null, '/'],
  ])('%s -> %s', (input, expected) => {
    expect(safeReturnTo(input)).toBe(expected);
  });
});
