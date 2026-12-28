import { Button, Group, Select, Stack, Text, TextInput, Tooltip } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconCheck, IconChecklist, IconSearch } from '@tabler/icons-react';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { ApiError } from '../../api/problem';
import { useSession } from '../../app/auth/sessionContext';
import {
  ConfidenceBadge,
  DataTable,
  DateText,
  PageHeader,
  useCursorPagination,
  type DataTableColumn,
} from '../../components';
import {
  useConfirmField,
  useReviewQueue,
  type ReviewItem,
  type ReviewQueueParams,
} from '../contracts/api';
import { formatFieldValue, reviewReasonLabel } from '../contracts/format';

const FIELD_OPTIONS = [
  ['effective_date', 'Effective date'],
  ['end_date', 'End date'],
  ['auto_renew', 'Auto-renews'],
  ['notice_period_days', 'Notice period'],
  ['annual_value', 'Annual value'],
  ['payment_terms_days', 'Payment terms'],
  ['governing_law', 'Governing law'],
  ['vendor_name', 'Vendor'],
  ['title', 'Title'],
  ['contract_type', 'Contract type'],
].map(([value, label]) => ({ value: value ?? '', label: label ?? '' }));

function reviewLink(item: ReviewItem): string {
  return `/contracts/${item.contractId}?field=${encodeURIComponent(item.field.name)}`;
}

export function ReviewQueuePage() {
  const navigate = useNavigate();
  const { me, can } = useSession();
  const canEdit = can('contracts:edit');
  const [q, setQ] = useState('');
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [field, setField] = useState<string | null>(null);
  const [departmentId, setDepartmentId] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const pages = useCursorPagination(25);
  const confirm = useConfirmField();

  const params: ReviewQueueParams = {
    q: debouncedQ.trim() || undefined,
    field: field ?? undefined,
    departmentId: departmentId ?? undefined,
    limit: pages.pageSize,
    cursor: pages.cursor ?? undefined,
  };
  const query = useReviewQueue(params);

  const columns: DataTableColumn<ReviewItem>[] = [
    {
      id: 'field',
      header: 'Value to review',
      alwaysVisible: true,
      cell: (item) => (
        <Stack gap={2}>
          <Text size="sm" fw={600}>
            {item.field.label}
          </Text>
          <Text size="xs" c="dimmed">
            {item.field.reviewReasons.map(reviewReasonLabel).join('; ')}
          </Text>
        </Stack>
      ),
    },
    {
      id: 'value',
      header: 'Current value',
      cell: (item) =>
        item.field.value !== null ? (
          <Text size="sm">{formatFieldValue(item.field, item.field.value)}</Text>
        ) : (
          <Stack gap={0}>
            <Text size="sm" c="dimmed" fs="italic">
              Empty
            </Text>
            {item.field.proposedValue ? (
              <Text size="xs" c="dimmed">
                Model proposed: {item.field.proposedValue}
              </Text>
            ) : null}
          </Stack>
        ),
    },
    {
      id: 'contract',
      header: 'Contract',
      cell: (item) => (
        <Stack gap={0}>
          <Text size="sm">{item.contractTitle ?? item.filename}</Text>
          <Text size="xs" c="dimmed">
            {item.vendorName ?? 'Unknown vendor'} · version {item.versionNo}
          </Text>
        </Stack>
      ),
    },
    {
      id: 'source',
      header: 'Source',
      defaultHidden: true,
      cell: (item) =>
        item.field.quote ? (
          <Text size="xs" lineClamp={2} maw={320}>
            p. {item.field.page}: {item.field.quote}
          </Text>
        ) : (
          <Text size="xs" c="dimmed">
            No verified quote
          </Text>
        ),
    },
    {
      id: 'confidence',
      header: 'Confidence',
      cell: (item) => <ConfidenceBadge value={item.field.confidence} />,
    },
    { id: 'department', header: 'Department', cell: (item) => item.departmentName },
    {
      id: 'createdAt',
      header: 'Queued',
      cell: (item) => <DateText value={item.createdAt} mode="relative" size="sm" />,
    },
    {
      id: 'actions',
      header: 'Actions',
      alwaysVisible: true,
      align: 'right',
      cell: (item) => (
        <Group gap={6} justify="flex-end" wrap="nowrap" onClick={(e) => e.stopPropagation()}>
          {canEdit && item.field.value !== null ? (
            <Tooltip label="The value and its source are correct">
              <Button
                size="compact-xs"
                variant="default"
                leftSection={<IconCheck size={12} aria-hidden />}
                loading={confirming === item.field.id}
                aria-label={`Confirm ${item.field.label} of ${item.contractTitle ?? item.filename}`}
                onClick={() => {
                  setConfirming(item.field.id);
                  confirm.mutate(
                    { contractId: item.contractId, field: item.field },
                    {
                      onSettled: () => setConfirming(null),
                      onSuccess: () =>
                        notifications.show({
                          color: 'green',
                          message: `${item.field.label} confirmed.`,
                        }),
                      onError: (error) =>
                        notifications.show({
                          color: 'yellow',
                          title: 'Not confirmed',
                          message:
                            error instanceof ApiError && error.kind === 'conflict'
                              ? 'Someone changed this value. The list now shows the latest.'
                              : 'The value could not be confirmed. Try again.',
                        }),
                    },
                  );
                }}
              >
                Confirm
              </Button>
            </Tooltip>
          ) : null}
          <Button
            size="compact-xs"
            variant="default"
            component={Link}
            to={reviewLink(item)}
            aria-label={`Review ${item.field.label} of ${item.contractTitle ?? item.filename}`}
          >
            Review
          </Button>
        </Group>
      ),
    },
  ];

  const filtered = Boolean(params.q || field || departmentId);
  return (
    <>
      <PageHeader
        title="Review queue"
        description="Extracted values that could not be verified, or whose source does not clearly support them. Lowest confidence first. Open one to see its source page highlighted."
        badge={
          query.data ? (
            <Text size="sm" c="dimmed" component="span" data-testid="review-total">
              {query.data.total} open
            </Text>
          ) : null
        }
      />
      <DataTable<ReviewItem>
        caption="Review queue"
        columns={columns}
        data={query.data?.items}
        loading={query.isPending}
        fetching={query.isFetching}
        error={query.error}
        onRetry={() => void query.refetch()}
        getRowId={(item) => item.field.id}
        storageKey="review"
        onRowClick={(item) => navigate(reviewLink(item))}
        empty={
          filtered
            ? {
                icon: IconSearch,
                title: 'Nothing matches these filters',
                description: 'Clear the filters to see every open item.',
              }
            : {
                icon: IconChecklist,
                title: 'Nothing to review',
                description:
                  'Values from new contracts land here when their quote cannot be verified or a check fails, lowest confidence first.',
              }
        }
        toolbar={
          <Group gap="xs" wrap="wrap">
            <TextInput
              size="xs"
              w={240}
              placeholder="Search contract, vendor or file"
              aria-label="Search the review queue"
              leftSection={<IconSearch size={14} aria-hidden />}
              value={q}
              onChange={(e) => {
                setQ(e.currentTarget.value);
                pages.reset();
              }}
            />
            <Select
              size="xs"
              w={170}
              placeholder="All fields"
              aria-label="Filter by field"
              data={FIELD_OPTIONS}
              value={field}
              onChange={(v) => {
                setField(v);
                pages.reset();
              }}
              clearable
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
          totalCount: filtered ? undefined : query.data?.total,
        }}
      />
    </>
  );
}
