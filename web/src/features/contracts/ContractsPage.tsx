import { Text } from '@mantine/core';
import { IconFileText, IconUpload } from '@tabler/icons-react';

import {
  ConfidenceBadge,
  DateText,
  MoneyText,
  StatusBadge,
  type DataTableColumn,
  type Money,
} from '../../components';
import { ModuleListPage } from '../shared/ModuleListPage';

export interface ContractRow {
  id: string;
  title: string;
  vendor: string;
  department: string;
  status: string;
  value: Money;
  endDate: string;
  confidence: number;
}

const columns: DataTableColumn<ContractRow>[] = [
  {
    id: 'title',
    header: 'Contract',
    sortable: true,
    alwaysVisible: true,
    cell: (r) => (
      <Text size="sm" fw={500}>
        {r.title}
      </Text>
    ),
  },
  { id: 'vendor', header: 'Vendor', sortable: true, cell: (r) => r.vendor },
  { id: 'department', header: 'Department', cell: (r) => r.department },
  { id: 'status', header: 'Status', cell: (r) => <StatusBadge status={r.status} /> },
  {
    id: 'value',
    header: 'Annual value',
    sortable: true,
    align: 'right',
    cell: (r) => <MoneyText value={r.value} />,
  },
  {
    id: 'endDate',
    header: 'End date',
    sortable: true,
    cell: (r) => <DateText value={r.endDate} />,
  },
  {
    id: 'confidence',
    header: 'Confidence',
    defaultHidden: true,
    cell: (r) => <ConfidenceBadge value={r.confidence} />,
  },
];

export function ContractsPage() {
  return (
    <ModuleListPage<ContractRow>
      title="Contracts"
      description="Every contract you can see, with its key terms, versions and renewal dates."
      caption="Contracts"
      columns={columns}
      getRowId={(r) => r.id}
      storageKey="contracts"
      searchPlaceholder="Filter by title or vendor"
      defaultSort={{ columnId: 'endDate', direction: 'asc' }}
      statusOptions={[
        { value: 'active', label: 'Active' },
        { value: 'expiring', label: 'Expiring soon' },
        { value: 'expired', label: 'Expired' },
        { value: 'draft', label: 'Draft' },
      ]}
      pendingAction={{
        label: 'Upload contract',
        icon: <IconUpload size={16} aria-hidden />,
        reason: 'Uploading arrives with document ingestion (Phase 2).',
      }}
      empty={{
        icon: IconFileText,
        title: 'No contracts yet',
        description:
          'Contracts appear here once they are uploaded and extracted. Each one shows its vendor, value, renewal date and the source page of every key term.',
      }}
    />
  );
}
