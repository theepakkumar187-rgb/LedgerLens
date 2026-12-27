import { Text } from '@mantine/core';
import { IconFileInvoice, IconUpload } from '@tabler/icons-react';

import {
  DateText,
  MoneyText,
  StatusBadge,
  type DataTableColumn,
  type Money,
} from '../../components';
import { ModuleListPage } from '../shared/ModuleListPage';

interface InvoiceRow {
  id: string;
  number: string;
  vendor: string;
  contract: string;
  invoiceDate: string;
  total: Money;
  status: string;
}

const columns: DataTableColumn<InvoiceRow>[] = [
  {
    id: 'number',
    header: 'Invoice',
    sortable: true,
    alwaysVisible: true,
    cell: (r) => (
      <Text size="sm" fw={500}>
        {r.number}
      </Text>
    ),
  },
  { id: 'vendor', header: 'Vendor', sortable: true, cell: (r) => r.vendor },
  { id: 'contract', header: 'Contract', cell: (r) => r.contract },
  {
    id: 'invoiceDate',
    header: 'Invoice date',
    sortable: true,
    cell: (r) => <DateText value={r.invoiceDate} />,
  },
  {
    id: 'total',
    header: 'Total',
    sortable: true,
    align: 'right',
    cell: (r) => <MoneyText value={r.total} />,
  },
  { id: 'status', header: 'Match', cell: (r) => <StatusBadge status={r.status} /> },
];

export function InvoicesPage() {
  return (
    <ModuleListPage<InvoiceRow>
      title="Invoices"
      description="Invoices matched to their contract and budget line, with any differences called out."
      caption="Invoices"
      columns={columns}
      getRowId={(r) => r.id}
      storageKey="invoices"
      searchPlaceholder="Filter by number or vendor"
      defaultSort={{ columnId: 'invoiceDate', direction: 'desc' }}
      statusOptions={[
        { value: 'matched', label: 'Matched' },
        { value: 'partially_matched', label: 'Partially matched' },
        { value: 'exception', label: 'Exception' },
      ]}
      pendingAction={{
        label: 'Upload invoices',
        icon: <IconUpload size={16} aria-hidden />,
        reason: 'Invoice upload arrives with invoice matching (Phase 4).',
      }}
      empty={{
        icon: IconFileInvoice,
        title: 'No invoices yet',
        description:
          'Uploaded invoices appear here with their extracted lines and how they match the contract.',
      }}
    />
  );
}
