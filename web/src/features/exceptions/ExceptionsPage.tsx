import { Badge, Button, Chip, Group, Select, Stack, Text, TextInput } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconCircleCheck, IconListCheck, IconSearch } from '@tabler/icons-react';
import { useState } from 'react';

import { ApiError, describeProblem } from '../../api/problem';
import { useSession } from '../../app/auth/sessionContext';
import {
  ConfidenceBadge,
  DataTable,
  DateText,
  MoneyText,
  PageHeader,
  StatusBadge,
  useCursorPagination,
  type DataTableColumn,
} from '../../components';
import {
  reasonLabel,
  useBulkConfirm,
  useConfirmAllocation,
  useExceptions,
  type Allocation,
  type ExceptionParams,
} from '../allocations/api';
import { ExceptionDrawer } from './ExceptionDrawer';
import { ReasonModal } from './ReasonModal';

function topCandidate(a: Allocation) {
  return a.candidates.find((c) => c.budgetLineId === a.proposedLineId) ?? a.candidates[0];
}

export function ExceptionsPage() {
  const { me, can } = useSession();
  const canDecide = can('allocations:confirm');
  const [reason, setReason] = useState<string | null>(null);
  const [q, setQ] = useState('');
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [departmentId, setDepartmentId] = useState<string | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [openId, setOpenId] = useState<string | null>(null);
  const [needsReason, setNeedsReason] = useState<Allocation | null>(null);
  const pages = useCursorPagination(25);
  const params: ExceptionParams = {
    reason: reason ?? undefined,
    q: debouncedQ.trim() || undefined,
    departmentId: departmentId ?? undefined,
    limit: pages.pageSize,
    cursor: pages.cursor ?? undefined,
  };
  const query = useExceptions(params);
  const confirm = useConfirmAllocation();
  const bulk = useBulkConfirm();
  const reasons = query.data?.reasons ?? {};
  const items = query.data?.items ?? [];

  function confirmOne(allocation: Allocation, text?: string) {
    const candidate = topCandidate(allocation);
    confirm.mutate(
      { allocation, budgetLineId: candidate?.budgetLineId, reason: text },
      {
        onSuccess: (result) => {
          setNeedsReason(null);
          notifications.show({
            color: 'green',
            title: 'Allocation confirmed',
            message: `${result.invoice.invoiceNumber ?? 'Invoice'} posted to ${
              candidate ? `${candidate.costCentre} / ${candidate.projectCode}` : 'the budget line'
            }.`,
          });
        },
        onError: (err) => {
          if (err instanceof ApiError && err.code === 'allocation.over_budget_reason_required') {
            setNeedsReason(allocation);
            return;
          }
          const problem = describeProblem(err);
          notifications.show({ color: 'red', title: problem.title, message: problem.message });
          if (problem.kind === 'conflict') void query.refetch();
        },
      },
    );
  }

  const columns: DataTableColumn<Allocation>[] = [
    {
      id: 'invoice',
      header: 'Invoice',
      alwaysVisible: true,
      cell: (a) => (
        <Stack gap={0}>
          <Text size="sm" fw={600}>
            {a.invoice.invoiceNumber ?? 'No number'}
          </Text>
          <Text size="xs" c="dimmed">
            {a.invoice.printedVendorName ?? a.invoice.vendorName ?? 'Unknown vendor'}
          </Text>
        </Stack>
      ),
    },
    {
      id: 'date',
      header: 'Invoice date',
      cell: (a) => <DateText value={a.invoice.invoiceDate} size="sm" />,
    },
    { id: 'department', header: 'Department', defaultHidden: true, cell: (a) => a.departmentName },
    {
      id: 'amount',
      header: 'Net amount',
      align: 'right',
      cell: (a) => <MoneyText value={a.amount} size="sm" highlightNegative />,
    },
    {
      id: 'reasons',
      header: 'Why',
      cell: (a) => (
        <Group gap={4}>
          {a.exceptionReasons
            .filter((r) => r !== 'low_confidence' || a.exceptionReasons.length === 1)
            .map((r) => (
              <StatusBadge
                key={r}
                status={r === 'over_budget' ? 'exception' : 'on_hold'}
                label={reasonLabel(r)}
                size="sm"
              />
            ))}
        </Group>
      ),
    },
    {
      id: 'suggestion',
      header: 'Suggested budget line',
      cell: (a) => {
        const c = topCandidate(a);
        if (!c)
          return (
            <Text size="sm" c="dimmed">
              No candidate
            </Text>
          );
        return (
          <Stack gap={0}>
            <Text size="sm" fw={600}>
              {c.costCentre} / {c.projectCode}
            </Text>
            <Text size="xs" c="dimmed">
              {c.description} · <MoneyText value={c.remaining} size="xs" highlightNegative /> left
            </Text>
          </Stack>
        );
      },
    },
    {
      id: 'confidence',
      header: 'Confidence',
      cell: (a) => <ConfidenceBadge value={a.confidence} explanation={`Method: ${a.method}`} />,
    },
    {
      id: 'actions',
      header: 'Actions',
      alwaysVisible: true,
      align: 'right',
      cell: (a) => (
        <Group gap={6} justify="flex-end" wrap="nowrap">
          <Button
            size="compact-sm"
            variant="default"
            onClick={(e) => {
              e.stopPropagation();
              setOpenId(a.id);
            }}
            aria-label={`Review ${a.invoice.invoiceNumber ?? 'invoice'}`}
          >
            Review
          </Button>
          {canDecide && topCandidate(a) ? (
            <Button
              size="compact-sm"
              leftSection={<IconCircleCheck size={14} aria-hidden />}
              loading={confirm.isPending && confirm.variables?.allocation.id === a.id}
              onClick={(e) => {
                e.stopPropagation();
                if (a.exceptionReasons.includes('over_budget')) setNeedsReason(a);
                else confirmOne(a);
              }}
              aria-label={`Confirm ${a.invoice.invoiceNumber ?? 'invoice'}`}
            >
              Confirm
            </Button>
          ) : null}
        </Group>
      ),
    },
  ];

  const reasonChips = Object.entries(reasons).sort((a, b) => b[1] - a[1]);

  return (
    <>
      <PageHeader
        title="Exceptions"
        badge={
          query.data ? (
            <Badge variant="light" color="gray" radius="sm">
              {items.length}
              {query.data.nextCursor ? '+' : ''} open
            </Badge>
          ) : null
        }
        description="Invoices the matcher could not post on its own. Confirm the suggested budget line in one click, or review the ranked candidates, move, split or reject."
      />
      <DataTable<Allocation>
        caption="Allocation exceptions"
        columns={columns}
        data={items}
        loading={query.isPending}
        fetching={query.isFetching}
        error={query.error}
        onRetry={() => void query.refetch()}
        getRowId={(a) => a.id}
        getRowLabel={(a) => a.invoice.invoiceNumber ?? a.id}
        storageKey="exceptions"
        onRowClick={(a) => setOpenId(a.id)}
        selection={
          canDecide
            ? {
                selectedIds: selected,
                onChange: setSelected,
                actions: (ids) => (
                  <Button
                    size="compact-sm"
                    leftSection={<IconListCheck size={14} aria-hidden />}
                    loading={bulk.isPending}
                    onClick={() => {
                      const chosen = items.filter(
                        (a) => ids.includes(a.id) && !a.exceptionReasons.includes('over_budget'),
                      );
                      bulk.mutate(
                        chosen.map((a) => ({ allocationId: a.id, etag: a.etag })),
                        {
                          onSuccess: (result) => {
                            const ok = result.results.filter((r) => r.status === 200).length;
                            const failed = result.results.length - ok;
                            const skipped = ids.length - chosen.length;
                            notifications.show({
                              color: failed ? 'yellow' : 'green',
                              title: 'Bulk confirm finished',
                              message: `${ok} confirmed${failed ? `, ${failed} failed` : ''}${
                                skipped ? `, ${skipped} over budget left for review` : ''
                              }.`,
                            });
                            setSelected([]);
                          },
                          onError: (err) => {
                            const problem = describeProblem(err);
                            notifications.show({
                              color: 'red',
                              title: problem.title,
                              message: problem.message,
                            });
                          },
                        },
                      );
                    }}
                  >
                    Confirm selected
                  </Button>
                ),
              }
            : undefined
        }
        empty={
          reason || params.q
            ? {
                icon: IconSearch,
                title: 'No exceptions match these filters',
                description: 'Clear the filters to see every open exception.',
              }
            : {
                icon: IconCircleCheck,
                title: 'No open exceptions',
                description:
                  'Every invoice is allocated. New exceptions appear here when an invoice cannot be matched with confidence.',
              }
        }
        toolbar={
          <Group gap="xs" wrap="wrap">
            <TextInput
              size="xs"
              w={240}
              placeholder="Search invoice number or vendor"
              aria-label="Search exceptions"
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
            <Chip.Group
              value={reason ?? ''}
              onChange={(v) => {
                const value = Array.isArray(v) ? (v[0] ?? '') : v;
                setReason(value || null);
                pages.reset();
              }}
            >
              <Group gap={6}>
                <Chip value="" size="xs" variant="outline">
                  All reasons
                </Chip>
                {reasonChips.map(([code, count]) => (
                  <Chip key={code} value={code} size="xs" variant="outline">
                    {reasonLabel(code)} ({count})
                  </Chip>
                ))}
              </Group>
            </Chip.Group>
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
      <ExceptionDrawer
        allocationId={openId}
        canDecide={canDecide}
        onClose={() => setOpenId(null)}
      />
      <ReasonModal
        opened={Boolean(needsReason)}
        title="Over budget"
        message="Posting this invoice takes the budget line over its budget. Give the reason it should be posted anyway."
        confirmLabel="Confirm and post"
        loading={confirm.isPending}
        onCancel={() => setNeedsReason(null)}
        onConfirm={(text) => needsReason && confirmOne(needsReason, text)}
      />
    </>
  );
}
