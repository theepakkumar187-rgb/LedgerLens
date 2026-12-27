import { Text } from '@mantine/core';
import { IconChecklist } from '@tabler/icons-react';

import { ConfidenceBadge, DateText, StatusBadge, type DataTableColumn } from '../../components';
import { ModuleListPage } from '../shared/ModuleListPage';

interface ReviewRow {
  id: string;
  document: string;
  field: string;
  value: string;
  confidence: number;
  status: string;
  createdAt: string;
}

const columns: DataTableColumn<ReviewRow>[] = [
  {
    id: 'document',
    header: 'Document',
    sortable: true,
    alwaysVisible: true,
    cell: (r) => (
      <Text size="sm" fw={500}>
        {r.document}
      </Text>
    ),
  },
  { id: 'field', header: 'Field', cell: (r) => r.field },
  { id: 'value', header: 'Extracted value', cell: (r) => r.value },
  {
    id: 'confidence',
    header: 'Confidence',
    sortable: true,
    cell: (r) => <ConfidenceBadge value={r.confidence} />,
  },
  { id: 'status', header: 'Status', cell: (r) => <StatusBadge status={r.status} /> },
  {
    id: 'createdAt',
    header: 'Queued',
    sortable: true,
    cell: (r) => <DateText value={r.createdAt} mode="relative" />,
  },
];

export function ReviewQueuePage() {
  return (
    <ModuleListPage<ReviewRow>
      title="Review queue"
      description="Extracted values that need a person to confirm them against the source page before they are used."
      caption="Review queue"
      columns={columns}
      getRowId={(r) => r.id}
      storageKey="review"
      searchPlaceholder="Filter by document or field"
      defaultSort={{ columnId: 'confidence', direction: 'asc' }}
      statusOptions={[
        { value: 'pending_review', label: 'Needs review' },
        { value: 'in_review', label: 'In review' },
      ]}
      empty={{
        icon: IconChecklist,
        title: 'Nothing to review',
        description:
          'Low-confidence values from new contracts and invoices land here, lowest confidence first, with the source passage highlighted.',
      }}
    />
  );
}
