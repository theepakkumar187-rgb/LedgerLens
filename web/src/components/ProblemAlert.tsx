import { Alert, Button, Group, List, Stack, Text } from '@mantine/core';
import {
  IconAlertCircle,
  IconClockPause,
  IconLock,
  IconRefresh,
  IconWifiOff,
} from '@tabler/icons-react';
import { useEffect, useState } from 'react';

import { describeProblem, type ProblemKind } from '../api/problem';

const KIND_STYLE: Record<ProblemKind, { color: string; icon: typeof IconAlertCircle }> = {
  unauthenticated: { color: 'yellow', icon: IconLock },
  forbidden: { color: 'gray', icon: IconLock },
  notFound: { color: 'gray', icon: IconAlertCircle },
  conflict: { color: 'yellow', icon: IconRefresh },
  validation: { color: 'red', icon: IconAlertCircle },
  rateLimited: { color: 'yellow', icon: IconClockPause },
  server: { color: 'red', icon: IconAlertCircle },
  network: { color: 'red', icon: IconWifiOff },
  client: { color: 'red', icon: IconAlertCircle },
};

function useCountdown(seconds: number | null): number | null {
  const [left, setLeft] = useState(seconds);
  useEffect(() => {
    setLeft(seconds);
    if (seconds === null || seconds <= 0) return;
    const timer = window.setInterval(() => {
      setLeft((s) => (s === null || s <= 1 ? 0 : s - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [seconds]);
  return left;
}

export interface ProblemAlertProps {
  error: unknown;
  /** Shown for retryable problems (5xx, network, 429 once the wait is over, 409/412 reload). */
  onRetry?: () => void;
  title?: string;
}

/** Maps an API Problem Details error (or any thrown value) to a consistent, accessible alert. */
export function ProblemAlert({ error, onRetry, title }: ProblemAlertProps) {
  const problem = describeProblem(error);
  const style = KIND_STYLE[problem.kind];
  const Icon = style.icon;
  const waitLeft = useCountdown(problem.kind === 'rateLimited' ? problem.retryAfterSeconds : null);
  const waiting = waitLeft !== null && waitLeft > 0;
  const message =
    problem.kind === 'rateLimited' && waiting
      ? `Try again in ${waitLeft} seconds.`
      : problem.kind === 'rateLimited'
        ? 'You can try again now.'
        : problem.message;

  return (
    <Alert
      role="alert"
      variant="light"
      color={style.color}
      radius="md"
      title={title ?? problem.title}
      icon={<Icon size={18} aria-hidden />}
      styles={{ message: { color: 'var(--mantine-color-text)' } }}
    >
      <Stack gap="xs">
        <Text size="sm">{message}</Text>
        {problem.fieldErrors.length > 0 && (
          <List size="sm" spacing={2}>
            {problem.fieldErrors.map((e) => (
              <List.Item key={`${e.pointer}:${e.detail}`}>
                {e.pointer ? <strong>{e.pointer.split('/').pop()}: </strong> : null}
                {e.detail}
              </List.Item>
            ))}
          </List>
        )}
        {(onRetry && problem.retryable) || problem.requestId ? (
          <Group justify="space-between" gap="sm">
            {onRetry && problem.retryable ? (
              <Button
                size="xs"
                variant="default"
                leftSection={<IconRefresh size={14} aria-hidden />}
                onClick={onRetry}
                disabled={waiting}
              >
                {problem.kind === 'conflict' ? 'Reload' : 'Try again'}
              </Button>
            ) : (
              <span />
            )}
            {problem.requestId ? (
              <Text size="xs" c="dimmed">
                Reference: <code>{problem.requestId}</code>
              </Text>
            ) : null}
          </Group>
        ) : null}
      </Stack>
    </Alert>
  );
}
