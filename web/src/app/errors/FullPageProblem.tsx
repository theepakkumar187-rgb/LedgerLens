import { Center, Stack, VisuallyHidden } from '@mantine/core';

import { ProblemAlert } from '../../components/ProblemAlert';
import { Logo } from '../layout/Logo';

/** Used when the shell itself cannot load (for example /api/v1/me fails). */
export function FullPageProblem({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <Center component="main" mih="100vh" p="md" bg="var(--ll-app-bg)">
      <Stack w="100%" maw={520} gap="lg">
        <Logo />
        <VisuallyHidden component="h1">LedgerLens could not load</VisuallyHidden>
        <ProblemAlert error={error} onRetry={onRetry} />
      </Stack>
    </Center>
  );
}
