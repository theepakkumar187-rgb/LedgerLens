import { Stack, Text, ThemeIcon, Title } from '@mantine/core';
import type { Icon } from '@tabler/icons-react';
import type { ReactNode } from 'react';

export interface EmptyStateProps {
  icon: Icon;
  title: string;
  /** Explain what will appear here and what the user can do next. */
  description: ReactNode;
  action?: ReactNode;
  /** Heading level for the title; defaults to h2 (a page has one h1, in PageHeader). */
  order?: 2 | 3 | 4;
}

export function EmptyState({
  icon: IconComponent,
  title,
  description,
  action,
  order = 2,
}: EmptyStateProps) {
  return (
    <Stack align="center" gap="xs" py={48} px="md" ta="center">
      <ThemeIcon size={48} radius="xl" variant="light" color="brand" aria-hidden>
        <IconComponent size={24} stroke={1.6} />
      </ThemeIcon>
      <Title order={order} fz="md" mt="xs">
        {title}
      </Title>
      <Text size="sm" c="dimmed" maw={460}>
        {description}
      </Text>
      {action ? <div style={{ marginTop: 8 }}>{action}</div> : null}
    </Stack>
  );
}
