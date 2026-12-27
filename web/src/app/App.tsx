import { createBrowserRouter, RouterProvider } from 'react-router-dom';

import { AppProviders } from './AppProviders';
import { ShellSkeleton } from './layout/ShellSkeleton';
import { routes } from './routes';

const router = createBrowserRouter(routes, {
  future: {
    v7_relativeSplatPath: true,
    v7_fetcherPersist: true,
    v7_normalizeFormMethod: true,
    v7_partialHydration: true,
    v7_skipActionErrorRevalidation: true,
  },
});

export function App() {
  return (
    <AppProviders>
      <RouterProvider
        router={router}
        future={{ v7_startTransition: true }}
        fallbackElement={<ShellSkeleton />}
      />
    </AppProviders>
  );
}
