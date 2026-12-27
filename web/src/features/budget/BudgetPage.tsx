import { Button, Card, Tooltip } from '@mantine/core';
import { IconReportMoney, IconTableImport } from '@tabler/icons-react';

import { EmptyState, PageHeader } from '../../components';

export function BudgetPage() {
  return (
    <>
      <PageHeader
        title="Budget"
        description="Budget lines by department and cost centre, what is allocated to contracts and invoices, and what remains."
        actions={
          <Tooltip label="Budget import arrives in Phase 3.">
            <span>
              <Button leftSection={<IconTableImport size={16} aria-hidden />} disabled>
                Import budget
              </Button>
            </span>
          </Tooltip>
        }
      />
      <Card>
        <EmptyState
          icon={IconReportMoney}
          title="No budget imported"
          description="Import the Finance budget workbook to see budget lines, allocations and remaining balance per department. Every allocation is kept in an append-only ledger."
        />
      </Card>
    </>
  );
}
