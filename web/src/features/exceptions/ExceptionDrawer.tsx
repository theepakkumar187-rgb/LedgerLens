import {
  ActionIcon,
  Alert,
  Anchor,
  Badge,
  Button,
  Divider,
  Drawer,
  Group,
  Radio,
  Select,
  Stack,
  Table,
  Text,
  Textarea,
  TextInput,
  Title,
  Tooltip,
  VisuallyHidden,
} from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconInfoCircle, IconPlus, IconTrash } from '@tabler/icons-react';
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';

import { ApiError, describeProblem } from '../../api/problem';
import { ConfidenceBadge, DateText, MoneyText, ProblemAlert, StatusBadge } from '../../components';
import {
  reasonLabel,
  useAllocation,
  useCandidateLines,
  useConfirmAllocation,
  useReassignAllocation,
  useRejectAllocation,
  useSplitAllocation,
  type Allocation,
} from '../allocations/api';
import { ReasonModal } from './ReasonModal';

const REASON_HELP: Record<string, string> = {
  missing_project_code:
    'The invoice prints no project code, so the line was chosen from the vendor and the description.',
  vendor_unconfirmed:
    'The vendor name on the invoice is close to a vendor in the master but not confirmed yet.',
  over_budget: 'Posting this amount takes the line over its budget. A reason is required.',
  low_confidence: 'The computed confidence is below the automatic posting threshold.',
  invoice_needs_review: 'The invoice arithmetic checks failed. Check the invoice before posting.',
  ranking_unavailable: 'The model was not available, so the lines were ranked by rules only.',
  reversed: 'The postings were reversed earlier.',
};

interface SplitRow {
  key: string;
  lineId: string | null;
  amount: string;
}

export interface ExceptionDrawerProps {
  allocationId: string | null;
  canDecide: boolean;
  onClose: () => void;
}

/** Full detail of one exception: why it needs a person, ranked lines, and every decision. */
export function ExceptionDrawer({ allocationId, canDecide, onClose }: ExceptionDrawerProps) {
  const query = useAllocation(allocationId ?? undefined);
  const allocation = query.data;
  const [chosen, setChosen] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [debounced] = useDebouncedValue(search, 250);
  const others = useCandidateLines(allocationId ?? undefined, debounced);
  const [reason, setReason] = useState('');
  const [mode, setMode] = useState<'line' | 'split'>('line');
  const [parts, setParts] = useState<SplitRow[]>([]);
  const [rejecting, setRejecting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const confirm = useConfirmAllocation();
  const reassign = useReassignAllocation();
  const reject = useRejectAllocation();
  const split = useSplitAllocation();

  useEffect(() => {
    // The proposal may point at a line of an earlier budget version (a re-import since); then
    // the best-ranked candidate on the active version is preselected.
    const candidates = allocation?.candidates ?? [];
    const proposed = candidates.find((c) => c.budgetLineId === allocation?.proposedLineId);
    setChosen(proposed?.budgetLineId ?? candidates[0]?.budgetLineId ?? null);
    setReason('');
    setError(null);
    setMode('line');
    setParts([]);
  }, [allocation?.id, allocation?.proposedLineId, allocation?.candidates]);

  const lineOptions = useMemo(
    () =>
      (others.data?.items ?? []).map((line) => ({
        value: line.budgetLineId,
        label: `${line.costCentre} / ${line.projectCode} · ${line.description}`,
      })),
    [others.data],
  );
  const overBudget = allocation?.exceptionReasons.includes('over_budget') ?? false;
  const busy = confirm.isPending || reassign.isPending || split.isPending || reject.isPending;

  function fail(err: unknown) {
    const problem = describeProblem(err);
    if (err instanceof ApiError && err.code === 'allocation.over_budget_reason_required') {
      setError('This takes the line over budget. Enter a reason to continue.');
      return;
    }
    setError(problem.message);
    if (problem.kind === 'conflict') void query.refetch();
  }

  function done(message: string) {
    notifications.show({ color: 'green', message });
    onClose();
  }

  function decideLine(target: Allocation) {
    if (!chosen) return;
    setError(null);
    const isCandidate = target.candidates.some((c) => c.budgetLineId === chosen);
    if (target.status === 'confirmed' || !isCandidate) {
      if (!reason.trim()) {
        setError('Enter a reason for choosing another line.');
        return;
      }
      reassign.mutate(
        { allocation: target, budgetLineId: chosen, reason: reason.trim() },
        { onSuccess: () => onClose(), onError: fail },
      );
      return;
    }
    confirm.mutate(
      { allocation: target, budgetLineId: chosen, reason },
      { onSuccess: () => done('Allocation confirmed and posted to the ledger.'), onError: fail },
    );
  }

  function decideSplit(target: Allocation) {
    setError(null);
    const valid = parts.filter((p) => p.lineId && p.amount.trim());
    split.mutate(
      {
        allocation: target,
        parts: valid.map((p) => ({ budgetLineId: p.lineId ?? '', amount: p.amount.trim() })),
        reason,
      },
      { onSuccess: () => onClose(), onError: fail },
    );
  }

  const splitTotal = parts.reduce((sum, p) => sum + (Number(p.amount) || 0), 0);
  const allLines = [
    ...(allocation?.candidates ?? []).map((c) => ({
      value: c.budgetLineId,
      label: `${c.costCentre} / ${c.projectCode} · ${c.description}`,
    })),
    ...lineOptions,
  ].filter((o, i, list) => list.findIndex((x) => x.value === o.value) === i);

  return (
    <Drawer
      opened={Boolean(allocationId)}
      onClose={onClose}
      position="right"
      size="xl"
      title={
        <Title order={2} fz="lg">
          {allocation?.invoice.invoiceNumber
            ? `Allocate invoice ${allocation.invoice.invoiceNumber}`
            : 'Allocate invoice'}
        </Title>
      }
    >
      {query.error ? (
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      ) : null}
      {allocation ? (
        <Stack gap="md">
          <Group justify="space-between" align="flex-start">
            <Stack gap={2}>
              <Text fw={600}>{allocation.invoice.vendorName ?? 'Unknown vendor'}</Text>
              <Text size="sm" c="dimmed">
                {allocation.departmentName} · {allocation.fiscalYear ?? 'No fiscal year'} ·{' '}
                <DateText value={allocation.invoice.invoiceDate} size="sm" />
              </Text>
              <Anchor component={Link} to={`/invoices/${allocation.invoiceId}`} size="sm">
                Open the invoice
              </Anchor>
            </Stack>
            <Stack gap={4} align="flex-end">
              <MoneyText value={allocation.amount} fw={700} size="lg" highlightNegative />
              <ConfidenceBadge
                value={allocation.confidence}
                explanation={`Method: ${allocation.method}`}
              />
            </Stack>
          </Group>

          <Stack gap={6}>
            {allocation.exceptionReasons.map((code) => (
              <Alert
                key={code}
                variant="light"
                color={code === 'over_budget' ? 'red' : 'yellow'}
                icon={<IconInfoCircle size={16} aria-hidden />}
                title={reasonLabel(code)}
                p="xs"
              >
                <Text size="xs">{REASON_HELP[code] ?? 'A person needs to decide.'}</Text>
              </Alert>
            ))}
          </Stack>

          {(allocation.invoice.lines ?? []).length ? (
            <Stack gap={2}>
              <Text size="sm" fw={600}>
                Invoice lines
              </Text>
              {(allocation.invoice.lines ?? []).map((line) => (
                <Text size="sm" key={line}>
                  {line}
                </Text>
              ))}
            </Stack>
          ) : null}

          <Divider />
          <Group justify="space-between">
            <Title order={3} fz="md">
              Budget line
            </Title>
            {canDecide ? (
              <Button
                size="compact-sm"
                variant="subtle"
                onClick={() => {
                  setMode(mode === 'line' ? 'split' : 'line');
                  setParts(
                    allocation.candidates.slice(0, 2).map((c, i) => ({
                      key: `${i}`,
                      lineId: c.budgetLineId,
                      amount: '',
                    })),
                  );
                }}
              >
                {mode === 'line' ? 'Split across lines' : 'Use one line'}
              </Button>
            ) : null}
          </Group>

          {mode === 'line' ? (
            <>
              <Radio.Group
                value={chosen}
                onChange={setChosen}
                label="Ranked candidates"
                description="Ranked by the model; confidence is computed from project code, vendor and the ranking."
              >
                <Table mt="xs" verticalSpacing={6} fz="sm" striped>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th w={36}>
                        <VisuallyHidden>Choose</VisuallyHidden>
                      </Table.Th>
                      <Table.Th>Line</Table.Th>
                      <Table.Th ta="right">Remaining</Table.Th>
                      <Table.Th ta="right">Score</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {allocation.candidates.map((c) => (
                      <Table.Tr key={c.budgetLineId}>
                        <Table.Td>
                          <Radio
                            value={c.budgetLineId}
                            aria-label={`${c.costCentre} ${c.projectCode} ${c.description}`}
                            disabled={!canDecide}
                          />
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm" fw={600}>
                            {c.costCentre} / {c.projectCode}
                          </Text>
                          <Text size="xs" c="dimmed">
                            {c.description}
                            {c.vendorName ? ` · ${c.vendorName}` : ''}
                          </Text>
                          <Group gap={4} mt={2}>
                            {c.projectMatch ? (
                              <Badge size="xs" variant="light" color="teal">
                                Project code matches
                              </Badge>
                            ) : null}
                            {c.vendorMatch ? (
                              <Badge size="xs" variant="light" color="teal">
                                Vendor matches
                              </Badge>
                            ) : null}
                          </Group>
                          {c.reason ? (
                            <Text size="xs" mt={2}>
                              {c.reason}
                            </Text>
                          ) : null}
                        </Table.Td>
                        <Table.Td ta="right">
                          <MoneyText value={c.remaining} size="sm" highlightNegative />
                          <Text size="xs" c="dimmed">
                            of <MoneyText value={c.budget} size="xs" />
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right">
                          {c.score !== null && c.score !== undefined
                            ? `${Math.round(c.score * 100)}%`
                            : '-'}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Radio.Group>
              {canDecide ? (
                <Select
                  label="Or choose another line in this department and year"
                  placeholder="Search cost centre, project or description"
                  searchable
                  clearable
                  data={lineOptions}
                  searchValue={search}
                  onSearchChange={setSearch}
                  value={
                    allocation.candidates.some((c) => c.budgetLineId === chosen) ? null : chosen
                  }
                  onChange={(value) => setChosen(value ?? allocation.proposedLineId ?? null)}
                  nothingFoundMessage="No lines found"
                />
              ) : null}
            </>
          ) : (
            <Stack gap="xs">
              {parts.map((part, index) => (
                <Group key={part.key} align="flex-end" wrap="nowrap" gap="xs">
                  <Select
                    label={`Line ${index + 1}`}
                    data={allLines}
                    value={part.lineId}
                    onChange={(value) =>
                      setParts(parts.map((p) => (p.key === part.key ? { ...p, lineId: value } : p)))
                    }
                    searchable
                    style={{ flex: 1 }}
                  />
                  <TextInput
                    label="Amount"
                    w={140}
                    inputMode="decimal"
                    value={part.amount}
                    onChange={(e) => {
                      const value = e.currentTarget.value;
                      setParts(
                        parts.map((p) => (p.key === part.key ? { ...p, amount: value } : p)),
                      );
                    }}
                  />
                  <Tooltip label="Remove line">
                    <ActionIcon
                      variant="subtle"
                      color="red"
                      aria-label={`Remove line ${index + 1}`}
                      disabled={parts.length <= 2}
                      onClick={() => setParts(parts.filter((p) => p.key !== part.key))}
                      mb={4}
                    >
                      <IconTrash size={16} aria-hidden />
                    </ActionIcon>
                  </Tooltip>
                </Group>
              ))}
              <Group justify="space-between">
                <Button
                  size="compact-sm"
                  variant="subtle"
                  leftSection={<IconPlus size={14} aria-hidden />}
                  onClick={() =>
                    setParts([...parts, { key: `${Date.now()}`, lineId: null, amount: '' }])
                  }
                >
                  Add line
                </Button>
                <Text size="sm" style={{ fontVariantNumeric: 'tabular-nums' }}>
                  {splitTotal.toFixed(2)} of {Number(allocation.amount.amount).toFixed(2)}{' '}
                  {allocation.amount.currency}
                </Text>
              </Group>
            </Stack>
          )}

          {canDecide ? (
            <Textarea
              label={overBudget ? 'Reason (required: over budget)' : 'Reason'}
              description="Required for over-budget postings and when you choose a line the model did not rank."
              autosize
              minRows={2}
              maxLength={1000}
              value={reason}
              onChange={(e) => setReason(e.currentTarget.value)}
            />
          ) : null}
          {error ? (
            <Alert color="red" variant="light" role="alert">
              {error}
            </Alert>
          ) : null}

          {allocation.postings.length ? (
            <Stack gap={2}>
              <Text size="sm" fw={600}>
                Current postings
              </Text>
              {allocation.postings.map((p) => (
                <Group key={p.id} justify="space-between">
                  <Text size="sm">{p.lineKey.split('|').slice(2, 4).join(' / ')}</Text>
                  <MoneyText value={p.amount} size="sm" />
                </Group>
              ))}
            </Stack>
          ) : null}

          {canDecide ? (
            <Group justify="space-between" mt="sm">
              <Button
                variant="default"
                color="red"
                onClick={() => setRejecting(true)}
                disabled={busy || allocation.status !== 'open'}
              >
                Reject
              </Button>
              <Group gap="xs">
                <Button variant="default" onClick={onClose} disabled={busy}>
                  Cancel
                </Button>
                {mode === 'line' ? (
                  <Button
                    onClick={() => decideLine(allocation)}
                    loading={confirm.isPending || reassign.isPending}
                    disabled={!chosen || (overBudget && !reason.trim())}
                  >
                    Confirm and post
                  </Button>
                ) : (
                  <Button onClick={() => decideSplit(allocation)} loading={split.isPending}>
                    Post split
                  </Button>
                )}
              </Group>
            </Group>
          ) : (
            <StatusBadge status="pending" label="Finance decides this allocation" />
          )}

          <ReasonModal
            opened={rejecting}
            title="Reject allocation"
            message="The invoice stays unallocated. Use this when it is charged elsewhere or should not be paid."
            confirmLabel="Reject"
            danger
            loading={reject.isPending}
            onCancel={() => setRejecting(false)}
            onConfirm={(text) =>
              reject.mutate(
                { allocation, reason: text },
                {
                  onSuccess: () => {
                    setRejecting(false);
                    onClose();
                  },
                  onError: (err) => {
                    setRejecting(false);
                    fail(err);
                  },
                },
              )
            }
          />
        </Stack>
      ) : null}
    </Drawer>
  );
}
