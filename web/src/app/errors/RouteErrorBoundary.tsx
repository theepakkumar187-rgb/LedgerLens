import { Box, Button, VisuallyHidden } from '@mantine/core';
import { IconBug } from '@tabler/icons-react';
import { isRouteErrorResponse, useNavigate, useRouteError } from 'react-router-dom';

import { ApiError } from '../../api/problem';
import { ProblemAlert } from '../../components/ProblemAlert';
import { ForbiddenPage } from './ForbiddenPage';
import { NotFoundPage } from './NotFoundPage';
import { StatusPage } from './StatusPage';

/**
 * Error boundary for one page (react-router errorElement). The shell stays usable; only the page
 * content is replaced. API Problem Details map to the 403, 404 and retry states.
 */
export function RouteErrorBoundary() {
  const error = useRouteError();
  const navigate = useNavigate();

  if (isRouteErrorResponse(error) && error.status === 404) return <NotFoundPage />;
  if (error instanceof ApiError && error.kind === 'forbidden') return <ForbiddenPage />;
  if (error instanceof ApiError && error.kind === 'notFound') return <NotFoundPage />;

  if (error instanceof ApiError) {
    return (
      <Box maw={720} mx="auto" py="xl">
        <VisuallyHidden component="h1">This page could not load</VisuallyHidden>
        <ProblemAlert error={error} onRetry={() => navigate(0)} />
      </Box>
    );
  }

  if (import.meta.env.DEV) console.error(error);
  return (
    <StatusPage
      icon={IconBug}
      title="This page ran into a problem"
      message="Something unexpected happened while showing this page. The rest of LedgerLens still works. Reload the page to try again."
      actions={
        <>
          <Button onClick={() => navigate(0)}>Reload page</Button>
          <Button variant="default" onClick={() => navigate('/')}>
            Go to dashboard
          </Button>
        </>
      }
    />
  );
}
