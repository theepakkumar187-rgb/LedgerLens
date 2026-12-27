import { Group, Stack, Text, Title } from '@mantine/core';
import type { ReactNode } from 'react';

export interface PageHeaderProps {
  title: string;
  description?: ReactNode;
  /** Primary and secondary actions, right-aligned. */
  actions?: ReactNode;
  /** Small element next to the title, for example a StatusBadge. */
  badge?: ReactNode;
}

/** The single h1 of a page, with its description and actions. */
export function PageHeader({ title, description, actions, badge }: PageHeaderProps) {
  return (
    <Group justify="space-between" align="flex-start" wrap="wrap" gap="md" mb="lg">
      <Stack gap={4} style={{ minWidth: 0, flex: '1 1 320px' }}>
        <Group gap="sm" wrap="nowrap">
          <Title order={1}>{title}</Title>
          {badge}
        </Group>
        {description ? (
          <Text size="sm" c="dimmed" maw={720}>
            {description}
          </Text>
        ) : null}
      </Stack>
      {actions ? (
        <Group gap="xs" wrap="wrap">
          {actions}
        </Group>
      ) : null}
    </Group>
  );
}
