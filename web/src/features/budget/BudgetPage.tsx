import {
  Anchor,
  Badge,
  Button,
  Card,
  Drawer,
  Group,
  Progress,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  TextInput,
  Title,
} from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { IconFileImport, IconReportMoney, IconSearch } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';

import { useSession } from '../../app/auth/sessionContext';
import {
  DataTable,
  DateText,
  EmptyState,
  MoneyText,
  PageHeader,
  ProblemAlert,
  StatusBadge,
  TableSkeleton,
  useCursorPagination,
  type DataTableColumn,
} from '../../components';
import {
  useBalances,
  useBudgetBurn,
  useLineLedger,
  type Balance,
  type BalanceParams,
} from '../allocations/api';
import { useBudgetVersions, useVersionDiff, useVersionLines, type BudgetVersion } from './api';
import { ExportBurnButton } from './ExportBurnButton';

function burnColor(percent: number): string {
  if (percent > 100) return 'red';
  if (percent >= 85) return 'yellow';
  return 'brand';
}

function BurnCell({ balance }: { balance: Balance }) {
  return (
    <Group gap="xs" wrap="nowrap" w={150}>
      <Progress
        value={Math.min(100, balance.burnPercent)}
        color={burnColor(balance.burnPercent)}
        style={{ flex: 1 }}
        aria-hidden
      />
      <Text size="xs" w={44} ta="right" style={{ fontVariantNumeric: 'tabular-nums' }}>
        {balance.burnPercent}%
      </Text>
    </Group>
  );
}

function LineLedgerDrawer({ line, onClose }: { line: Balance | null; onClose: () => void }) {
  const query = useLineLedger(line?.lineKey);
  return (
    <Drawer
      opened={Boolean(line)}
      onClose={onClose}
      position="right"
      size="lg"
      title={
        <Title order={2} fz="lg">
          {line ? `${line.costCentre} / ${line.projectCode}` : 'Budget line'}
        </Title>
      }
    >
      {line ? (
        <Stack gap="md">
          <Text size="sm" c="dimmed">
            {line.description} · {line.departmentName} · {line.fiscalYear} · version{' '}
            {line.versionNo}
          </Text>
          <SimpleGrid cols={3}>
            <Stack gap={0}>
              <Text size="xs" c="dimmed">
                Budget
              </Text>
              <MoneyText value={line.budget} fw={600} />
            </Stack>
            <Stack gap={0}>
              <Text size="xs" c="dimmed">
                Spent
              </Text>
              <MoneyText value={line.spent} fw={600} />
            </Stack>
            <Stack gap={0}>
              <Text size="xs" c="dimmed">
                Remaining
              </Text>
              <MoneyText value={line.remaining} fw={600} highlightNegative />
            </Stack>
          </SimpleGrid>
          <Title order={3} fz="md">
            Ledger
          </Title>
          <Text size="xs" c="dimmed">
            Every posting and reversal on this line. Balances are the sum of these rows only.
          </Text>
          {query.error ? <ProblemAlert error={query.error} /> : null}
          {query.isPending ? (
            <TableSkeleton rows={4} columns={4} />
          ) : (query.data?.items ?? []).length === 0 ? (
            <Text size="sm" c="dimmed">
              Nothing posted to this line yet.
            </Text>
          ) : (
            <Table fz="sm" striped verticalSpacing={6}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Posted</Table.Th>
                  <Table.Th>Entry</Table.Th>
                  <Table.Th>By</Table.Th>
                  <Table.Th ta="right">Amount</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {(query.data?.items ?? []).map((e) => (
                  <Table.Tr key={e.id}>
                    <Table.Td>
                      <DateText value={e.postedAt} mode="datetime" size="sm" />
                    </Table.Td>
                    <Table.Td>
                      <StatusBadge
                        status={e.entryType === 'reversal' ? 'cancelled' : 'confirmed'}
                        label={e.entryType === 'reversal' ? 'Reversal' : 'Posting'}
                        size="sm"
                      />
                      {e.reason ? (
                        <Text size="xs" c="dimmed">
                          {e.reason}
                        </Text>
                      ) : null}
                    </Table.Td>
                    <Table.Td>
                      <Anchor component={Link} to={`/invoices/${e.invoiceId}`} size="sm">
                        Invoice
                      </Anchor>
                      <Text size="xs" c="dimmed">
                        {e.postedByName ?? (e.method === 'auto' ? 'Automatic' : 'System')}
                      </Text>
                    </Table.Td>
                    <Table.Td ta="right">
                      <MoneyText value={e.amount} size="sm" highlightNegative />
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
        </Stack>
      ) : null}
    </Drawer>
  );
}

function BalancesPanel() {
  const { me, can } = useSession();
  const [fiscalYear, setFiscalYear] = useState<string | null>(null);
  const burn = useBudgetBurn(fiscalYear ?? undefined);
  const year = fiscalYear ?? burn.data?.fiscalYear ?? undefined;
  const [q, setQ] = useState('');
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [departmentId, setDepartmentId] = useState<string | null>(null);
  const [currency, setCurrency] = useState<string | null>(null);
  const [open, setOpen] = useState<Balance | null>(null);
  const pages = useCursorPagination(50);
  const params: BalanceParams = {
    fiscalYear: year,
    departmentId: departmentId ?? undefined,
    currency: currency ?? undefined,
    q: debouncedQ.trim() || undefined,
    limit: pages.pageSize,
    cursor: pages.cursor ?? undefined,
  };
  const query = useBalances(params);
  const years = burn.data?.fiscalYears ?? [];

  const columns: DataTableColumn<Balance>[] = [
    {
      id: 'line',
      header: 'Budget line',
      alwaysVisible: true,
      cell: (b) => (
        <Stack gap={0}>
          <Text size="sm" fw={600}>
            {b.costCentre} / {b.projectCode}
          </Text>
          <Text size="xs" c="dimmed">
            {b.description}
            {b.vendorName ? ` · ${b.vendorName}` : ''}
          </Text>
        </Stack>
      ),
    },
    { id: 'department', header: 'Department', cell: (b) => b.departmentName },
    {
      id: 'budget',
      header: 'Budget',
      align: 'right',
      cell: (b) => <MoneyText value={b.budget} size="sm" />,
    },
    {
      id: 'spent',
      header: 'Spent',
      align: 'right',
      cell: (b) => <MoneyText value={b.spent} size="sm" />,
    },
    {
      id: 'remaining',
      header: 'Remaining',
      align: 'right',
      cell: (b) => <MoneyText value={b.remaining} size="sm" fw={600} highlightNegative />,
    },
    { id: 'burn', header: 'Used', cell: (b) => <BurnCell balance={b} /> },
    {
      id: 'postings',
      header: 'Postings',
      align: 'right',
      defaultHidden: true,
      cell: (b) => b.postings,
    },
    { id: 'version', header: 'Version', defaultHidden: true, cell: (b) => `v${b.versionNo}` },
  ];

  return (
    <Stack gap="md">
      {burn.error ? <ProblemAlert error={burn.error} /> : null}
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }} spacing="md">
        {(burn.data?.items ?? []).map((d) => (
          <Card key={`${d.departmentId}-${d.budget.currency}`} padding="md">
            <Group justify="space-between" mb={4}>
              <Text size="sm" fw={600}>
                {d.departmentName}
              </Text>
              <Badge variant="light" color="gray" radius="sm">
                {d.budget.currency}
              </Badge>
            </Group>
            <MoneyText value={d.remaining} fz={20} fw={650} highlightNegative />
            <Text size="xs" c="dimmed">
              remaining of <MoneyText value={d.budget} size="xs" span />
            </Text>
            <Progress
              mt="xs"
              value={Math.min(100, d.burnPercent)}
              color={burnColor(d.burnPercent)}
              aria-label={`${d.departmentName} ${d.budget.currency}: ${d.burnPercent}% used`}
            />
            <Text size="xs" c="dimmed" mt={4}>
              {d.burnPercent}% used across {d.lines} lines
            </Text>
          </Card>
        ))}
      </SimpleGrid>
      <DataTable<Balance>
        caption="Budget, spent and remaining per line"
        columns={columns}
        data={query.data?.items}
        loading={query.isPending}
        fetching={query.isFetching}
        error={query.error}
        onRetry={() => void query.refetch()}
        getRowId={(b) => b.budgetLineId}
        storageKey="budget-balances"
        onRowClick={setOpen}
        empty={{
          icon: IconReportMoney,
          title: 'No budget lines',
          description: 'Import a budget workbook to see budget, spent and remaining per line.',
        }}
        toolbar={
          <Group gap="xs" wrap="wrap">
            <Select
              size="xs"
              w={130}
              aria-label="Fiscal year"
              placeholder="Fiscal year"
              data={years}
              value={year ?? null}
              onChange={(v) => {
                setFiscalYear(v);
                pages.reset();
              }}
              allowDeselect={false}
            />
            {can('budget:export') ? (
              <ExportBurnButton fiscalYear={year} departmentId={departmentId} />
            ) : null}
            <TextInput
              size="xs"
              w={240}
              placeholder="Search cost centre, project or vendor"
              aria-label="Search budget lines"
              leftSection={<IconSearch size={14} aria-hidden />}
              value={q}
              onChange={(e) => {
                setQ(e.currentTarget.value);
                pages.reset();
              }}
            />
            {me.departments.length > 1 ? (
              <Select
                size="xs"
                w={170}
                placeholder="All departments"
                aria-label="Filter by department"
                data={me.departments.map((d) => ({ value: d.id, label: d.name }))}
                value={departmentId}
                onChange={(v) => {
                  setDepartmentId(v);
                  pages.reset();
                }}
                clearable
              />
            ) : null}
            <Select
              size="xs"
              w={130}
              placeholder="All currencies"
              aria-label="Filter by currency"
              data={['EUR', 'GBP', 'USD']}
              value={currency}
              onChange={(v) => {
                setCurrency(v);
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
      <LineLedgerDrawer line={open} onClose={() => setOpen(null)} />
    </Stack>
  );
}

function VersionDetail({
  version,
  versions,
}: {
  version: BudgetVersion;
  versions: BudgetVersion[];
}) {
  const sameYear = versions.filter(
    (v) => v.fiscalYear === version.fiscalYear && v.versionNo < version.versionNo,
  );
  const [against, setAgainst] = useState<string | null>(null);
  useEffect(() => setAgainst(null), [version.id]);
  const diff = useVersionDiff(version.id, against);
  const [q, setQ] = useState('');
  const [debouncedQ] = useDebouncedValue(q, 300);
  const lines = useVersionLines(version.id, debouncedQ);
  return (
    <Stack gap="md">
      <Card component="section" aria-labelledby="diff-title">
        <Group justify="space-between" mb="sm">
          <Stack gap={0}>
            <Title order={3} fz="md" id="diff-title">
              Changes in {version.name}
            </Title>
            <Text size="xs" c="dimmed">
              {diff.data?.base
                ? `Compared with ${diff.data.base.name}`
                : 'First version of the year'}
            </Text>
          </Stack>
          {sameYear.length > 1 ? (
            <Select
              size="xs"
              w={160}
              aria-label="Compare with version"
              placeholder="Previous version"
              data={sameYear.map((v) => ({ value: v.id, label: v.name }))}
              value={against}
              onChange={setAgainst}
              clearable
            />
          ) : null}
        </Group>
        {diff.error ? <ProblemAlert error={diff.error} /> : null}
        {diff.data ? (
          <>
            <Group gap="xs" mb="sm">
              <Badge color="teal" variant="light" radius="sm">
                {diff.data.added} added
              </Badge>
              <Badge color="red" variant="light" radius="sm">
                {diff.data.removed} removed
              </Badge>
              <Badge color="yellow" variant="light" radius="sm">
                {diff.data.changed} changed
              </Badge>
              <Badge color="gray" variant="light" radius="sm">
                {diff.data.unchanged} unchanged
              </Badge>
            </Group>
            {diff.data.entries.length ? (
              <Table fz="sm" striped verticalSpacing={6}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Line</Table.Th>
                    <Table.Th>Change</Table.Th>
                    <Table.Th ta="right">Before</Table.Th>
                    <Table.Th ta="right">After</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {diff.data.entries.map((e) => (
                    <Table.Tr key={e.lineKey}>
                      <Table.Td>
                        <Text size="sm" fw={600}>
                          {e.departmentCode} · {e.costCentre} / {e.projectCode}
                        </Text>
                        <Text size="xs" c="dimmed">
                          {e.description}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <StatusBadge
                          status={
                            e.change === 'removed'
                              ? 'rejected'
                              : e.change === 'added'
                                ? 'approved'
                                : 'on_hold'
                          }
                          label={e.change.charAt(0).toUpperCase() + e.change.slice(1)}
                          size="sm"
                        />
                      </Table.Td>
                      <Table.Td ta="right">
                        <MoneyText value={e.before} size="sm" fallback="" />
                      </Table.Td>
                      <Table.Td ta="right">
                        <MoneyText value={e.after} size="sm" fallback="" />
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            ) : (
              <Text size="sm" c="dimmed">
                No line changed.
              </Text>
            )}
          </>
        ) : null}
      </Card>
      <Card component="section" aria-labelledby="lines-title">
        <Group justify="space-between" mb="sm">
          <Title order={3} fz="md" id="lines-title">
            Lines ({version.lineCount})
          </Title>
          <TextInput
            size="xs"
            w={220}
            placeholder="Search lines"
            aria-label="Search version lines"
            leftSection={<IconSearch size={14} aria-hidden />}
            value={q}
            onChange={(e) => setQ(e.currentTarget.value)}
          />
        </Group>
        {lines.isPending ? (
          <TableSkeleton rows={6} columns={4} />
        ) : (
          <Table fz="sm" striped verticalSpacing={6}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Department</Table.Th>
                <Table.Th>Cost centre / project</Table.Th>
                <Table.Th>Description</Table.Th>
                <Table.Th ta="right">Budget</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {(lines.data?.items ?? []).map((l) => (
                <Table.Tr key={l.id}>
                  <Table.Td>{l.departmentCode}</Table.Td>
                  <Table.Td>
                    {l.costCentre} / {l.projectCode}
                  </Table.Td>
                  <Table.Td>
                    {l.description}
                    {l.vendorName ? (
                      <Text size="xs" c="dimmed">
                        {l.vendorName}
                      </Text>
                    ) : null}
                  </Table.Td>
                  <Table.Td ta="right">
                    <MoneyText value={l.budget} size="sm" />
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
      </Card>
    </Stack>
  );
}

function VersionsPanel() {
  const query = useBudgetVersions();
  const versions = query.data?.items ?? [];
  const [selected, setSelected] = useState<string | null>(null);
  const current = versions.find((v) => v.id === selected) ?? versions[0];
  if (query.error) return <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />;
  if (query.isPending) return <TableSkeleton rows={5} columns={4} />;
  if (!current) {
    return (
      <EmptyState
        icon={IconReportMoney}
        title="No budget versions"
        description="Each budget import creates a new version per fiscal year, so you can compare them."
      />
    );
  }
  return (
    <SimpleGrid cols={{ base: 1, lg: 3 }} spacing="md">
      <Card component="section" aria-labelledby="versions-title" style={{ alignSelf: 'start' }}>
        <Title order={3} fz="md" id="versions-title" mb="sm">
          Versions
        </Title>
        <Stack gap={4} role="list">
          {versions.map((v) => (
            <Button
              key={v.id}
              role="listitem"
              variant={v.id === current.id ? 'light' : 'subtle'}
              color={v.id === current.id ? undefined : 'gray'}
              justify="space-between"
              fullWidth
              onClick={() => setSelected(v.id)}
              aria-current={v.id === current.id ? 'true' : undefined}
              rightSection={
                <StatusBadge
                  status={v.status === 'active' ? 'active' : 'archived'}
                  label={v.status === 'active' ? 'Active' : 'Superseded'}
                  size="xs"
                />
              }
            >
              <Stack gap={0} align="flex-start">
                <Text size="sm" fw={600}>
                  {v.name}
                </Text>
                <Text size="xs" c="dimmed">
                  <DateText value={v.committedAt} mode="datetime" size="xs" /> · {v.lineCount} lines
                </Text>
              </Stack>
            </Button>
          ))}
        </Stack>
      </Card>
      <div style={{ gridColumn: 'span 2' }}>
        <VersionDetail version={current} versions={versions} />
      </div>
    </SimpleGrid>
  );
}

export function BudgetPage() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const tab = params.get('tab') === 'versions' ? 'versions' : 'balances';
  return (
    <>
      <PageHeader
        title="Budget"
        description="Budget lines by department, cost centre and project, with spend taken only from the allocation ledger. Each import is a new version you can compare."
        actions={
          can('budget:import') ? (
            <Button
              component={Link}
              to="/budget/import"
              leftSection={<IconFileImport size={16} aria-hidden />}
            >
              Import budget
            </Button>
          ) : null
        }
      />
      <Tabs
        value={tab}
        onChange={(value) => setParams(value === 'versions' ? { tab: 'versions' } : {})}
        keepMounted={false}
      >
        <Tabs.List mb="md">
          <Tabs.Tab value="balances">Budget and spend</Tabs.Tab>
          <Tabs.Tab value="versions">Versions</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="balances">
          <BalancesPanel />
        </Tabs.Panel>
        <Tabs.Panel value="versions">
          <VersionsPanel />
        </Tabs.Panel>
      </Tabs>
    </>
  );
}
