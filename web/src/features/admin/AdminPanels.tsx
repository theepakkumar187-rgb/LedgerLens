import {
  Button,
  Group,
  Paper,
  SimpleGrid,
  Stack,
  Table,
  Text,
  VisuallyHidden,
} from '@mantine/core';
import {
  IconCircleCheck,
  IconDatabaseSearch,
  IconPuzzle,
  IconRefresh,
  IconVectorTriangle,
} from '@tabler/icons-react';
import { useState } from 'react';

import {
  ConfirmDialog,
  DateText,
  EmptyState,
  KpiCard,
  ProblemAlert,
  TableSkeleton,
} from '../../components';
import {
  useApproveCost,
  useAwaitingApproval,
  useIndexStatus,
  useRebuildIndex,
  type DocumentItem,
} from './api';

function usd(value: string): string {
  return new Intl.NumberFormat(undefined, { style: 'currency', currency: 'USD' }).format(
    Number(value),
  );
}

/** Very long documents wait here until an Admin approves the estimated model cost. */
export function ApprovalsPanel() {
  const awaiting = useAwaitingApproval();
  const approve = useApproveCost();
  const [confirming, setConfirming] = useState<DocumentItem | null>(null);
  if (awaiting.isPending) return <TableSkeleton rows={3} />;
  if (awaiting.error) {
    return <ProblemAlert error={awaiting.error} onRetry={() => void awaiting.refetch()} />;
  }
  const items = awaiting.data.items;
  if (items.length === 0) {
    return (
      <EmptyState
        icon={IconCircleCheck}
        title="Nothing waiting for approval"
        description="Documents longer than the page limit wait here with a cost estimate before the model reads them."
      />
    );
  }
  return (
    <>
      <Table.ScrollContainer minWidth={720}>
        <Table verticalSpacing="sm" aria-label="Documents waiting for a cost approval">
          <Table.Thead>
            <Table.Tr>
              <Table.Th scope="col">Document</Table.Th>
              <Table.Th scope="col">Department</Table.Th>
              <Table.Th scope="col">Pages</Table.Th>
              <Table.Th scope="col">Parts</Table.Th>
              <Table.Th scope="col">Estimated cost</Table.Th>
              <Table.Th scope="col">Uploaded</Table.Th>
              <Table.Th scope="col">
                <VisuallyHidden>Actions</VisuallyHidden>
              </Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {items.map((d) => (
              <Table.Tr key={d.id} data-testid="approval-row">
                <Table.Td>
                  <Text size="sm" fw={600}>
                    {d.filename}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {d.costEstimate?.modelId}
                  </Text>
                </Table.Td>
                <Table.Td>{d.departmentName}</Table.Td>
                <Table.Td>{d.costEstimate?.pages ?? d.pageCount}</Table.Td>
                <Table.Td>{d.costEstimate?.parts ?? '-'}</Table.Td>
                <Table.Td>
                  {d.costEstimate ? (
                    <Stack gap={0}>
                      <Text size="sm" fw={600}>
                        {usd(d.costEstimate.costUsd)}
                      </Text>
                      <Text size="xs" c="dimmed">
                        about {(d.costEstimate.inputTokens / 1000).toFixed(0)}k input tokens
                      </Text>
                    </Stack>
                  ) : (
                    '-'
                  )}
                </Table.Td>
                <Table.Td>
                  <DateText value={d.createdAt} mode="relative" />
                </Table.Td>
                <Table.Td>
                  <Button size="compact-sm" onClick={() => setConfirming(d)}>
                    Approve
                  </Button>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      <ConfirmDialog
        opened={confirming !== null}
        title="Approve the processing cost"
        confirmLabel="Approve and process"
        message={
          confirming?.costEstimate
            ? `${confirming.filename} has ${confirming.costEstimate.pages} pages and is read in ${confirming.costEstimate.parts} parts. The estimated model cost is ${usd(confirming.costEstimate.costUsd)}. The approval is recorded in the audit log.`
            : 'Approve the processing cost of this document.'
        }
        loading={approve.isPending}
        onCancel={() => setConfirming(null)}
        onConfirm={() => {
          if (!confirming) return;
          approve.mutate(confirming.id, { onSettled: () => setConfirming(null) });
        }}
      />
    </>
  );
}

/** Chunks per embedding model, and the jobs that re-embed or rebuild the index. */
export function SearchIndexPanel() {
  const status = useIndexStatus();
  const rebuild = useRebuildIndex();
  const [confirm, setConfirm] = useState<'reembed' | 'rebuild' | null>(null);
  if (status.isPending) return <TableSkeleton rows={2} />;
  if (status.error) {
    return <ProblemAlert error={status.error} onRetry={() => void status.refetch()} />;
  }
  const s = status.data;
  const chunks = Object.values(s.chunksByModel).reduce((a, b) => a + b, 0);
  return (
    <Stack gap="md">
      <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="sm">
        <KpiCard label="Indexed documents" value={String(s.documents)} icon={IconDatabaseSearch} />
        <KpiCard
          label="Chunks"
          value={String(chunks)}
          hint={`Chunker version ${s.chunkerVersion}`}
          icon={IconPuzzle}
        />
        <KpiCard
          label="Chunks with another embedding model"
          value={String(s.staleChunks)}
          hint={`Current model: ${s.currentModel}`}
          icon={IconVectorTriangle}
          tone={s.staleChunks > 0 ? 'warning' : 'default'}
        />
      </SimpleGrid>
      <Paper withBorder p="sm" radius="md">
        <Text size="sm" fw={600} mb={4}>
          Embedding models in the index
        </Text>
        {Object.entries(s.chunksByModel).map(([model, count]) => (
          <Text key={model} size="sm">
            {model}: {count} chunks
          </Text>
        ))}
      </Paper>
      <Group gap="xs">
        <Button
          variant="default"
          leftSection={<IconRefresh size={16} aria-hidden />}
          disabled={s.staleChunks === 0}
          onClick={() => setConfirm('reembed')}
        >
          Re-embed {s.staleChunks} chunks
        </Button>
        <Button variant="default" onClick={() => setConfirm('rebuild')}>
          Rebuild the whole index
        </Button>
      </Group>
      <ConfirmDialog
        opened={confirm !== null}
        title={confirm === 'rebuild' ? 'Rebuild the search index' : 'Re-embed chunks'}
        message={
          confirm === 'rebuild'
            ? 'Every processed document is chunked and embedded again in a background job. Search keeps working meanwhile.'
            : `The ${s.staleChunks} chunks stored with another embedding model get new vectors from ${s.currentModel}.`
        }
        confirmLabel="Start"
        loading={rebuild.isPending}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          if (confirm) rebuild.mutate(confirm, { onSettled: () => setConfirm(null) });
        }}
      />
    </Stack>
  );
}
