import { Text } from '@mantine/core';
import { IconBuildingStore } from '@tabler/icons-react';

import { MoneyText, type DataTableColumn, type Money } from '../../components';
import { ModuleListPage } from '../shared/ModuleListPage';

interface VendorRow {
  id: string;
  name: string;
  activeContracts: number;
  annualSpend: Money;
}

const columns: DataTableColumn<VendorRow>[] = [
  {
    id: 'name',
    header: 'Vendor',
    sortable: true,
    alwaysVisible: true,
    cell: (r) => (
      <Text size="sm" fw={500}>
        {r.name}
      </Text>
    ),
  },
  {
    id: 'activeContracts',
    header: 'Active contracts',
    sortable: true,
    align: 'right',
    cell: (r) => r.activeContracts,
  },
  {
    id: 'annualSpend',
    header: 'Annual spend',
    sortable: true,
    align: 'right',
    cell: (r) => <MoneyText value={r.annualSpend} />,
  },
];

export function VendorsPage() {
  return (
    <ModuleListPage<VendorRow>
      title="Vendors"
      description="Vendors with their contracts, invoices and spend across your departments."
      caption="Vendors"
      columns={columns}
      getRowId={(r) => r.id}
      storageKey="vendors"
      searchPlaceholder="Filter by vendor name"
      defaultSort={{ columnId: 'name', direction: 'asc' }}
      empty={{
        icon: IconBuildingStore,
        title: 'No vendors yet',
        description: 'Vendors are created from contracts and invoices as they are extracted.',
      }}
    />
  );
}
