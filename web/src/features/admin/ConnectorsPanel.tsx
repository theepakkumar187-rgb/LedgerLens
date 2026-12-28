import {
  Badge,
  Button,
  Card,
  Drawer,
  Group,
  NumberInput,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Switch,
  Table,
  Tabs,
  Text,
  ThemeIcon,
  Title,
  Tooltip,
} from '@mantine/core';
import {
  IconBriefcase,
  IconBrandOnedrive,
  IconFolderDown,
  IconListDetails,
  IconMail,
  IconPlugConnected,
  IconRefresh,
  IconTicket,
  type Icon,
} from '@tabler/icons-react';
import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import {
  DataTable,
  DateText,
  EmptyState,
  ProblemAlert,
  StatusBadge,
  TableSkeleton,
  useCursorPagination,
  type DataTableColumn,
} from '../../components';
import {
  connectorKeys,
  useConnectorItems,
  useConnectorRuns,
  useConnectors,
  useExternalProjects,
  useStartSync,
  useUpdateConnector,
  type Connector,
  type ConnectorItem,
  type ExternalProject,
} from './api';

const KIND: Record<Connector['kind'], { label: string; icon: Icon }> = {
  drop_folder: { label: 'Drop folder', icon: IconFolderDown },
  sharepoint: { label: 'SharePoint / OneDrive', icon: IconBrandOnedrive },
  mailbox: { label: 'Mailbox', icon: IconMail },
  manageengine: { label: 'ManageEngine', icon: IconTicket },
  ppm: { label: 'PPM', icon: IconBriefcase },
};

const STATUS_LABEL: Record<Connector['status'], string> = {
  idle: 'Not synced yet',
  syncing: 'Syncing',
  ok: 'Healthy',
  throttled: 'Throttled',
  degraded: 'Degraded',
  error: 'Error',
};

function ConnectorStatus({ connector }: { connector: Connector }) {
  const tone =
    connector.status === 'ok'
      ? 'success'
      : connector.status === 'syncing'
        ? 'progress'
        : connector.status === 'error'
          ? 'danger'
          : connector.status === 'idle'
            ? 'neutral'
            : 'warning';
  return (
    <StatusBadge
      status={connector.status}
      label={connector.enabled ? STATUS_LABEL[connector.status] : 'Disabled'}
      tone={connector.enabled ? tone : 'neutral'}
    />
  );
}

/** Configured sources with their health, manual sync and the items each one brought in. */
export function ConnectorsPanel() {
  const query = useConnectors();
  const sync = useStartSync();
  const update = useUpdateConnector();
  const [openId, setOpenId] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const lastSuccess = (query.data?.items ?? [])
    .map((c) => c.lastSuccessAt ?? '')
    .sort()
    .at(-1);
  useEffect(() => {
    // A finished sync may have brought new PPM projects.
    if (lastSuccess) void queryClient.invalidateQueries({ queryKey: connectorKeys.all });
  }, [lastSuccess, queryClient]);
  if (query.isPending) return <TableSkeleton rows={4} />;
  if (query.error) return <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />;
  const connectors = query.data.items;
  const open = connectors.find((c) => c.id === openId) ?? null;
  if (connectors.length === 0) {
    return (
      <EmptyState
        icon={IconPlugConnected}
        title="No connectors configured"
        description="Run make seed to create the drop folder and the mock SharePoint, mailbox, ManageEngine and PPM connectors."
      />
    );
  }
  return (
    <Stack gap="lg">
      <Text size="sm" c="dimmed">
        Sources are read only. Files go through the same checks as uploads; an item is never
        imported twice. SharePoint, mailbox, ManageEngine and PPM replay fixture data until real
        credentials are configured.
      </Text>
      <SimpleGrid cols={{ base: 1, md: 2, xl: 3 }} spacing="md">
        {connectors.map((c) => {
          const kind = KIND[c.kind];
          return (
            <Card key={c.id} withBorder padding="md" radius="md" data-testid="connector-card">
              <Stack gap="sm" h="100%">
                <Group justify="space-between" align="flex-start" wrap="nowrap">
                  <Group gap="sm" wrap="nowrap" align="flex-start">
                    <ThemeIcon variant="light" size={36} radius="md" aria-hidden>
                      <kind.icon size={20} stroke={1.7} />
                    </ThemeIcon>
                    <Stack gap={0}>
                      <Title order={3} size="h5">
                        {c.name}
                      </Title>
                      <Text size="xs" c="dimmed">
                        {kind.label}
                        {c.departmentName ? ` · into ${c.departmentName}` : ''}
                      </Text>
                    </Stack>
                  </Group>
                  <ConnectorStatus connector={c} />
                </Group>
                <Text size="sm">{c.description}</Text>
                {c.lastError && c.status !== 'ok' ? (
                  <Text size="xs" c="var(--mantine-color-red-light-color)" role="note">
                    {c.lastError}
                  </Text>
                ) : null}
                <SimpleGrid cols={2} spacing={4} verticalSpacing={4}>
                  <Text size="xs" c="dimmed">
                    Last success
                  </Text>
                  <DateText value={c.lastSuccessAt} mode="relative" size="xs" fallback="Never" />
                  <Text size="xs" c="dimmed">
                    Next sync
                  </Text>
                  <DateText
                    value={c.enabled ? c.nextSyncAt : null}
                    mode="relative"
                    size="xs"
                    fallback={c.enabled ? 'On the next scheduler tick' : 'Disabled'}
                  />
                  <Text size="xs" c="dimmed">
                    Imported / seen
                  </Text>
                  <Text size="xs">
                    {c.importedItems} / {c.seenItems}
                  </Text>
                  <Text size="xs" c="dimmed">
                    Token refreshes, full resyncs
                  </Text>
                  <Text size="xs">
                    {c.tokenRefreshes}, {c.fullResyncs}
                  </Text>
                </SimpleGrid>
                <Group justify="space-between" mt="auto">
                  <Switch
                    label="Enabled"
                    checked={c.enabled}
                    disabled={update.isPending}
                    onChange={(e) =>
                      update.mutate({ connector: c, enabled: e.currentTarget.checked })
                    }
                  />
                  <Group gap="xs">
                    <Button
                      variant="default"
                      size="xs"
                      leftSection={<IconListDetails size={14} aria-hidden />}
                      onClick={() => setOpenId(c.id)}
                      aria-label={`Details: ${c.name}`}
                    >
                      Details
                    </Button>
                    <Tooltip label="Enable the connector first" disabled={c.enabled}>
                      <Button
                        size="xs"
                        leftSection={<IconRefresh size={14} aria-hidden />}
                        disabled={!c.enabled}
                        loading={
                          c.status === 'syncing' || (sync.isPending && sync.variables === c.id)
                        }
                        onClick={() => sync.mutate(c.id)}
                        aria-label={`Sync now: ${c.name}`}
                      >
                        Sync now
                      </Button>
                    </Tooltip>
                  </Group>
                </Group>
              </Stack>
            </Card>
          );
        })}
      </SimpleGrid>
      <ExternalProjects />
      <ConnectorDrawer connector={open} onClose={() => setOpenId(null)} />
    </Stack>
  );
}

function ExternalProjects() {
  const projects = useExternalProjects();
  const columns: DataTableColumn<ExternalProject>[] = [
    {
      id: 'code',
      header: 'Code',
      alwaysVisible: true,
      cell: (p) => (
        <Text size="sm" ff="monospace">
          {p.code}
        </Text>
      ),
    },
    { id: 'name', header: 'Project', cell: (p) => p.name },
    { id: 'department', header: 'Department', cell: (p) => p.departmentCode ?? 'None' },
    { id: 'status', header: 'Status', cell: (p) => <StatusBadge status={p.status} size="sm" /> },
    { id: 'manager', header: 'Manager', cell: (p) => p.manager ?? 'None' },
    {
      id: 'synced',
      header: 'Synced',
      cell: (p) => <DateText value={p.lastSyncedAt} mode="relative" size="sm" />,
    },
  ];
  return (
    <Stack gap="xs">
      <Title order={3} size="h5">
        Projects from PPM
      </Title>
      <DataTable
        caption="Projects synced from the PPM system"
        storageKey="admin-ppm-projects"
        columns={columns}
        data={projects.data?.items}
        getRowId={(p) => p.id}
        loading={projects.isPending}
        error={projects.error}
        onRetry={() => void projects.refetch()}
        maxHeight={360}
        empty={{
          icon: IconBriefcase,
          title: 'No projects yet',
          description: 'Sync the PPM connector to bring in project codes and names.',
        }}
      />
    </Stack>
  );
}

function ConnectorDrawer({
  connector,
  onClose,
}: {
  connector: Connector | null;
  onClose: () => void;
}) {
  const runs = useConnectorRuns(connector?.id ?? null);
  const update = useUpdateConnector();
  const [status, setStatus] = useState<ConnectorItem['status'] | 'all'>('all');
  const paging = useCursorPagination(25);
  const items = useConnectorItems(connector?.id ?? null, {
    cursor: paging.cursor,
    limit: paging.pageSize,
    status: status === 'all' ? undefined : status,
  });
  const [intervalMinutes, setIntervalMinutes] = useState<number | string>('');

  const itemColumns: DataTableColumn<ConnectorItem>[] = [
    {
      id: 'name',
      header: 'Item',
      alwaysVisible: true,
      cell: (i) => (
        <Stack gap={0}>
          <Text size="sm" fw={500}>
            {i.name}
          </Text>
          <Text size="xs" c="dimmed" ff="monospace">
            {i.externalId} · {i.version}
          </Text>
        </Stack>
      ),
    },
    {
      id: 'status',
      header: 'Result',
      cell: (i) => (
        <StatusBadge
          status={i.status}
          size="sm"
          label={
            {
              imported: 'Imported',
              duplicate: 'Already in library',
              skipped: 'Skipped',
              failed: 'Failed',
              deleted: 'Deleted at source',
              synced: 'Synced',
            }[i.status]
          }
          tone={
            i.status === 'imported' || i.status === 'synced'
              ? 'success'
              : i.status === 'failed'
                ? 'danger'
                : i.status === 'duplicate'
                  ? 'info'
                  : 'neutral'
          }
        />
      ),
    },
    {
      id: 'detail',
      header: 'Detail',
      cell: (i) =>
        i.documentId ? (
          <Button
            component={Link}
            to={`/search/documents/${i.documentId}`}
            variant="subtle"
            size="compact-xs"
          >
            Open document
          </Button>
        ) : (
          <Text size="xs" c="dimmed">
            {i.detail ?? ''}
          </Text>
        ),
    },
    {
      id: 'seen',
      header: 'Seen',
      cell: (i) => <DateText value={i.lastSeenAt} mode="relative" size="sm" />,
    },
  ];

  return (
    <Drawer
      opened={connector !== null}
      onClose={onClose}
      position="right"
      size="xl"
      title={connector?.name ?? 'Connector'}
    >
      {connector ? (
        <Tabs defaultValue="runs" keepMounted={false}>
          <Tabs.List mb="md">
            <Tabs.Tab value="runs">Sync runs</Tabs.Tab>
            <Tabs.Tab value="items">Items</Tabs.Tab>
            <Tabs.Tab value="settings">Settings</Tabs.Tab>
          </Tabs.List>
          <Tabs.Panel value="runs">
            {runs.isPending ? <TableSkeleton rows={3} /> : null}
            {runs.error ? <ProblemAlert error={runs.error} /> : null}
            {runs.data && runs.data.items.length === 0 ? (
              <EmptyState
                icon={IconRefresh}
                title="No syncs yet"
                description="Press Sync now, or wait for the scheduler."
              />
            ) : null}
            {runs.data && runs.data.items.length > 0 ? (
              <Table.ScrollContainer minWidth={640}>
                <Table verticalSpacing={6} fz="sm" aria-label="Sync runs">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th scope="col">Started</Table.Th>
                      <Table.Th scope="col">Trigger</Table.Th>
                      <Table.Th scope="col">Mode</Table.Th>
                      <Table.Th scope="col">Result</Table.Th>
                      <Table.Th scope="col">Counts</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {runs.data.items.map((r) => (
                      <Table.Tr key={r.id}>
                        <Table.Td>
                          <DateText value={r.startedAt} mode="datetime" size="sm" />
                        </Table.Td>
                        <Table.Td>{r.trigger === 'manual' ? 'Manual' : 'Schedule'}</Table.Td>
                        <Table.Td>
                          <Badge variant="light" color="gray" radius="sm" tt="none">
                            {r.mode === 'full' ? 'Full' : 'Delta'}
                          </Badge>
                        </Table.Td>
                        <Table.Td>
                          <Stack gap={2}>
                            <StatusBadge status={r.status} size="sm" />
                            {r.error ? (
                              <Text size="xs" c="dimmed">
                                {r.error}
                              </Text>
                            ) : null}
                          </Stack>
                        </Table.Td>
                        <Table.Td>
                          <Text size="xs">
                            {r.stats.imported ?? 0} imported, {r.stats.duplicates ?? 0} already
                            present, {r.stats.unchanged ?? 0} unchanged, {r.stats.skipped ?? 0}{' '}
                            skipped
                            {r.stats.records ? `, ${r.stats.records} records` : ''}
                            {r.stats.tokenRefreshes
                              ? `, ${r.stats.tokenRefreshes} token refreshes`
                              : ''}
                            {r.stats.fullResyncs ? ', full resync' : ''}
                          </Text>
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            ) : null}
          </Tabs.Panel>
          <Tabs.Panel value="items">
            <DataTable
              caption={`Items seen by ${connector.name}`}
              storageKey="admin-connector-items"
              columns={itemColumns}
              data={items.data?.items}
              getRowId={(i) => i.id}
              loading={items.isPending}
              fetching={items.isFetching}
              error={items.error}
              onRetry={() => void items.refetch()}
              toolbar={
                <SegmentedControl
                  size="xs"
                  aria-label="Filter items by result"
                  value={status}
                  onChange={(v) => {
                    setStatus(v as typeof status);
                    paging.reset();
                  }}
                  data={[
                    { value: 'all', label: 'All' },
                    { value: 'imported', label: 'Imported' },
                    { value: 'duplicate', label: 'Already present' },
                    { value: 'skipped', label: 'Skipped' },
                    { value: 'failed', label: 'Failed' },
                  ]}
                />
              }
              pagination={{
                pageIndex: paging.pageIndex,
                pageSize: paging.pageSize,
                hasPreviousPage: paging.hasPrevious,
                hasNextPage: Boolean(items.data?.nextCursor),
                onPreviousPage: paging.previous,
                onNextPage: () => paging.next(items.data?.nextCursor),
                onPageSizeChange: paging.setPageSize,
              }}
              empty={{
                icon: IconListDetails,
                title: 'No items',
                description: 'Items appear after a sync.',
              }}
            />
          </Tabs.Panel>
          <Tabs.Panel value="settings">
            <Stack gap="sm" maw={420}>
              <NumberInput
                label="Sync every (minutes)"
                description="Between 5 minutes and 7 days."
                min={5}
                max={10080}
                value={intervalMinutes === '' ? connector.syncIntervalMinutes : intervalMinutes}
                onChange={setIntervalMinutes}
              />
              <Group>
                <Button
                  loading={update.isPending}
                  disabled={
                    intervalMinutes === '' ||
                    Number(intervalMinutes) === connector.syncIntervalMinutes
                  }
                  onClick={() =>
                    update.mutate(
                      { connector, syncIntervalMinutes: Number(intervalMinutes) },
                      { onSuccess: () => setIntervalMinutes('') },
                    )
                  }
                >
                  Save interval
                </Button>
              </Group>
              <Text size="xs" c="dimmed">
                Cursor stored: {connector.hasCursor ? 'yes (delta sync)' : 'no (next sync is full)'}
                {connector.lastFullResyncAt ? '. Last full resync ' : ''}
                {connector.lastFullResyncAt ? (
                  <DateText value={connector.lastFullResyncAt} mode="relative" size="xs" />
                ) : null}
              </Text>
            </Stack>
          </Tabs.Panel>
        </Tabs>
      ) : null}
    </Drawer>
  );
}
