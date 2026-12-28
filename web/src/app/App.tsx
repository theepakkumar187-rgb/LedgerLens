import { createBrowserRouter, RouterProvider } from 'react-router-dom';

import { AppProviders } from './AppProviders';
import { ShellSkeleton } from './layout/ShellSkeleton';
import { routes } from './routes';

// While the first lazy page loads, the shell skeleton is shown (React Router 7 HydrateFallback).
const router = createBrowserRouter(
  routes.map((route) =>
    route.path === '/' ? { ...route, hydrateFallbackElement: <ShellSkeleton /> } : route,
  ),
);

export function App() {
  return (
    <AppProviders>
      <RouterProvider router={router} />
    </AppProviders>
  );
}
