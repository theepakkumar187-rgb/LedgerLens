import type { ComponentType } from 'react';
import type { RouteObject } from 'react-router-dom';

import { CallbackPage } from './auth/CallbackPage';
import { RequireAuth, RequirePermission } from './auth/guards';
import { LoginPage } from './auth/LoginPage';
import { SignedOutPage } from './auth/SignedOutPage';
import { NotFoundPage } from './errors/NotFoundPage';
import { RouteErrorBoundary } from './errors/RouteErrorBoundary';
import { AppLayout } from './layout/AppLayout';
import type { RouteHandle } from './layout/routeHandle';
import { navItem } from './navigation';

type PageModule = Promise<Record<string, ComponentType>>;

/**
 * One guarded, lazily loaded page with its own error boundary, so a failing page never takes the
 * shell down. Path, label and permission come from the navigation config.
 */
function page(key: string, exportName: string, load: () => PageModule): RouteObject {
  const item = navItem(key);
  const handle: RouteHandle = {
    crumb: key === 'dashboard' ? undefined : item.label,
    title: item.label,
  };
  const child: RouteObject = {
    index: true,
    lazy: async () => {
      const module = await load();
      const Component = module[exportName];
      if (!Component) throw new Error(`${exportName} not exported by the ${key} page module`);
      return { Component };
    },
  };
  const guarded: RouteObject = {
    handle,
    errorElement: <RouteErrorBoundary />,
    element: <RequirePermission permission={item.permission} />,
    children: [child],
  };
  return key === 'dashboard' ? guarded : { ...guarded, path: item.path.slice(1) };
}

export const routes: RouteObject[] = [
  { path: '/login', element: <LoginPage /> },
  { path: '/auth/callback', element: <CallbackPage /> },
  { path: '/signed-out', element: <SignedOutPage /> },
  {
    path: '/',
    element: (
      <RequireAuth>
        <AppLayout />
      </RequireAuth>
    ),
    handle: { crumb: 'Home' } satisfies RouteHandle,
    errorElement: <RouteErrorBoundary />,
    children: [
      page('dashboard', 'DashboardPage', () => import('../features/dashboard/DashboardPage')),
      page('contracts', 'ContractsPage', () => import('../features/contracts/ContractsPage')),
      page('review', 'ReviewQueuePage', () => import('../features/review/ReviewQueuePage')),
      page('invoices', 'InvoicesPage', () => import('../features/invoices/InvoicesPage')),
      page('exceptions', 'ExceptionsPage', () => import('../features/exceptions/ExceptionsPage')),
      page('budget', 'BudgetPage', () => import('../features/budget/BudgetPage')),
      page('vendors', 'VendorsPage', () => import('../features/vendors/VendorsPage')),
      page('search', 'SearchPage', () => import('../features/search/SearchPage')),
      page('chat', 'ChatPage', () => import('../features/chat/ChatPage')),
      page('alerts', 'AlertsPage', () => import('../features/alerts/AlertsPage')),
      page('admin', 'AdminPage', () => import('../features/admin/AdminPage')),
      {
        path: '*',
        element: <NotFoundPage />,
        handle: { crumb: 'Not found', title: 'Not found' } satisfies RouteHandle,
      },
    ],
  },
];
