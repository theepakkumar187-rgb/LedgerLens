import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { makeMe } from '../test/fixtures';
import { json, mockApi, route } from '../test/mockApi';
import { fakeAuth, renderRoutes } from '../test/render';
import { routes } from './routes';

function navLabels() {
  const nav = screen.getByRole('navigation', { name: 'Main' });
  return within(nav)
    .getAllByRole('link')
    .map((a) => a.textContent);
}

describe('application shell', () => {
  it('shows the sign-in page when signed out', async () => {
    renderRoutes(routes, {
      path: '/login',
      auth: fakeAuth({ status: 'unauthenticated', user: null }),
    });
    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sign in with single sign-on' })).toBeEnabled();
  });

  it('starts the OIDC redirect with the return path', async () => {
    const auth = fakeAuth({ status: 'unauthenticated', user: null });
    renderRoutes(routes, { path: '/login?returnTo=%2Finvoices', auth });
    await userEvent.click(
      await screen.findByRole('button', { name: 'Sign in with single sign-on' }),
    );
    expect(auth.signIn).toHaveBeenCalledWith('/invoices');
  });

  it('renders the dashboard with the role-filtered sidebar for a Viewer', async () => {
    renderRoutes(routes, { path: '/', me: makeMe('Viewer', { displayName: 'Vera Viewer' }) });
    expect(await screen.findByRole('heading', { level: 1, name: 'Dashboard' })).toBeInTheDocument();
    expect(navLabels()).toEqual(['Dashboard', 'Contracts', 'Vendors', 'Search', 'Chat']);
    expect(
      screen.getByRole('button', { name: 'Vera Viewer Viewer · IT Account menu' }),
    ).toBeInTheDocument();
  });

  it('shows breadcrumbs and the page title on a module page', async () => {
    mockApi([route('GET', /^\/api\/v1\/contracts$/, () => json({ items: [], nextCursor: null }))]);
    renderRoutes(routes, { path: '/contracts', me: makeMe('Owner') });
    expect(await screen.findByRole('heading', { level: 1, name: 'Contracts' })).toBeInTheDocument();
    const crumbs = screen.getByRole('navigation', { name: 'Breadcrumb' });
    expect(within(crumbs).getByRole('link', { name: 'Home' })).toHaveAttribute('href', '/');
    expect(within(crumbs).getByText('Contracts')).toHaveAttribute('aria-current', 'page');
    expect(await screen.findByText('No contracts yet')).toBeInTheDocument();
    expect(document.title).toBe('Contracts | LedgerLens');
  });

  it('shows 403 for an area outside the role, inside the shell', async () => {
    renderRoutes(routes, { path: '/exceptions', me: makeMe('Owner') });
    expect(
      await screen.findByRole('heading', { name: 'You do not have access to this page' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Main' })).toBeInTheDocument();
  });

  it('shows 404 for unknown paths', async () => {
    renderRoutes(routes, { path: '/no/such/page', me: makeMe('Admin') });
    expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeInTheDocument();
  });

  it('signs out from the user menu', async () => {
    const auth = fakeAuth();
    renderRoutes(routes, {
      path: '/',
      auth,
      me: makeMe('Finance', { displayName: 'Felix Finance' }),
    });
    await userEvent.click(
      await screen.findByRole('button', {
        name: 'Felix Finance Finance · All departments Account menu',
      }),
    );
    expect(
      await screen.findByText('All departments', { selector: '[data-testid="user-departments"]' }),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    expect(auth.signOut).toHaveBeenCalled();
  });
});
