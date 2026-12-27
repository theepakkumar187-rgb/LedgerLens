import { Group, Paper, SimpleGrid, Skeleton, Stack } from '@mantine/core';

/** Placeholder while a page's data loads; mirrors PageHeader plus content. */
export function PageSkeleton({ cards = 0, rows = 6 }: { cards?: number; rows?: number }) {
  return (
    <Stack gap="lg" aria-busy="true" aria-label="Loading">
      <Stack gap={8}>
        <Skeleton height={26} width={240} />
        <Skeleton height={14} width={420} />
      </Stack>
      {cards > 0 ? (
        <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }}>
          {Array.from({ length: cards }, (_, i) => (
            <Paper key={i} withBorder p="lg">
              <Skeleton height={12} width="50%" mb="sm" />
              <Skeleton height={24} width="70%" />
            </Paper>
          ))}
        </SimpleGrid>
      ) : null}
      <TableSkeleton rows={rows} />
    </Stack>
  );
}

export function TableSkeleton({ rows = 6, columns = 5 }: { rows?: number; columns?: number }) {
  return (
    <Paper withBorder p="md" aria-hidden>
      <Stack gap="sm">
        <Group gap="md">
          {Array.from({ length: columns }, (_, i) => (
            <Skeleton key={i} height={12} style={{ flex: 1 }} />
          ))}
        </Group>
        {Array.from({ length: rows }, (_, r) => (
          <Group key={r} gap="md">
            {Array.from({ length: columns }, (_, c) => (
              <Skeleton key={c} height={10} style={{ flex: 1 }} />
            ))}
          </Group>
        ))}
      </Stack>
    </Paper>
  );
}
