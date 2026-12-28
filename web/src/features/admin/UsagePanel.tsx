import { BarChart } from '@mantine/charts';
import {
  Alert,
  Badge,
  Group,
  Progress,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Title,
} from '@mantine/core';
import {
  IconCoin,
  IconInfoCircle,
  IconMessageChatbot,
  IconSparkles,
  IconStopwatch,
} from '@tabler/icons-react';
import { useState } from 'react';

import { ChartCard, EmptyState, KpiCard, ProblemAlert, TableSkeleton } from '../../components';
import { useLlmUsage } from './api';

function usd(value: string | number, digits = 2): string {
  return new Intl.NumberFormat(undefined, {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: digits,
    maximumFractionDigits: 4,
  }).format(Number(value));
}

function count(value: number): string {
  return new Intl.NumberFormat(undefined, { notation: 'compact' }).format(value);
}

const PROVIDER_LABEL: Record<string, string> = {
  anthropic: 'Live Claude API',
  recorded: 'Recorded responses (no API key)',
  fake: 'Fake provider',
};

/** Model calls, tokens and spend; the daily cap that stops live calls. */
export function UsagePanel() {
  const [days, setDays] = useState('30');
  const usage = useLlmUsage(Number(days));
  if (usage.isPending) return <TableSkeleton rows={4} />;
  if (usage.error) return <ProblemAlert error={usage.error} onRetry={() => void usage.refetch()} />;
  const u = usage.data;
  const cap = Number(u.dailySpendCapUsd);
  const today = Number(u.spentTodayUsd);
  const percent = cap > 0 ? Math.min(100, (today / cap) * 100) : 0;
  const rows = u.byDay.map((d) => ({
    day: d.day.slice(5),
    Cost: Number(d.costUsd),
    calls: d.calls,
  }));
  return (
    <Stack gap="md">
      <Group justify="space-between">
        <Group gap="xs">
          <Text size="sm" c="dimmed">
            Model provider
          </Text>
          <Badge variant="light" radius="sm" tt="none">
            {PROVIDER_LABEL[u.provider] ?? u.provider}
          </Badge>
        </Group>
        <SegmentedControl
          size="xs"
          aria-label="Period"
          value={days}
          onChange={setDays}
          data={[
            { value: '7', label: '7 days' },
            { value: '30', label: '30 days' },
            { value: '90', label: '90 days' },
          ]}
        />
      </Group>
      {u.provider !== 'anthropic' ? (
        <Alert icon={<IconInfoCircle size={18} aria-hidden />} color="blue" variant="light">
          No ANTHROPIC_API_KEY is set, so model answers replay recorded responses and cost nothing.
          Set the key in .env with MODEL_PROVIDER=auto to use Claude; spend then shows here.
        </Alert>
      ) : null}
      <SimpleGrid cols={{ base: 2, md: 4 }} spacing="sm">
        <KpiCard
          label={`Calls, last ${days} days`}
          value={count(u.totals.calls)}
          hint={`${u.totals.errors} failed`}
          icon={IconMessageChatbot}
        />
        <KpiCard
          label="Tokens in / out"
          value={`${count(u.totals.inputTokens)} / ${count(u.totals.outputTokens)}`}
          hint={`${count(u.totals.cacheReadTokens)} read from cache`}
          icon={IconSparkles}
        />
        <KpiCard label="Spend in period" value={usd(u.totals.costUsd)} icon={IconCoin} />
        <KpiCard
          label="Average latency"
          value={`${(u.totals.avgLatencyMs / 1000).toFixed(1)} s`}
          icon={IconStopwatch}
        />
      </SimpleGrid>
      <Stack gap={4}>
        <Group justify="space-between">
          <Text size="sm" fw={600}>
            Today: {usd(today)} of the {usd(cap)} daily cap
          </Text>
          <Text size="sm" c="dimmed">
            Live calls stop at the cap until midnight UTC
          </Text>
        </Group>
        <Progress
          value={percent}
          color={percent >= 90 ? 'red' : percent >= 70 ? 'orange' : 'brand'}
          aria-label={`Daily spend cap used: ${Math.round(percent)}%`}
          size="lg"
          radius="sm"
        />
      </Stack>
      <ChartCard
        title="Spend per day"
        description="Model cost in US dollars by UTC day."
        summary={
          rows.length
            ? rows.map((r) => `${r.day}: ${usd(r.Cost)} in ${r.calls} calls`).join('. ')
            : 'No model calls in the period.'
        }
        empty={
          <EmptyState
            icon={IconCoin}
            title="No model calls in the period"
            description="Calls appear as documents are processed and questions are asked."
            order={3}
          />
        }
        table={{
          columns: ['Day', 'Calls', 'Cost'],
          rows: rows.map((r) => ({ key: r.day, cells: [r.day, r.calls, usd(r.Cost)] })),
        }}
      >
        <BarChart
          h={220}
          data={rows}
          dataKey="day"
          series={[{ name: 'Cost', color: 'brand.6' }]}
          tickLine="y"
          gridAxis="y"
          withTooltip
          valueFormatter={(v) => usd(v)}
        />
      </ChartCard>
      <Stack gap="xs">
        <Title order={3} size="h5">
          By prompt and model
        </Title>
        {u.byPrompt.length === 0 ? (
          <Text size="sm" c="dimmed">
            No calls in the period.
          </Text>
        ) : (
          <Table.ScrollContainer minWidth={720}>
            <Table verticalSpacing={6} fz="sm" aria-label="Usage by prompt and model">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th scope="col">Prompt</Table.Th>
                  <Table.Th scope="col">Model</Table.Th>
                  <Table.Th scope="col" ta="right">
                    Calls
                  </Table.Th>
                  <Table.Th scope="col" ta="right">
                    Tokens in / out
                  </Table.Th>
                  <Table.Th scope="col" ta="right">
                    Avg latency
                  </Table.Th>
                  <Table.Th scope="col" ta="right">
                    Cost
                  </Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {u.byPrompt.map((p) => (
                  <Table.Tr key={`${p.promptName}.${p.promptVersion}.${p.modelId}.${p.provider}`}>
                    <Table.Td>
                      <Text size="sm" ff="monospace">
                        {p.promptName}.{p.promptVersion}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{p.modelId}</Text>
                      <Text size="xs" c="dimmed">
                        {p.provider}
                      </Text>
                    </Table.Td>
                    <Table.Td ta="right">
                      {p.calls}
                      {p.errors ? ` (${p.errors} failed)` : ''}
                    </Table.Td>
                    <Table.Td ta="right">
                      {count(p.inputTokens)} / {count(p.outputTokens)}
                    </Table.Td>
                    <Table.Td ta="right">{(p.avgLatencyMs / 1000).toFixed(1)} s</Table.Td>
                    <Table.Td ta="right">{usd(p.costUsd, 4)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Stack>
    </Stack>
  );
}
