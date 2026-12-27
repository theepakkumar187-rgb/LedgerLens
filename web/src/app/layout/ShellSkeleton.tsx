import { Box, Group, Skeleton, Stack } from '@mantine/core';

import { PageSkeleton } from '../../components/Skeletons';

/** Placeholder for the whole shell while the session loads. */
export function ShellSkeleton() {
  return (
    <Box mih="100vh" bg="var(--ll-app-bg)" aria-busy="true">
      <Group
        h={56}
        px="md"
        justify="space-between"
        style={{ borderBottom: '1px solid var(--ll-border)', background: 'var(--ll-surface)' }}
      >
        <Skeleton height={28} width={140} />
        <Skeleton height={32} width={360} visibleFrom="sm" />
        <Skeleton height={32} circle />
      </Group>
      <Group align="stretch" gap={0} wrap="nowrap">
        <Stack
          w={248}
          p="md"
          gap="sm"
          visibleFrom="sm"
          mih="calc(100vh - 56px)"
          style={{ borderRight: '1px solid var(--ll-border)', background: 'var(--ll-surface)' }}
        >
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} height={28} />
          ))}
        </Stack>
        <Box p="lg" style={{ flex: 1 }}>
          <PageSkeleton cards={4} />
        </Box>
      </Group>
    </Box>
  );
}
