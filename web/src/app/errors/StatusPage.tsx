import { Button, Group, Stack, Text, ThemeIcon, Title } from '@mantine/core';
import type { Icon } from '@tabler/icons-react';
import type { ReactNode } from 'react';

export interface StatusPageProps {
  code?: string;
  icon: Icon;
  title: string;
  message: ReactNode;
  actions?: ReactNode;
  /** Heading level: 1 when the status page is the whole page content. */
  order?: 1 | 2;
}

/** Shared layout for 403, 404 and error states. */
export function StatusPage({
  code,
  icon: IconComponent,
  title,
  message,
  actions,
  order = 1,
}: StatusPageProps) {
  return (
    <Stack align="center" justify="center" gap="sm" py={80} px="md" ta="center" mih={360}>
      <ThemeIcon size={56} radius="xl" variant="light" color="gray" aria-hidden>
        <IconComponent size={28} stroke={1.6} />
      </ThemeIcon>
      {code ? (
        <Text size="sm" fw={600} c="dimmed" tt="uppercase" style={{ letterSpacing: 1 }}>
          Error {code}
        </Text>
      ) : null}
      <Title order={order}>{title}</Title>
      <Text c="dimmed" size="sm" maw={480}>
        {message}
      </Text>
      {actions ? (
        <Group gap="xs" mt="sm">
          {actions}
        </Group>
      ) : null}
    </Stack>
  );
}

export function StatusPageButton({
  children,
  onClick,
}: {
  children: ReactNode;
  onClick: () => void;
}) {
  return (
    <Button variant="default" onClick={onClick}>
      {children}
    </Button>
  );
}
