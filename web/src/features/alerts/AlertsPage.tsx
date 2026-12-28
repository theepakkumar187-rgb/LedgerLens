import { Anchor, Badge, Button, Group, Select, Stack, Tabs, Text, Tooltip } from '@mantine/core';
import {
  IconBellCheck,
  IconBellRinging,
  IconCalendarQuestion,
  IconMail,
  IconPlayerPlay,
  IconRepeat,
  IconSettings,
} from '@tabler/icons-react';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';

import { useSession } from '../../app/auth/sessionContext';
import {
  DataTable,
  DateText,
  MoneyText,
  PageHeader,
  StatusBadge,
  useCursorPagination,
  type DataTableColumn,
} from '../../components';
import {
  EVENT_LABELS,
  useAcknowledge,
  useAlerts,
  useDateQueue,
  useRunAlerts,
  type Alert,
  type AlertListParams,
  type QueueItem,
} from './api';

function daysUntil(date: string): number {
  const today = new Date();
  const start = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.round((Date.parse(`${date}T00:00:00Z`) - start) / 86_400_000);
}

function AlertList() {
  const { can } = useSession();
  const [status, setStatus] = useState<'open' | 'acknowledged'>('open');
  const [eventType, setEventType] = useState<string | null>(null);
  const pages = useCursorPagination(25);
  const params: AlertListParams = {
    status,
    eventType: (eventType as AlertListParams['eventType']) ?? undefined,
    limit: pages.pageSize,
    cursor: pages.cursor ?? undefined,
  };
  const query = useAlerts(params);
  const acknowledge = useAcknowledge();
  const columns: DataTableColumn<Alert>[] = [
    {
      id: 'when',
      header: 'Date',
      alwaysVisible: true,
      cell: (a) => {
        const days = daysUntil(a.eventDate);
        return (
          <Stack gap={0}>
            <DateText value={a.eventDate} size="sm" fw={600} />
            <Text size="xs" c={days <= 14 ? 'red.9' : 'dimmed'}>
              {days >= 0 ? `in ${days} day${days === 1 ? '' : 's'}` : `${-days} days ago`}
            </Text>
          </Stack>
        );
      },
    },
    {
      id: 'event',
      header: 'Event',
      cell: (a) => (
        <StatusBadge
          status={a.eventType === 'notice_deadline' ? 'expiring' : 'pending'}
          label={EVENT_LABELS[a.eventType] ?? a.eventType}
          size="sm"
        />
      ),
    },
    {
      id: 'contract',
      header: 'Contract',
      cell: (a) => (
        <Stack gap={0}>
          <Anchor
            component={Link}
            to={`/contracts/${a.contractId}`}
            size="sm"
            onClick={(e) => e.stopPropagation()}
          >
            {a.contractTitle ?? 'Contract'}
          </Anchor>
          <Text size="xs" c="dimmed">
            {a.vendorName ?? 'Unknown vendor'} · {a.departmentName}
          </Text>
        </Stack>
      ),
    },
    {
      id: 'value',
      header: 'Annual value',
      align: 'right',
      cell: (a) => <MoneyText value={a.annualValue} size="sm" fallback="Not stated" />,
    },
    {
      id: 'rule',
      header: 'Rule',
      cell: (a) => (
        <Stack gap={0}>
          <Text size="sm">{a.ruleName}</Text>
          <Text size="xs" c="dimmed">
            {a.daysBefore} days before{a.caughtUp ? ' · sent late after a missed run' : ''}
          </Text>
        </Stack>
      ),
    },
    {
      id: 'delivery',
      header: 'Sent',
      cell: (a) => {
        const sent = a.deliveries.filter((d) => d.status === 'sent').map((d) => d.channel);
        return sent.length ? (
          <Group gap={4}>
            {sent.includes('email') ? (
              <Tooltip label="Email sent">
                <Badge
                  size="sm"
                  variant="light"
                  color="gray"
                  radius="sm"
                  leftSection={<IconMail size={12} aria-hidden />}
                >
                  Email
                </Badge>
              </Tooltip>
            ) : null}
            {sent.includes('teams') ? (
              <Badge size="sm" variant="light" color="gray" radius="sm">
                Teams
              </Badge>
            ) : null}
          </Group>
        ) : (
          <Text size="xs" c="dimmed">
            Queued
          </Text>
        );
      },
    },
    {
      id: 'actions',
      header: 'Actions',
      align: 'right',
      alwaysVisible: true,
      cell: (a) =>
        a.status === 'open' && can('alerts:acknowledge') ? (
          <Button
            size="compact-sm"
            variant="default"
            leftSection={<IconBellCheck size={14} aria-hidden />}
            loading={acknowledge.isPending && acknowledge.variables?.id === a.id}
            onClick={() => acknowledge.mutate(a)}
            aria-label={`Acknowledge ${EVENT_LABELS[a.eventType] ?? 'alert'} for ${a.contractTitle ?? 'contract'}`}
          >
            Acknowledge
          </Button>
        ) : a.acknowledgedAt ? (
          <Text size="xs" c="dimmed">
            {a.acknowledgedByName ?? 'Acknowledged'}
          </Text>
        ) : null,
    },
  ];
  return (
    <DataTable<Alert>
      caption="Alerts"
      columns={columns}
      data={query.data?.items}
      loading={query.isPending}
      fetching={query.isFetching}
      error={query.error}
      onRetry={() => void query.refetch()}
      getRowId={(a) => a.id}
      storageKey="alerts"
      empty={{
        icon: IconBellRinging,
        title: status === 'open' ? 'No open alerts' : 'No acknowledged alerts',
        description:
          'Alerts are created every day from the notification rules, for renewals and the last day to give notice.',
      }}
      toolbar={
        <Group gap="xs">
          <Select
            size="xs"
            w={160}
            aria-label="Alert status"
            data={[
              { value: 'open', label: 'Open' },
              { value: 'acknowledged', label: 'Acknowledged' },
            ]}
            value={status}
            onChange={(v) => {
              setStatus((v as 'open' | 'acknowledged') ?? 'open');
              pages.reset();
            }}
            allowDeselect={false}
          />
          <Select
            size="xs"
            w={170}
            placeholder="All events"
            aria-label="Filter by event"
            data={Object.entries(EVENT_LABELS).map(([value, label]) => ({ value, label }))}
            value={eventType}
            onChange={(v) => {
              setEventType(v);
              pages.reset();
            }}
            clearable
          />
        </Group>
      }
      pagination={{
        pageIndex: pages.pageIndex,
        pageSize: pages.pageSize,
        hasPreviousPage: pages.hasPrevious,
        hasNextPage: Boolean(query.data?.nextCursor),
        onPreviousPage: pages.previous,
        onNextPage: () => pages.next(query.data?.nextCursor),
        onPageSizeChange: pages.setPageSize,
      }}
    />
  );
}

function QueueTable({ queue }: { queue: 'needs-date' | 'evergreen' }) {
  const query = useDateQueue(queue);
  const columns: DataTableColumn<QueueItem>[] = [
    {
      id: 'contract',
      header: 'Contract',
      alwaysVisible: true,
      cell: (i) => (
        <Stack gap={0}>
          <Anchor component={Link} to={`/contracts/${i.contractId}`} size="sm" fw={600}>
            {i.title ?? 'Contract'}
          </Anchor>
          <Text size="xs" c="dimmed">
            {i.vendorName ?? 'Unknown vendor'} · {i.departmentName}
          </Text>
        </Stack>
      ),
    },
    {
      id: 'effective',
      header: 'Effective',
      cell: (i) => <DateText value={i.effectiveDate} size="sm" />,
    },
    queue === 'needs-date'
      ? {
          id: 'suggested',
          header: 'Computed end date',
          cell: (i) =>
            i.suggestedEndDate ? (
              <Stack gap={0}>
                <DateText value={i.suggestedEndDate} size="sm" />
                <Text size="xs" c="dimmed">
                  {i.initialTermMonths} months from the effective date
                </Text>
              </Stack>
            ) : (
              <Text size="sm" c="dimmed">
                No term stated
              </Text>
            ),
        }
      : {
          id: 'term',
          header: 'Rolls over',
          cell: (i) =>
            i.renewalTermMonths ? `Every ${i.renewalTermMonths} months` : 'Until terminated',
        },
    {
      id: 'notice',
      header: 'Notice',
      cell: (i) => (i.noticePeriodDays ? `${i.noticePeriodDays} days` : 'Not stated'),
    },
    {
      id: 'value',
      header: 'Annual value',
      align: 'right',
      cell: (i) => <MoneyText value={i.annualValue} size="sm" fallback="Not stated" />,
    },
  ];
  return (
    <DataTable<QueueItem>
      caption={queue === 'needs-date' ? 'Contracts that need an end date' : 'Evergreen contracts'}
      columns={columns}
      data={query.data?.items}
      loading={query.isPending}
      error={query.error}
      onRetry={() => void query.refetch()}
      getRowId={(i) => i.contractId}
      storageKey={`alert-queue-${queue}`}
      empty={
        queue === 'needs-date'
          ? {
              icon: IconCalendarQuestion,
              title: 'Every contract has an end date',
              description:
                'Contracts whose end date could not be read appear here, with a date computed from a relative term when the contract states one.',
            }
          : {
              icon: IconRepeat,
              title: 'No evergreen contracts',
              description:
                'Contracts that renew automatically with no end date appear here; they need a periodic review.',
            }
      }
    />
  );
}

export function AlertsPage() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const tab = params.get('tab') ?? 'alerts';
  const run = useRunAlerts();
  const needsDate = useDateQueue('needs-date');
  const evergreen = useDateQueue('evergreen');
  const count = (n: number | undefined) =>
    n ? (
      <Badge size="xs" variant="light" color="gray" circle>
        {n}
      </Badge>
    ) : null;
  return (
    <>
      <PageHeader
        title="Alerts"
        description="Renewals and notice deadlines from your notification rules. Deadlines move to the previous business day; a day the check did not run is caught up the next time."
        actions={
          <>
            <Button
              component={Link}
              to="/alerts/rules"
              variant="default"
              leftSection={<IconSettings size={16} aria-hidden />}
            >
              Notification rules
            </Button>
            {can('alerts:manage') ? (
              <Button
                leftSection={<IconPlayerPlay size={16} aria-hidden />}
                loading={run.isPending}
                onClick={() => run.mutate()}
              >
                Run check now
              </Button>
            ) : null}
          </>
        }
      />
      <Tabs
        value={tab}
        onChange={(value) => setParams(value === 'alerts' ? {} : { tab: value ?? '' })}
      >
        <Tabs.List mb="md">
          <Tabs.Tab value="alerts">Alerts</Tabs.Tab>
          <Tabs.Tab value="needs-date" rightSection={count(needsDate.data?.items.length)}>
            Needs an end date
          </Tabs.Tab>
          <Tabs.Tab value="evergreen" rightSection={count(evergreen.data?.items.length)}>
            Evergreen
          </Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="alerts">
          <AlertList />
        </Tabs.Panel>
        <Tabs.Panel value="needs-date">
          <QueueTable queue="needs-date" />
        </Tabs.Panel>
        <Tabs.Panel value="evergreen">
          <QueueTable queue="evergreen" />
        </Tabs.Panel>
      </Tabs>
    </>
  );
}
