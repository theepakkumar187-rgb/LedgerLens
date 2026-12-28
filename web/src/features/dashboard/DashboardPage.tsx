import { BarChart } from '@mantine/charts';
import {
  Anchor,
  Badge,
  Card,
  Group,
  Progress,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Title,
} from '@mantine/core';
import {
  IconAlertTriangle,
  IconBell,
  IconCalendarDue,
  IconChecklist,
  IconFileText,
  IconReportMoney,
  IconShieldExclamation,
} from '@tabler/icons-react';
import { Link } from 'react-router-dom';

import { useSession } from '../../app/auth/sessionContext';
import { departmentSummary } from '../../app/layout/userFormat';
import {
  ChartCard,
  DateText,
  EmptyState,
  KpiCard,
  MoneyText,
  PageHeader,
  ProblemAlert,
  StatusBadge,
  type Money,
} from '../../components';
import { formatMoney } from '../../components/format';
import { useDashboard, type Dashboard } from './api';

function greeting(now = new Date()): string {
  const hour = now.getHours();
  if (hour < 12) return 'Good morning';
  if (hour < 18) return 'Good afternoon';
  return 'Good evening';
}

function MoneyList({ values, fallback = 'None' }: { values: Money[]; fallback?: string }) {
  if (values.length === 0) return <>{fallback}</>;
  return (
    <>
      {values.map((v, i) => (
        <span key={v.currency}>
          {i > 0 ? ' · ' : ''}
          {formatMoney(v.amount, v.currency, { compact: true })}
        </span>
      ))}
    </>
  );
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

function RenewalsChart({ data, loading }: { data?: Dashboard; loading: boolean }) {
  const rows = (data?.renewals ?? []).map((r) => ({
    window: `Within ${r.withinDays} days`,
    Contracts: r.count,
    value: r.annualValue,
  }));
  return (
    <ChartCard
      title="Renewals due"
      description="Contracts whose current term ends soon (auto-renewing terms rolled forward)."
      loading={loading}
      summary={rows.map((r) => `${r.window}: ${plural(r.Contracts, 'contract')}`).join('. ')}
      table={{
        columns: ['Window', 'Contracts', 'Annual value'],
        rows: rows.map((r) => ({
          key: r.window,
          cells: [r.window, r.Contracts, <MoneyList key="v" values={r.value} />],
        })),
      }}
    >
      <BarChart
        h={220}
        data={rows}
        dataKey="window"
        series={[{ name: 'Contracts', color: 'brand.6' }]}
        tickLine="y"
        gridAxis="y"
        withTooltip
        valueFormatter={(v) => plural(v, 'contract')}
        yAxisProps={{ allowDecimals: false }}
      />
    </ChartCard>
  );
}

function VendorChart({ data, loading }: { data?: Dashboard; loading: boolean }) {
  const rows = (data?.contractsByVendor ?? []).map((v) => ({
    vendor: v.vendorName,
    Contracts: v.count,
    value: v.annualValue,
  }));
  return (
    <ChartCard
      title="Contracts by vendor"
      description="Latest version of each contract family, top vendors."
      loading={loading}
      summary={rows.map((r) => `${r.vendor}: ${plural(r.Contracts, 'contract')}`).join('. ')}
      empty={
        <EmptyState
          icon={IconFileText}
          title="No contracts yet"
          description="Upload contracts to see the vendor mix."
          order={3}
        />
      }
      table={{
        columns: ['Vendor', 'Contracts', 'Annual value'],
        rows: rows.map((r) => ({
          key: r.vendor,
          cells: [r.vendor, r.Contracts, <MoneyList key="v" values={r.value} />],
        })),
      }}
    >
      <BarChart
        h={Math.max(160, rows.length * 34)}
        data={rows}
        dataKey="vendor"
        orientation="vertical"
        series={[{ name: 'Contracts', color: 'teal.7' }]}
        gridAxis="x"
        yAxisProps={{ width: 170 }}
        xAxisProps={{ allowDecimals: false }}
        valueFormatter={(v) => plural(v, 'contract')}
      />
    </ChartCard>
  );
}

function BudgetBurn({ data, loading }: { data?: Dashboard; loading: boolean }) {
  const burn = data?.budgetBurn ?? [];
  const rows = burn.map((b) => ({
    label: `${b.departmentCode} ${b.budget.currency}`,
    Spent: Number(b.spent.amount),
    Remaining: Math.max(0, Number(b.remaining.amount)),
    item: b,
  }));
  return (
    <ChartCard
      title="Budget burn by department"
      description={
        data?.fiscalYear
          ? `${data.fiscalYear}, spent from the allocation ledger against the active budget.`
          : 'Spent from the allocation ledger against the active budget.'
      }
      loading={loading}
      height={220}
      summary={burn
        .map(
          (b) =>
            `${b.departmentName} ${b.budget.currency}: ${b.burnPercent}% spent, ${formatMoney(
              b.remaining.amount,
              b.remaining.currency,
            )} remaining`,
        )
        .join('. ')}
      empty={
        <EmptyState
          icon={IconReportMoney}
          title="No budget imported"
          description="Import a budget workbook to track spend by department."
          order={3}
          action={
            <Anchor component={Link} to="/budget/import" size="sm">
              Import a budget
            </Anchor>
          }
        />
      }
      table={{
        columns: ['Department', 'Budget', 'Spent', 'Remaining', 'Used'],
        rows: burn.map((b) => ({
          key: `${b.departmentId}-${b.budget.currency}`,
          cells: [
            b.departmentName,
            <MoneyText key="b" value={b.budget} size="sm" />,
            <MoneyText key="s" value={b.spent} size="sm" />,
            <MoneyText key="r" value={b.remaining} size="sm" highlightNegative />,
            `${b.burnPercent}%`,
          ],
        })),
      }}
    >
      <BarChart
        h={220}
        data={rows}
        dataKey="label"
        type="stacked"
        series={[
          { name: 'Spent', color: 'brand.7' },
          { name: 'Remaining', color: 'gray.4' },
        ]}
        withLegend
        legendProps={{ verticalAlign: 'bottom' }}
        gridAxis="y"
        valueFormatter={(v) => new Intl.NumberFormat(undefined, { notation: 'compact' }).format(v)}
      />
      <Stack gap={6} mt="sm">
        {burn.map((b) => (
          <Group key={`${b.departmentId}-${b.budget.currency}`} gap="sm" wrap="nowrap">
            <Text size="xs" w={120} truncate>
              {b.departmentName} ({b.budget.currency})
            </Text>
            <Progress
              value={Math.min(100, b.burnPercent)}
              color={b.burnPercent > 100 ? 'red' : b.burnPercent > 85 ? 'yellow' : 'brand'}
              style={{ flex: 1 }}
              aria-hidden
            />
            <Text size="xs" w={48} ta="right" style={{ fontVariantNumeric: 'tabular-nums' }}>
              {b.burnPercent}%
            </Text>
          </Group>
        ))}
      </Stack>
    </ChartCard>
  );
}

function Upcoming({ data }: { data: Dashboard }) {
  return (
    <Card component="section" aria-labelledby="upcoming-title" h="100%">
      <Title order={2} fz="md" id="upcoming-title" mb={4}>
        Upcoming dates
      </Title>
      <Text size="xs" c="dimmed" mb="sm">
        Renewals and the last day to give notice, business-day adjusted.
      </Text>
      {data.upcoming.length === 0 ? (
        <Text size="sm" c="dimmed">
          No renewal or notice dates ahead.
        </Text>
      ) : (
        <Table verticalSpacing={6} fz="sm">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Date</Table.Th>
              <Table.Th>Contract</Table.Th>
              <Table.Th>Event</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {data.upcoming.map((e) => (
              <Table.Tr key={`${e.contractId}-${e.eventType}`}>
                <Table.Td>
                  <Stack gap={0}>
                    <DateText value={e.eventDate} size="sm" />
                    <Text size="xs" c="dimmed">
                      in {plural(e.daysLeft, 'day')}
                    </Text>
                  </Stack>
                </Table.Td>
                <Table.Td>
                  <Anchor component={Link} to={`/contracts/${e.contractId}`} size="sm">
                    {e.title ?? 'Contract'}
                  </Anchor>
                  <Text size="xs" c="dimmed">
                    {e.vendorName ?? 'Unknown vendor'}
                  </Text>
                </Table.Td>
                <Table.Td>
                  <StatusBadge
                    status={e.eventType === 'notice_deadline' ? 'expiring' : 'pending'}
                    label={e.eventType === 'notice_deadline' ? 'Notice deadline' : 'Renewal'}
                    size="sm"
                  />
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
    </Card>
  );
}

function ValueAtRisk({ data }: { data: Dashboard }) {
  const risk = data.valueAtRisk;
  return (
    <Card component="section" aria-labelledby="risk-title" h="100%">
      <Group justify="space-between" mb={4}>
        <Title order={2} fz="md" id="risk-title">
          Annual value at risk
        </Title>
        <Badge variant="light" color="gray" radius="sm">
          Next {risk.windowDays} days
        </Badge>
      </Group>
      <Text size="xs" c="dimmed" mb="sm">
        Auto-renewing contracts whose notice deadline is near. Without notice they renew.
      </Text>
      {risk.items.length === 0 ? (
        <Text size="sm" c="dimmed">
          No notice deadlines in the next {risk.windowDays} days.
        </Text>
      ) : (
        <Stack gap="xs">
          {risk.items.map((item) => (
            <Group key={item.contractId} justify="space-between" wrap="nowrap" gap="sm">
              <Stack gap={0} style={{ minWidth: 0 }}>
                <Anchor component={Link} to={`/contracts/${item.contractId}`} size="sm" truncate>
                  {item.title ?? 'Contract'}
                </Anchor>
                <Text size="xs" c="dimmed">
                  Notice by <DateText value={item.noticeDeadline} size="xs" />
                </Text>
              </Stack>
              <MoneyText value={item.annualValue} size="sm" fw={600} fallback="No value" />
            </Group>
          ))}
        </Stack>
      )}
    </Card>
  );
}

function WorkQueue({ data }: { data: Dashboard }) {
  const items = [
    {
      count: data.work.reviewQueue,
      label: 'extracted values to review',
      to: '/review',
      icon: IconChecklist,
    },
    {
      count: data.work.openExceptions,
      label: 'invoice allocations to decide',
      to: '/exceptions',
      icon: IconAlertTriangle,
    },
    { count: data.work.openAlerts, label: 'open alerts', to: '/alerts', icon: IconBell },
    {
      count: data.work.vendorProposals,
      label: 'vendor matches to confirm',
      to: '/vendors?tab=proposals',
      icon: IconShieldExclamation,
    },
  ].filter((i) => i.count !== null && i.count !== undefined);
  return (
    <Card component="section" aria-labelledby="work-title">
      <Title order={2} fz="md" id="work-title" mb="sm">
        Waiting for you
      </Title>
      <Stack gap={6}>
        {items.map((item) => (
          <Group key={item.to} justify="space-between" wrap="nowrap">
            <Group gap="xs" wrap="nowrap">
              <item.icon size={16} aria-hidden />
              <Anchor component={Link} to={item.to} size="sm">
                {item.count} {item.label}
              </Anchor>
            </Group>
          </Group>
        ))}
      </Stack>
    </Card>
  );
}

export function DashboardPage() {
  const { me, can } = useSession();
  const query = useDashboard();
  const data = query.data;
  const firstName = me.displayName.split(' ')[0] ?? me.displayName;
  const loading = query.isPending;
  const renewals90 = data?.renewals.find((r) => r.withinDays === 90);
  const totalRemaining = (data?.budgetBurn ?? []).reduce<Record<string, number>>((acc, b) => {
    acc[b.remaining.currency] = (acc[b.remaining.currency] ?? 0) + Number(b.remaining.amount);
    return acc;
  }, {});

  return (
    <>
      <PageHeader
        title="Dashboard"
        description={`${greeting()}, ${firstName}. Figures for ${
          me.allDepartments
            ? 'all departments'
            : `the ${departmentSummary(me)} department${me.departments.length > 1 ? 's' : ''}`
        }${data ? `, as of ${new Date(data.asOf).toLocaleDateString(undefined, { dateStyle: 'medium' })}` : ''}.`}
      />
      {query.error ? (
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      ) : null}

      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }} spacing="md" mb="md">
        <KpiCard
          label="Contracts"
          icon={IconFileText}
          loading={loading}
          value={data?.contractCount ?? 0}
          hint={data ? `${data.contractsInReview} with values to review` : undefined}
          to="/contracts"
        />
        <KpiCard
          label="Renewals in 90 days"
          icon={IconCalendarDue}
          loading={loading}
          tone={renewals90 && renewals90.count > 0 ? 'warning' : 'default'}
          value={renewals90?.count ?? 0}
          hint={
            renewals90 ? (
              <MoneyList values={renewals90.annualValue} fallback="No value stated" />
            ) : undefined
          }
          to="/contracts"
        />
        <KpiCard
          label="Annual value at risk"
          icon={IconShieldExclamation}
          loading={loading}
          tone={data && data.valueAtRisk.count > 0 ? 'danger' : 'default'}
          value={data ? <MoneyList values={data.valueAtRisk.amounts} fallback="None" /> : null}
          hint={
            data
              ? `${plural(data.valueAtRisk.count, 'notice deadline')} in ${data.valueAtRisk.windowDays} days`
              : undefined
          }
          to="/alerts"
        />
        {can('budget:read') ? (
          <KpiCard
            label="Budget remaining"
            icon={IconReportMoney}
            loading={loading}
            tone={Object.values(totalRemaining).some((v) => v < 0) ? 'danger' : 'success'}
            value={
              Object.keys(totalRemaining).length ? (
                <MoneyList
                  values={Object.entries(totalRemaining).map(([currency, amount]) => ({
                    currency,
                    amount: amount.toFixed(4),
                  }))}
                />
              ) : (
                'No budget'
              )
            }
            hint={data?.fiscalYear ? `${data.fiscalYear}, after allocations` : undefined}
            to="/budget"
          />
        ) : (
          <KpiCard
            label="Awaiting review"
            icon={IconChecklist}
            loading={loading}
            value={data?.contractsInReview ?? 0}
            hint="Contracts with extracted values to confirm"
          />
        )}
      </SimpleGrid>

      <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="md" mb="md">
        <RenewalsChart data={data} loading={loading} />
        <VendorChart data={data} loading={loading} />
      </SimpleGrid>

      {can('budget:read') ? (
        <SimpleGrid cols={{ base: 1, lg: 3 }} spacing="md" mb="md">
          <div style={{ gridColumn: 'span 2' }}>
            <BudgetBurn data={data} loading={loading} />
          </div>
          {data ? <ValueAtRisk data={data} /> : null}
        </SimpleGrid>
      ) : null}

      {data ? (
        <SimpleGrid cols={{ base: 1, lg: 3 }} spacing="md">
          <div style={{ gridColumn: 'span 2' }}>
            <Upcoming data={data} />
          </div>
          <Stack gap="md">
            {!can('budget:read') ? <ValueAtRisk data={data} /> : null}
            <WorkQueue data={data} />
          </Stack>
        </SimpleGrid>
      ) : null}
    </>
  );
}
