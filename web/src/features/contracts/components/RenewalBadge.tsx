import { Group, Stack, Text } from '@mantine/core';

import { DateText, StatusBadge } from '../../../components';
import { daysUntil } from '../format';

export interface RenewalBadgeProps {
  renewalDate: string | null | undefined;
  termStatus: string;
  autoRenew?: boolean | null;
  /** Hide the date and show the badge only. */
  compact?: boolean;
}

function label(termStatus: string, days: number | null, autoRenew?: boolean | null): string {
  if (termStatus === 'expired') return 'Expired';
  if (termStatus === 'unknown' || days === null) return 'No end date';
  if (termStatus === 'expiring') {
    const when = days === 0 ? 'today' : `in ${days} ${days === 1 ? 'day' : 'days'}`;
    return autoRenew ? `Renews ${when}` : `Ends ${when}`;
  }
  return autoRenew ? 'Auto-renews' : 'Active';
}

/** Renewal state as text plus tone (never colour alone), with the date underneath. */
export function RenewalBadge({ renewalDate, termStatus, autoRenew, compact }: RenewalBadgeProps) {
  const days = renewalDate ? daysUntil(renewalDate) : null;
  const tone =
    termStatus === 'expired'
      ? 'danger'
      : termStatus === 'expiring'
        ? 'warning'
        : termStatus === 'active'
          ? 'success'
          : 'neutral';
  const badge = (
    <StatusBadge
      status={termStatus}
      tone={tone}
      label={label(termStatus, days, autoRenew)}
      size="sm"
    />
  );
  if (compact || !renewalDate) return badge;
  return (
    <Stack gap={2} align="flex-start">
      {badge}
      <Group gap={4} wrap="nowrap">
        <Text size="xs" c="dimmed">
          {autoRenew ? 'Next renewal' : 'Term ends'}
        </Text>
        <DateText value={renewalDate} size="xs" />
      </Group>
    </Stack>
  );
}
