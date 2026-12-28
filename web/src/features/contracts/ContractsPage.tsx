import { Button, Group, Select, Stack, Text, TextInput } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { IconFileText, IconSearch, IconUpload } from '@tabler/icons-react';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';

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
  type SortState,
} from '../../components';
import { useContracts, type Contract, type ContractListParams } from './api';
import { RenewalBadge } from './components/RenewalBadge';
import { CONTRACT_TYPE_LABELS } from './format';

type SortField = NonNullable<ContractListParams['sort']>;
const SORTABLE: Record<string, SortField> = {
  title: 'title',
  vendor: 'vendor',
  annualValue: 'annualValue',
  renewal: 'renewalDate',
  endDate: 'endDate',
  updatedAt: 'updatedAt',
};

const columns: DataTableColumn<Contract>[] = [
  {
    id: 'title',
    header: 'Contract',
    sortable: true,
    alwaysVisible: true,
    cell: (c) => (
      <Stack gap={0}>
        <Text size="sm" fw={600}>
          {c.title ?? c.filename}
        </Text>
        <Text size="xs" c="dimmed">
          {c.contractNumber ?? c.filename}
          {c.versionCount > 1 ? ` · ${c.versionCount} versions` : ''}
        </Text>
      </Stack>
    ),
  },
  { id: 'vendor', header: 'Vendor', sortable: true, cell: (c) => c.vendorName ?? 'Unknown' },
  {
    id: 'type',
    header: 'Type',
    cell: (c) => (c.contractType ? (CONTRACT_TYPE_LABELS[c.contractType] ?? c.contractType) : ''),
  },
  { id: 'department', header: 'Department', cell: (c) => c.departmentName },
  {
    id: 'annualValue',
    header: 'Annual value',
    sortable: true,
    align: 'right',
    cell: (c) => <MoneyText value={c.annualValue} size="sm" />,
  },
  {
    id: 'renewal',
    header: 'Renewal',
    sortable: true,
    cell: (c) => (
      <RenewalBadge renewalDate={c.renewalDate} termStatus={c.termStatus} autoRenew={c.autoRenew} />
    ),
  },
  {
    id: 'notice',
    header: 'Notice deadline',
    defaultHidden: true,
    cell: (c) => <DateText value={c.noticeDeadline} size="sm" fallback="Not stated" />,
  },
  {
    id: 'endDate',
    header: 'End date',
    sortable: true,
    defaultHidden: true,
    cell: (c) => <DateText value={c.endDate} size="sm" />,
  },
  {
    id: 'review',
    header: 'Review',
    cell: (c) =>
      c.reviewCount > 0 ? (
        <StatusBadge status="pending_review" label={`${c.reviewCount} to review`} size="sm" />
      ) : (
        <StatusBadge status="approved" label="Ready" size="sm" />
      ),
  },
  {
    id: 'confidence',
    header: 'Lowest confidence',
    defaultHidden: true,
    cell: (c) =>
      c.minConfidence !== null && c.minConfidence !== undefined ? (
        <ConfidenceBadge value={c.minConfidence} />
      ) : null,
  },
  {
    id: 'updatedAt',
    header: 'Updated',
    sortable: true,
    defaultHidden: true,
    cell: (c) => <DateText value={c.updatedAt} mode="relative" size="sm" />,
  },
];

export function ContractsPage() {
  const navigate = useNavigate();
  const { me, can } = useSession();
  const [sort, setSort] = useState<SortState>({ columnId: 'renewal', direction: 'asc' });
  const [q, setQ] = useState('');
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [contractType, setContractType] = useState<string | null>(null);
  const [departmentId, setDepartmentId] = useState<string | null>(null);
  const [termStatus, setTermStatus] = useState<string | null>(null);
  const [within, setWithin] = useState<string | null>(null);
  const [reviewStatus, setReviewStatus] = useState<string | null>(null);
  const pages = useCursorPagination(25);

  const params: ContractListParams = {
    q: debouncedQ.trim() || undefined,
    contractType: (contractType as ContractListParams['contractType']) ?? undefined,
    departmentId: departmentId ?? undefined,
    termStatus: (termStatus as ContractListParams['termStatus']) ?? undefined,
    renewalWithinDays: within ? Number(within) : undefined,
    reviewStatus: (reviewStatus as ContractListParams['reviewStatus']) ?? undefined,
    sort: SORTABLE[sort.columnId] ?? 'renewalDate',
    order: sort.direction,
    limit: pages.pageSize,
    cursor: pages.cursor ?? undefined,
  };
  const query = useContracts(params);
  const filtered = Boolean(
    params.q || contractType || departmentId || termStatus || within || reviewStatus,
  );

  function onFilter<T>(setter: (v: T) => void) {
    return (value: T) => {
      setter(value);
      pages.reset();
    };
  }

  return (
    <>
      <PageHeader
        title="Contracts"
        description="The latest version of every contract you can see, with effective terms across amendments and the source page of each value."
        actions={
          can('documents:upload') ? (
            <Button
              component={Link}
              to="/contracts/upload"
              leftSection={<IconUpload size={16} aria-hidden />}
            >
              Upload documents
            </Button>
          ) : null
        }
      />
      <DataTable<Contract>
        caption="Contracts"
        columns={columns}
        data={query.data?.items}
        loading={query.isPending}
        fetching={query.isFetching}
        error={query.error}
        onRetry={() => void query.refetch()}
        getRowId={(c) => c.id}
        sort={sort}
        onSortChange={(next) => {
          setSort(next);
          pages.reset();
        }}
        storageKey="contracts"
        onRowClick={(c) => navigate(`/contracts/${c.id}`)}
        empty={
          filtered
            ? {
                icon: IconSearch,
                title: 'No contracts match these filters',
                description: 'Clear or change the filters to see more contracts.',
              }
            : {
                icon: IconFileText,
                title: 'No contracts yet',
                description:
                  'Upload a contract to extract its vendor, value, term, renewal and notice dates, each with the page it came from.',
                action: can('documents:upload') ? (
                  <Button component={Link} to="/contracts/upload" size="xs">
                    Upload documents
                  </Button>
                ) : undefined,
              }
        }
        toolbar={
          <Group gap="xs" wrap="wrap">
            <TextInput
              size="xs"
              w={240}
              placeholder="Search title, vendor or reference"
              aria-label="Search contracts"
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
              placeholder="All types"
              aria-label="Filter by contract type"
              data={Object.entries(CONTRACT_TYPE_LABELS).map(([value, label]) => ({
                value,
                label,
              }))}
              value={contractType}
              onChange={onFilter(setContractType)}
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
                onChange={onFilter(setDepartmentId)}
                clearable
              />
            ) : null}
            <Select
              size="xs"
              w={160}
              placeholder="Any term status"
              aria-label="Filter by term status"
              data={[
                { value: 'active', label: 'Active' },
                { value: 'expiring', label: 'Ending within 90 days' },
                { value: 'expired', label: 'Expired' },
                { value: 'unknown', label: 'No end date' },
              ]}
              value={termStatus}
              onChange={onFilter(setTermStatus)}
              clearable
            />
            <Select
              size="xs"
              w={170}
              placeholder="Any renewal date"
              aria-label="Filter by renewal window"
              data={[
                { value: '30', label: 'Renews in 30 days' },
                { value: '60', label: 'Renews in 60 days' },
                { value: '90', label: 'Renews in 90 days' },
                { value: '180', label: 'Renews in 6 months' },
                { value: '365', label: 'Renews in 12 months' },
              ]}
              value={within}
              onChange={onFilter(setWithin)}
              clearable
            />
            <Select
              size="xs"
              w={150}
              placeholder="Any review state"
              aria-label="Filter by review state"
              data={[
                { value: 'in_review', label: 'Needs review' },
                { value: 'ready', label: 'Ready' },
              ]}
              value={reviewStatus}
              onChange={onFilter(setReviewStatus)}
              clearable
            />
            {filtered ? (
              <Button
                size="compact-xs"
                variant="subtle"
                onClick={() => {
                  setQ('');
                  setContractType(null);
                  setDepartmentId(null);
                  setTermStatus(null);
                  setWithin(null);
                  setReviewStatus(null);
                  pages.reset();
                }}
              >
                Clear filters
              </Button>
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
        }}
      />
    </>
  );
}
