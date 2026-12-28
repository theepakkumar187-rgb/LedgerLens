import { Card, Group, Skeleton, Stack, Text, ThemeIcon, UnstyledButton } from '@mantine/core';
import type { Icon } from '@tabler/icons-react';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';

import classes from './KpiCard.module.css';

export interface KpiCardProps {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  icon: Icon;
  /** Opens the related list. */
  to?: string;
  loading?: boolean;
  tone?: 'default' | 'warning' | 'danger' | 'success';
}

/** A headline figure with its context; the whole card links to the list behind the number. */
export function KpiCard({
  label,
  value,
  hint,
  icon: IconComponent,
  to,
  loading,
  tone,
}: KpiCardProps) {
  const body = (
    <Group wrap="nowrap" align="flex-start" gap="sm">
      <ThemeIcon
        size={36}
        radius="md"
        variant="light"
        className={classes.icon}
        data-tone={tone ?? 'default'}
        aria-hidden
      >
        <IconComponent size={20} stroke={1.7} />
      </ThemeIcon>
      <Stack gap={2} style={{ minWidth: 0, flex: 1 }}>
        <Text size="xs" c="dimmed" fw={600} tt="uppercase" className={classes.label}>
          {label}
        </Text>
        {loading ? (
          <Skeleton height={26} width="60%" mt={2} />
        ) : (
          <Text fz={22} fw={650} lh={1.2} className={classes.value}>
            {value}
          </Text>
        )}
        {hint ? (
          <Text size="xs" c="dimmed" lineClamp={2}>
            {hint}
          </Text>
        ) : null}
      </Stack>
    </Group>
  );
  return (
    <Card padding="md" className={classes.card} data-tone={tone ?? 'default'}>
      {to ? (
        <UnstyledButton component={Link} to={to} className={classes.link}>
          {body}
        </UnstyledButton>
      ) : (
        body
      )}
    </Card>
  );
}
