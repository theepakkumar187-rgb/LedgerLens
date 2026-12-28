import {
  Card,
  Group,
  SegmentedControl,
  Skeleton,
  Stack,
  Table,
  Text,
  Title,
  VisuallyHidden,
} from '@mantine/core';
import { useId, useState, type ReactNode } from 'react';

export interface ChartTable {
  columns: string[];
  rows: { key: string; cells: ReactNode[] }[];
}

export interface ChartCardProps {
  title: string;
  description?: ReactNode;
  /** One sentence describing what the chart shows, read by screen readers. */
  summary: string;
  /** The same data as a table: shown on request and always available to screen readers. */
  table: ChartTable;
  loading?: boolean;
  /** Shown instead of the chart when there is no data. */
  empty?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  height?: number;
}

/**
 * A chart with an accessible alternative: the chart is an image with a text summary, and the
 * data is one click away as a table (WCAG 1.1.1, 1.4.1). Colour is never the only carrier of
 * meaning because the table and the legend carry the values and labels.
 */
export function ChartCard({
  title,
  description,
  summary,
  table,
  loading,
  empty,
  actions,
  children,
  height = 240,
}: ChartCardProps) {
  const [view, setView] = useState<'chart' | 'table'>('chart');
  const headingId = useId();
  const showEmpty = !loading && table.rows.length === 0 && empty;

  const dataTable = (
    <Table striped withTableBorder={false} fz="sm" verticalSpacing={6}>
      <Table.Thead>
        <Table.Tr>
          {table.columns.map((column, i) => (
            <Table.Th key={column} ta={i === 0 ? 'left' : 'right'}>
              {column}
            </Table.Th>
          ))}
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {table.rows.map((row) => (
          <Table.Tr key={row.key}>
            {row.cells.map((cell, i) => (
              <Table.Td key={i} ta={i === 0 ? 'left' : 'right'}>
                {cell}
              </Table.Td>
            ))}
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  );

  return (
    <Card component="section" aria-labelledby={headingId} h="100%">
      <Group justify="space-between" align="flex-start" mb="sm" wrap="nowrap" gap="sm">
        <Stack gap={2}>
          <Title order={2} fz="md" id={headingId}>
            {title}
          </Title>
          {description ? (
            <Text size="xs" c="dimmed">
              {description}
            </Text>
          ) : null}
        </Stack>
        <Group gap="xs" wrap="nowrap">
          {actions}
          {!showEmpty && !loading ? (
            <SegmentedControl
              size="xs"
              aria-label={`Show ${title} as`}
              value={view}
              onChange={(v) => setView(v as 'chart' | 'table')}
              data={[
                { value: 'chart', label: 'Chart' },
                { value: 'table', label: 'Table' },
              ]}
            />
          ) : null}
        </Group>
      </Group>
      {loading ? (
        <Skeleton height={height} radius="md" />
      ) : showEmpty ? (
        empty
      ) : view === 'chart' ? (
        <>
          <div role="img" aria-label={summary} style={{ minHeight: height }}>
            <div aria-hidden>{children}</div>
          </div>
          <VisuallyHidden>{dataTable}</VisuallyHidden>
        </>
      ) : (
        dataTable
      )}
    </Card>
  );
}
