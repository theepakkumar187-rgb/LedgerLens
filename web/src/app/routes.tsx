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

function lazyComponent(key: string, exportName: string, load: () => PageModule) {
  return async () => {
    const module = await load();
    const Component = module[exportName];
    if (!Component) throw new Error(`${exportName} not exported by the ${key} page module`);
    return { Component };
  };
}

/** A page below a navigation area, for example /contracts/:contractId. */
interface SubPage {
  path: string;
  exportName: string;
  load: () => PageModule;
  crumb: string;
  title: string;
  /** Extra permission on top of the area permission. */
  permission?: string;
}

/**
 * One guarded, lazily loaded page with its own error boundary, so a failing page never takes the
 * shell down. Path, label and permission come from the navigation config.
 */
function page(
  key: string,
  exportName: string,
  load: () => PageModule,
  subPages: SubPage[] = [],
): RouteObject {
  const item = navItem(key);
  const handle: RouteHandle = {
    crumb: key === 'dashboard' ? undefined : item.label,
    title: item.label,
  };
  const child: RouteObject = { index: true, lazy: lazyComponent(key, exportName, load) };
  const children: RouteObject[] = [
    child,
    ...subPages.map((sub): RouteObject => ({
      path: sub.path,
      handle: { crumb: sub.crumb, title: sub.title } satisfies RouteHandle,
      errorElement: <RouteErrorBoundary />,
      element: sub.permission ? <RequirePermission permission={sub.permission} /> : undefined,
      children: [{ index: true, lazy: lazyComponent(key, sub.exportName, sub.load) }],
    })),
  ];
  const guarded: RouteObject = {
    handle,
    errorElement: <RouteErrorBoundary />,
    element: <RequirePermission permission={item.permission} />,
    children,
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
      page('contracts', 'ContractsPage', () => import('../features/contracts/ContractsPage'), [
        {
          path: 'upload',
          exportName: 'UploadPage',
          load: () => import('../features/documents/UploadPage'),
          crumb: 'Upload',
          title: 'Upload documents',
          permission: 'documents:upload',
        },
        {
          path: ':contractId',
          exportName: 'ContractDetailPage',
          load: () => import('../features/contracts/ContractDetailPage'),
          crumb: 'Contract',
          title: 'Contract',
        },
      ]),
      page('review', 'ReviewQueuePage', () => import('../features/review/ReviewQueuePage')),
      page('invoices', 'InvoicesPage', () => import('../features/invoices/InvoicesPage'), [
        {
          path: ':invoiceId',
          exportName: 'InvoiceDetailPage',
          load: () => import('../features/invoices/InvoiceDetailPage'),
          crumb: 'Invoice',
          title: 'Invoice',
        },
      ]),
      page('exceptions', 'ExceptionsPage', () => import('../features/exceptions/ExceptionsPage')),
      page('budget', 'BudgetPage', () => import('../features/budget/BudgetPage'), [
        {
          path: 'import',
          exportName: 'BudgetImportPage',
          load: () => import('../features/budget/BudgetImportPage'),
          crumb: 'Import',
          title: 'Import budget',
          permission: 'budget:import',
        },
      ]),
      page('vendors', 'VendorsPage', () => import('../features/vendors/VendorsPage')),
      page('search', 'SearchPage', () => import('../features/search/SearchPage'), [
        {
          path: 'documents/:documentId',
          exportName: 'DocumentViewerPage',
          load: () => import('../features/search/DocumentViewerPage'),
          crumb: 'Document',
          title: 'Document',
          permission: 'documents:read',
        },
      ]),
      page('chat', 'ChatPage', () => import('../features/chat/ChatPage')),
      page('alerts', 'AlertsPage', () => import('../features/alerts/AlertsPage'), [
        {
          path: 'rules',
          exportName: 'NotificationRulesPage',
          load: () => import('../features/alerts/NotificationRulesPage'),
          crumb: 'Notification rules',
          title: 'Notification rules',
        },
      ]),
      page('admin', 'AdminPage', () => import('../features/admin/AdminPage')),
      {
        path: '*',
        element: <NotFoundPage />,
        handle: { crumb: 'Not found', title: 'Not found' } satisfies RouteHandle,
      },
    ],
  },
];
