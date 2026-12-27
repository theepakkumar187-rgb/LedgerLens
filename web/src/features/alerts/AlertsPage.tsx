import { Card } from '@mantine/core';
import { IconBell } from '@tabler/icons-react';

import { EmptyState, PageHeader } from '../../components';

export function AlertsPage() {
  return (
    <>
      <PageHeader
        title="Alerts"
        description="Renewal dates, notice periods and budget thresholds that need attention."
      />
      <Card>
        <EmptyState
          icon={IconBell}
          title="No alerts"
          description="Alerts are raised by notification rules (Phase 3), for example 90 days before a notice period ends or when a budget line is 80% spent."
        />
      </Card>
    </>
  );
}
