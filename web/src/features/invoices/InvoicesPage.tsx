import { Button, Group, Select, Stack, Text, TextInput } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { IconFileInvoice, IconSearch, IconUpload } from '@tabler/icons-react';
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
} from '../../components';
import { reasonLabel } from '../allocations/api';
import {
  INVOICE_STATUS,
  KIND_LABELS,
  useInvoices,
  type Invoice,
  type InvoiceListParams,
} from './api';

function AllocationCell({ invoice }: { invoice: Invoice }) {
  const a = invoice.allocation;
  if (!a) {
    return (
      <Text size="sm" c="dimmed">
        {invoice.status === 'duplicate' || invoice.status === 'excluded'
          ? 'Not allocated'
          : 'Pending'}
      </Text>
    );
  }
  if (a.status === 'confirmed') {
    return (
      <Stack gap={0}>
        <StatusBadge
          status="confirmed"
          label={a.decision === 'auto' ? 'Posted automatically' : 'Posted'}
          size="sm"
        />
        {a.lineLabel ? (
          <Text size="xs" c="dimmed">
            {a.lineLabel}
          </Text>
        ) : null}
      </Stack>
    );
  }
  if (a.status === 'rejected') return <StatusBadge status="rejected" size="sm" />;
  return (
    <Stack gap={0}>
      <StatusBadge status="exception" label="Exception" size="sm" />
      <Text size="xs" c="dimmed">
        {a.exceptionReasons
          .filter((r) => r !== 'low_confidence')
          .map(reasonLabel)
          .join(', ') || 'Low confidence'}
      </Text>
    </Stack>
  );
}

const columns: DataTableColumn<Invoice>[] = [
  {
    id: 'number',
    header: 'Invoice',
    alwaysVisible: true,
    cell: (i) => (
      <Stack gap={0}>
        <Text size="sm" fw={600}>
          {i.invoiceNumber ?? i.filename}
        </Text>
        <Text size="xs" c="dimmed">
          {KIND_LABELS[i.documentKind] ?? i.documentKind}
          {i.projectCode ? ` · ${i.projectCode}` : ' · No project code'}
        </Text>
      </Stack>
    ),
  },
  {
    id: 'vendor',
    header: 'Vendor',
    cell: (i) => (
      <Stack gap={0}>
        <Text size="sm">{i.vendorMasterName ?? i.vendorName ?? 'Unknown'}</Text>
        {i.vendorMatch !== 'confirmed' ? (
          <Text size="xs" c="dimmed">
            {i.vendorMatch === 'proposed' ? 'Match not confirmed' : 'Not in vendor master'}
          </Text>
        ) : null}
      </Stack>
    ),
  },
  { id: 'date', header: 'Invoice date', cell: (i) => <DateText value={i.invoiceDate} size="sm" /> },
  {
    id: 'due',
    header: 'Due',
    defaultHidden: true,
    cell: (i) => <DateText value={i.dueDate} size="sm" />,
  },
  { id: 'department', header: 'Department', cell: (i) => i.departmentName },
  {
    id: 'net',
    header: 'Net',
    align: 'right',
    cell: (i) => <MoneyText value={i.netAmount} size="sm" />,
  },
  {
    id: 'total',
    header: 'Total',
    align: 'right',
    defaultHidden: true,
    cell: (i) => <MoneyText value={i.total} size="sm" />,
  },
  {
    id: 'status',
    header: 'Checks',
    cell: (i) => {
      const s = INVOICE_STATUS[i.status] ?? { label: i.status, status: i.status };
      return <StatusBadge status={s.status} label={s.label} size="sm" />;
    },
  },
  { id: 'allocation', header: 'Allocation', cell: (i) => <AllocationCell invoice={i} /> },
  {
    id: 'confidence',
    header: 'Match confidence',
    defaultHidden: true,
    cell: (i) => (i.allocation ? <ConfidenceBadge value={i.allocation.confidence} /> : null),
  },
  { id: 'fy', header: 'Fiscal year', defaultHidden: true, cell: (i) => i.fiscalYear ?? '' },
];

export function InvoicesPage() {
  const navigate = useNavigate();
  const { me, can } = useSession();
  const [q, setQ] = useState('');
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [status, setStatus] = useState<string | null>(null);
  const [kind, setKind] = useState<string | null>(null);
  const [departmentId, setDepartmentId] = useState<string | null>(null);
  const pages = useCursorPagination(25);
  const params: InvoiceListParams = {
    q: debouncedQ.trim() || undefined,
    status: (status as InvoiceListParams['status']) ?? undefined,
    documentKind: (kind as InvoiceListParams['documentKind']) ?? undefined,
    departmentId: departmentId ?? undefined,
    limit: pages.pageSize,
    cursor: pages.cursor ?? undefined,
  };
  const query = useInvoices(params);
  const filtered = Boolean(params.q || status || kind || departmentId);
  const counts = query.data?.counts ?? {};

  return (
    <>
      <PageHeader
        title="Invoices"
        description="Invoices read from uploaded documents, checked line by line and matched to a budget line. Credit notes reduce spend; quotes and proformas are kept but not allocated."
        actions={
          can('documents:upload') ? (
            <Button
              component={Link}
              to="/contracts/upload"
              leftSection={<IconUpload size={16} aria-hidden />}
            >
              Upload invoices
            </Button>
          ) : null
        }
      />
      <DataTable<Invoice>
        caption="Invoices"
        columns={columns}
        data={query.data?.items}
        loading={query.isPending}
        fetching={query.isFetching}
        error={query.error}
        onRetry={() => void query.refetch()}
        getRowId={(i) => i.id}
        storageKey="invoices"
        onRowClick={(i) => navigate(`/invoices/${i.id}`)}
        empty={
          filtered
            ? {
                icon: IconSearch,
                title: 'No invoices match these filters',
                description: 'Clear or change the filters to see more invoices.',
              }
            : {
                icon: IconFileInvoice,
                title: 'No invoices yet',
                description:
                  'Upload invoice PDFs. Each one is read, checked and matched to your budget automatically.',
              }
        }
        toolbar={
          <Group gap="xs" wrap="wrap">
            <TextInput
              size="xs"
              w={260}
              placeholder="Search number, vendor or project code"
              aria-label="Search invoices"
              leftSection={<IconSearch size={14} aria-hidden />}
              value={q}
              onChange={(e) => {
                setQ(e.currentTarget.value);
                pages.reset();
              }}
            />
            <Select
              size="xs"
              w={190}
              placeholder="Any check status"
              aria-label="Filter by check status"
              data={Object.entries(INVOICE_STATUS).map(([value, s]) => ({
                value,
                label: `${s.label}${counts[value] ? ` (${counts[value]})` : ''}`,
              }))}
              value={status}
              onChange={(v) => {
                setStatus(v);
                pages.reset();
              }}
              clearable
            />
            <Select
              size="xs"
              w={150}
              placeholder="All kinds"
              aria-label="Filter by document kind"
              data={Object.entries(KIND_LABELS).map(([value, label]) => ({ value, label }))}
              value={kind}
              onChange={(v) => {
                setKind(v);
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
        }}
      />
    </>
  );
}
