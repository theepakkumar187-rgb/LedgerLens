import { Badge, Code, Drawer, SimpleGrid, Stack, Text, TextInput } from '@mantine/core';
import { Select } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { IconEye, IconHistory } from '@tabler/icons-react';
import { useState } from 'react';

import { DataTable, DateText, useCursorPagination, type DataTableColumn } from '../../components';
import {
  useAccessLog,
  useAuditLog,
  useLogFilters,
  useUsers,
  type AccessEntry,
  type AuditEntry,
} from './api';

interface Filters {
  action: string | null;
  type: string | null;
  person: string | null;
  entityId: string;
  dateFrom: string;
  dateTo: string;
}

const EMPTY: Filters = {
  action: null,
  type: null,
  person: null,
  entityId: '',
  dateFrom: '',
  dateTo: '',
};

function json(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function useLogFilterState() {
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const [entityId] = useDebouncedValue(filters.entityId.trim(), 300);
  const paging = useCursorPagination(50);
  const set = (patch: Partial<Filters>) => {
    setFilters((f) => ({ ...f, ...patch }));
    paging.reset();
  };
  return { filters, entityId, paging, set };
}

function FilterBar({
  log,
  filters,
  set,
}: {
  log: 'audit' | 'access';
  filters: Filters;
  set: (patch: Partial<Filters>) => void;
}) {
  const options = useLogFilters(log);
  const users = useUsers({});
  return (
    <>
      <Select
        aria-label="Filter by action"
        placeholder="All actions"
        data={options.data?.actions ?? []}
        value={filters.action}
        onChange={(v) => set({ action: v })}
        searchable
        clearable
        w={240}
      />
      <Select
        aria-label={log === 'audit' ? 'Filter by entity type' : 'Filter by resource type'}
        placeholder={log === 'audit' ? 'All entity types' : 'All resource types'}
        data={options.data?.types ?? []}
        value={filters.type}
        onChange={(v) => set({ type: v })}
        searchable
        clearable
        w={200}
      />
      <Select
        aria-label={log === 'audit' ? 'Filter by person' : 'Filter by user'}
        placeholder="Anyone"
        data={(users.data?.items ?? []).map((u) => ({ value: u.id, label: u.displayName }))}
        value={filters.person}
        onChange={(v) => set({ person: v })}
        searchable
        clearable
        w={200}
      />
      <TextInput
        aria-label={log === 'audit' ? 'Entity id' : 'Resource id'}
        placeholder={log === 'audit' ? 'Entity id' : 'Resource id'}
        value={filters.entityId}
        onChange={(e) => set({ entityId: e.currentTarget.value })}
        w={200}
      />
      <TextInput
        type="date"
        aria-label="From date"
        value={filters.dateFrom}
        onChange={(e) => set({ dateFrom: e.currentTarget.value })}
        w={160}
      />
      <TextInput
        type="date"
        aria-label="To date"
        value={filters.dateTo}
        onChange={(e) => set({ dateTo: e.currentTarget.value })}
        w={160}
      />
    </>
  );
}

/** Every change, with who made it, before and after values; filterable and paged. */
export function AuditLogPanel() {
  const { filters, entityId, paging, set } = useLogFilterState();
  const log = useAuditLog({
    action: filters.action ?? undefined,
    type: filters.type ?? undefined,
    person: filters.person ?? undefined,
    entityId,
    dateFrom: filters.dateFrom,
    dateTo: filters.dateTo,
    cursor: paging.cursor,
    limit: paging.pageSize,
  });
  const [open, setOpen] = useState<AuditEntry | null>(null);
  const columns: DataTableColumn<AuditEntry>[] = [
    {
      id: 'when',
      header: 'When',
      alwaysVisible: true,
      cell: (a) => <DateText value={a.occurredAt} mode="datetime" size="sm" />,
    },
    {
      id: 'who',
      header: 'Who',
      cell: (a) => (
        <Text size="sm">{a.actorName ?? (a.actorUserId ? 'Unknown user' : 'LedgerLens')}</Text>
      ),
    },
    {
      id: 'action',
      header: 'Action',
      cell: (a) => (
        <Badge variant="light" color="gray" radius="sm" tt="none" ff="monospace">
          {a.action}
        </Badge>
      ),
    },
    {
      id: 'entity',
      header: 'Entity',
      cell: (a) => (
        <Stack gap={0}>
          <Text size="sm">{a.entityType}</Text>
          {a.entityId ? (
            <Text size="xs" c="dimmed" ff="monospace">
              {a.entityId}
            </Text>
          ) : null}
        </Stack>
      ),
    },
    { id: 'department', header: 'Department', cell: (a) => a.departmentName ?? '' },
    {
      id: 'request',
      header: 'Request id',
      defaultHidden: true,
      cell: (a) => (
        <Text size="xs" ff="monospace">
          {a.requestId ?? ''}
        </Text>
      ),
    },
  ];
  return (
    <>
      <DataTable
        caption="Audit log"
        storageKey="admin-audit"
        columns={columns}
        data={log.data?.items}
        getRowId={(a) => a.id}
        loading={log.isPending}
        fetching={log.isFetching}
        error={log.error}
        onRetry={() => void log.refetch()}
        onRowClick={setOpen}
        toolbar={<FilterBar log="audit" filters={filters} set={set} />}
        pagination={{
          pageIndex: paging.pageIndex,
          pageSize: paging.pageSize,
          hasPreviousPage: paging.hasPrevious,
          hasNextPage: Boolean(log.data?.nextCursor),
          onPreviousPage: paging.previous,
          onNextPage: () => paging.next(log.data?.nextCursor),
          onPageSizeChange: paging.setPageSize,
        }}
        empty={{
          icon: IconHistory,
          title: 'No audit entries match',
          description: 'Clear a filter or widen the dates.',
        }}
      />
      <Drawer
        opened={open !== null}
        onClose={() => setOpen(null)}
        position="right"
        size="lg"
        title={open?.action ?? 'Audit entry'}
      >
        {open ? (
          <Stack gap="sm">
            <SimpleGrid cols={2} spacing="xs">
              <Text size="sm" c="dimmed">
                When
              </Text>
              <DateText value={open.occurredAt} mode="datetime" size="sm" />
              <Text size="sm" c="dimmed">
                Who
              </Text>
              <Text size="sm">
                {open.actorName ?? 'LedgerLens'}
                {open.actorEmail ? ` (${open.actorEmail})` : ''}
              </Text>
              <Text size="sm" c="dimmed">
                Entity
              </Text>
              <Text size="sm">
                {open.entityType} {open.entityId ?? ''}
              </Text>
              <Text size="sm" c="dimmed">
                Request id
              </Text>
              <Text size="sm" ff="monospace">
                {open.requestId ?? 'None'}
              </Text>
            </SimpleGrid>
            <Text size="sm" fw={600}>
              Before
            </Text>
            <Code block>
              {open.before === null || open.before === undefined ? 'None' : json(open.before)}
            </Code>
            <Text size="sm" fw={600}>
              After
            </Text>
            <Code block>
              {open.after === null || open.after === undefined ? 'None' : json(open.after)}
            </Code>
          </Stack>
        ) : null}
      </Drawer>
    </>
  );
}

/** Who opened which document, ran which search and saw which chat sources. */
export function AccessLogPanel() {
  const { filters, entityId, paging, set } = useLogFilterState();
  const log = useAccessLog({
    action: filters.action ?? undefined,
    type: filters.type ?? undefined,
    person: filters.person ?? undefined,
    entityId,
    dateFrom: filters.dateFrom,
    dateTo: filters.dateTo,
    cursor: paging.cursor,
    limit: paging.pageSize,
  });
  const [open, setOpen] = useState<AccessEntry | null>(null);
  const columns: DataTableColumn<AccessEntry>[] = [
    {
      id: 'when',
      header: 'When',
      alwaysVisible: true,
      cell: (a) => <DateText value={a.occurredAt} mode="datetime" size="sm" />,
    },
    { id: 'who', header: 'User', cell: (a) => a.userName ?? 'LedgerLens' },
    {
      id: 'action',
      header: 'Action',
      cell: (a) => (
        <Badge variant="light" color="gray" radius="sm" tt="none" ff="monospace">
          {a.action}
        </Badge>
      ),
    },
    {
      id: 'resource',
      header: 'Resource',
      cell: (a) => (
        <Stack gap={0}>
          <Text size="sm">{a.resourceType}</Text>
          {a.resourceId ? (
            <Text size="xs" c="dimmed" ff="monospace">
              {a.resourceId}
            </Text>
          ) : null}
        </Stack>
      ),
    },
    { id: 'department', header: 'Department', cell: (a) => a.departmentName ?? '' },
  ];
  return (
    <>
      <DataTable
        caption="Access log"
        storageKey="admin-access"
        columns={columns}
        data={log.data?.items}
        getRowId={(a) => a.id}
        loading={log.isPending}
        fetching={log.isFetching}
        error={log.error}
        onRetry={() => void log.refetch()}
        onRowClick={setOpen}
        toolbar={<FilterBar log="access" filters={filters} set={set} />}
        pagination={{
          pageIndex: paging.pageIndex,
          pageSize: paging.pageSize,
          hasPreviousPage: paging.hasPrevious,
          hasNextPage: Boolean(log.data?.nextCursor),
          onPreviousPage: paging.previous,
          onNextPage: () => paging.next(log.data?.nextCursor),
          onPageSizeChange: paging.setPageSize,
        }}
        empty={{
          icon: IconEye,
          title: 'No access entries match',
          description: 'Clear a filter or widen the dates.',
        }}
      />
      <Drawer
        opened={open !== null}
        onClose={() => setOpen(null)}
        position="right"
        size="lg"
        title={open?.action ?? 'Access entry'}
      >
        {open ? (
          <Stack gap="sm">
            <SimpleGrid cols={2} spacing="xs">
              <Text size="sm" c="dimmed">
                When
              </Text>
              <DateText value={open.occurredAt} mode="datetime" size="sm" />
              <Text size="sm" c="dimmed">
                User
              </Text>
              <Text size="sm">
                {open.userName ?? 'LedgerLens'}
                {open.userEmail ? ` (${open.userEmail})` : ''}
              </Text>
              <Text size="sm" c="dimmed">
                Resource
              </Text>
              <Text size="sm">
                {open.resourceType} {open.resourceId ?? ''}
              </Text>
            </SimpleGrid>
            <Text size="sm" fw={600}>
              Details
            </Text>
            <Code block>{json(open.details)}</Code>
          </Stack>
        ) : null}
      </Drawer>
    </>
  );
}
