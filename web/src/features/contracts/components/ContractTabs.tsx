import { Button, Card, Group, Skeleton, Stack, Text, Timeline, Tooltip } from '@mantine/core';
import {
  IconCircleCheck,
  IconEye,
  IconFileText,
  IconHistory,
  IconPencil,
  IconRobot,
} from '@tabler/icons-react';

import { DateText, EmptyState, MoneyText, ProblemAlert, StatusBadge } from '../../../components';
import type { Clause, Contract, ContractField, HistoryEntry } from '../api';
import { SourceQuote } from './SourceQuote';
import { CLAUSE_LABELS, DOCUMENT_KIND_LABELS, formatFieldValue } from '../format';

function LoadingRows() {
  return (
    <Stack gap="xs" aria-busy>
      {[0, 1, 2].map((i) => (
        <Skeleton key={i} height={56} radius="sm" />
      ))}
    </Stack>
  );
}

export function ClausesPanel({
  clauses,
  loading,
  error,
  onRetry,
  onShowSource,
}: {
  clauses: Clause[] | undefined;
  loading: boolean;
  error: unknown;
  onRetry: () => void;
  onShowSource: (clause: Clause) => void;
}) {
  if (loading) return <LoadingRows />;
  if (error) return <ProblemAlert error={error} onRetry={onRetry} />;
  if (!clauses || clauses.length === 0) {
    return (
      <EmptyState
        icon={IconFileText}
        title="No clauses found"
        description="Notable clauses such as termination, liability and data protection appear here with their source page."
      />
    );
  }
  return (
    <Stack gap="xs">
      {clauses.map((clause) => (
        <Card key={clause.id} withBorder padding="sm" radius="sm" data-testid="clause">
          <Group justify="space-between" align="flex-start" wrap="nowrap">
            <Stack gap={2} style={{ minWidth: 0 }}>
              <Group gap={6}>
                <Text size="sm" fw={600} component="h2" m={0}>
                  {clause.title}
                </Text>
                <StatusBadge
                  status={clause.clauseType}
                  tone="neutral"
                  label={CLAUSE_LABELS[clause.clauseType] ?? clause.clauseType}
                  size="sm"
                />
                {!clause.verified ? (
                  <StatusBadge
                    status="unverified"
                    tone="warning"
                    label="Source not verified"
                    size="sm"
                  />
                ) : null}
              </Group>
              <Text size="sm">{clause.summary}</Text>
            </Stack>
            {clause.verified && clause.page ? (
              <Tooltip label={`Show source on page ${clause.page}`}>
                <Button
                  variant="subtle"
                  size="compact-xs"
                  leftSection={<IconEye size={14} aria-hidden />}
                  onClick={() => onShowSource(clause)}
                  aria-label={`Show source of ${clause.title} on page ${clause.page}`}
                >
                  Page {clause.page}
                </Button>
              </Tooltip>
            ) : null}
          </Group>
          {clause.quote ? <SourceQuote quote={clause.quote} /> : null}
        </Card>
      ))}
    </Stack>
  );
}

export function VersionTimeline({
  versions,
  currentId,
  loading,
  error,
  onRetry,
  onOpen,
}: {
  versions: Contract[] | undefined;
  currentId: string;
  loading: boolean;
  error: unknown;
  onRetry: () => void;
  onOpen: (id: string) => void;
}) {
  if (loading) return <LoadingRows />;
  if (error) return <ProblemAlert error={error} onRetry={onRetry} />;
  if (!versions || versions.length === 0) return null;
  const current = versions.findIndex((v) => v.id === currentId);
  return (
    <Timeline active={current} bulletSize={22} lineWidth={2}>
      {versions.map((v) => (
        <Timeline.Item
          key={v.id}
          bullet={
            <Text size="xs" fw={700}>
              {v.versionNo}
            </Text>
          }
          title={
            <Group gap={6}>
              <Text size="sm" fw={600} component="span">
                {DOCUMENT_KIND_LABELS[v.documentKind ?? ''] ?? 'Document'} - version {v.versionNo}
              </Text>
              {v.isHead ? <StatusBadge status="active" label="Latest" size="sm" /> : null}
              {v.id === currentId ? (
                <StatusBadge status="viewing" tone="info" label="Viewing" size="sm" />
              ) : null}
            </Group>
          }
          data-testid="version"
        >
          <Text size="xs" c="dimmed">
            {v.filename}
          </Text>
          <Group gap="md" mt={4}>
            <Group gap={4}>
              <Text size="xs" c="dimmed">
                Effective
              </Text>
              <DateText value={v.effectiveDate} size="xs" />
            </Group>
            <Group gap={4}>
              <Text size="xs" c="dimmed">
                Annual value
              </Text>
              <MoneyText value={v.annualValue} size="xs" />
            </Group>
          </Group>
          {v.id !== currentId ? (
            <Button variant="subtle" size="compact-xs" mt={4} onClick={() => onOpen(v.id)}>
              Open version {v.versionNo}
            </Button>
          ) : null}
        </Timeline.Item>
      ))}
    </Timeline>
  );
}

const ACTION_LABELS: Record<string, { label: string; icon: typeof IconHistory }> = {
  'contract.extracted': { label: 'Extracted from the document', icon: IconRobot },
  'contract.field_updated': { label: 'Value corrected', icon: IconPencil },
  'contract.field_confirmed': { label: 'Value confirmed', icon: IconCircleCheck },
};

function describeChange(entry: HistoryEntry, fields: Map<string, ContractField>) {
  const after = (entry.after ?? {}) as Record<string, unknown>;
  const before = (entry.before ?? {}) as Record<string, unknown>;
  const name = typeof after.field === 'string' ? after.field : null;
  const field = name ? fields.get(name) : undefined;
  if (!name || !field) return null;
  const fmt = (v: unknown) =>
    v === null || v === undefined || v === ''
      ? 'empty'
      : formatFieldValue(field, v as ContractField['value']);
  return {
    label: field.label,
    from: fmt(before.value),
    to: fmt(after.value),
    reason: typeof after.reason === 'string' ? after.reason : null,
  };
}

export function HistoryPanel({
  entries,
  fields,
  loading,
  error,
  onRetry,
}: {
  entries: HistoryEntry[] | undefined;
  fields: ContractField[];
  loading: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  if (loading) return <LoadingRows />;
  if (error) return <ProblemAlert error={error} onRetry={onRetry} />;
  if (!entries || entries.length === 0) {
    return (
      <EmptyState
        icon={IconHistory}
        title="No history yet"
        description="Extraction, corrections and confirmations are recorded here with who made them and when."
      />
    );
  }
  const byName = new Map(fields.map((f) => [f.name, f]));
  return (
    <Timeline bulletSize={24} lineWidth={2} data-testid="history">
      {entries.map((entry) => {
        const meta = ACTION_LABELS[entry.action] ?? { label: entry.action, icon: IconHistory };
        const Icon = meta.icon;
        const change = describeChange(entry, byName);
        return (
          <Timeline.Item
            key={entry.id}
            bullet={<Icon size={13} aria-hidden />}
            title={
              <Text size="sm" fw={600} component="span">
                {change ? `${meta.label}: ${change.label}` : meta.label}
              </Text>
            }
            data-testid="history-entry"
          >
            <Group gap={6}>
              <Text size="xs" c="dimmed">
                {entry.actorName ?? 'LedgerLens pipeline'}
              </Text>
              <DateText value={entry.occurredAt} mode="datetime" size="xs" c="dimmed" />
            </Group>
            {change && entry.action === 'contract.field_updated' ? (
              <Text size="xs" mt={2}>
                {change.from} → <strong>{change.to}</strong>
              </Text>
            ) : null}
            {change?.reason ? (
              <Text size="xs" c="dimmed" mt={2}>
                Reason: {change.reason}
              </Text>
            ) : null}
          </Timeline.Item>
        );
      })}
    </Timeline>
  );
}
