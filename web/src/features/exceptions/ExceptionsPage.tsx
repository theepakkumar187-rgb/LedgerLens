import { Text } from '@mantine/core';
import { IconAlertTriangle } from '@tabler/icons-react';

import {
  DateText,
  MoneyText,
  StatusBadge,
  type DataTableColumn,
  type Money,
} from '../../components';
import { ModuleListPage } from '../shared/ModuleListPage';

interface ExceptionRow {
  id: string;
  invoice: string;
  reason: string;
  difference: Money;
  raisedAt: string;
  status: string;
}

const columns: DataTableColumn<ExceptionRow>[] = [
  {
    id: 'invoice',
    header: 'Invoice',
    sortable: true,
    alwaysVisible: true,
    cell: (r) => (
      <Text size="sm" fw={500}>
        {r.invoice}
      </Text>
    ),
  },
  { id: 'reason', header: 'Reason', cell: (r) => r.reason },
  {
    id: 'difference',
    header: 'Difference',
    sortable: true,
    align: 'right',
    cell: (r) => <MoneyText value={r.difference} highlightNegative />,
  },
  {
    id: 'raisedAt',
    header: 'Raised',
    sortable: true,
    cell: (r) => <DateText value={r.raisedAt} mode="relative" />,
  },
  { id: 'status', header: 'Status', cell: (r) => <StatusBadge status={r.status} /> },
];

export function ExceptionsPage() {
  return (
    <ModuleListPage<ExceptionRow>
      title="Exceptions"
      description="Invoices whose amounts, rates or dates do not match the contract or the remaining budget."
      caption="Invoice exceptions"
      columns={columns}
      getRowId={(r) => r.id}
      storageKey="exceptions"
      searchPlaceholder="Filter by invoice or reason"
      defaultSort={{ columnId: 'raisedAt', direction: 'desc' }}
      statusOptions={[
        { value: 'pending', label: 'Pending' },
        { value: 'on_hold', label: 'On hold' },
        { value: 'approved', label: 'Approved' },
        { value: 'rejected', label: 'Rejected' },
      ]}
      empty={{
        icon: IconAlertTriangle,
        title: 'No open exceptions',
        description:
          'When an invoice does not match its contract or budget, it is listed here for Finance to resolve.',
      }}
    />
  );
}
