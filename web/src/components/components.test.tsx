import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { IconFileText } from '@tabler/icons-react';
import { useState } from 'react';

import { ApiError, toProblem } from '../api/problem';
import { renderWithProviders } from '../test/render';
import { ConfidenceBadge } from './ConfidenceBadge';
import { DataTable, type DataTableColumn, type SortState } from './DataTable/DataTable';
import { formatDate, formatMoney } from './format';
import { MoneyText } from './MoneyText';
import { ProblemAlert } from './ProblemAlert';
import { StatusBadge } from './StatusBadge';

interface Row {
  id: string;
  name: string;
  amount: string;
}

const columns: DataTableColumn<Row>[] = [
  { id: 'name', header: 'Name', sortable: true, alwaysVisible: true, cell: (r) => r.name },
  { id: 'amount', header: 'Amount', sortable: true, align: 'right', cell: (r) => r.amount },
];

const rows: Row[] = [
  { id: 'a', name: 'Acme', amount: '10.00' },
  { id: 'b', name: 'Globex', amount: '20.00' },
];

function Harness({ onSort = () => {} }: { onSort?: (s: SortState) => void }) {
  const [sort, setSort] = useState<SortState | null>({ columnId: 'name', direction: 'asc' });
  const [selected, setSelected] = useState<string[]>([]);
  return (
    <DataTable<Row>
      caption="Vendors"
      columns={columns}
      data={rows}
      getRowId={(r) => r.id}
      getRowLabel={(r) => r.name}
      sort={sort}
      onSortChange={(s) => {
        setSort(s);
        onSort(s);
      }}
      selection={{ selectedIds: selected, onChange: setSelected }}
      empty={{ icon: IconFileText, title: 'Nothing here', description: 'Empty' }}
    />
  );
}

describe('DataTable', () => {
  it('exposes sort state with aria-sort and toggles direction', async () => {
    const onSort = vi.fn();
    renderWithProviders(<Harness onSort={onSort} />);
    const nameHeader = screen.getByRole('columnheader', { name: /Name/ });
    expect(nameHeader).toHaveAttribute('aria-sort', 'ascending');
    await userEvent.click(within(nameHeader).getByRole('button'));
    expect(onSort).toHaveBeenLastCalledWith({ columnId: 'name', direction: 'desc' });
    expect(nameHeader).toHaveAttribute('aria-sort', 'descending');
    await userEvent.click(
      within(screen.getByRole('columnheader', { name: /Amount/ })).getByRole('button'),
    );
    expect(onSort).toHaveBeenLastCalledWith({ columnId: 'amount', direction: 'asc' });
  });

  it('selects rows individually and all at once', async () => {
    renderWithProviders(<Harness />);
    await userEvent.click(screen.getByRole('checkbox', { name: 'Select Acme' }));
    expect(screen.getByText('1 selected')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Select all rows on this page' }));
    expect(screen.getByText('2 selected')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Clear selection' }));
    expect(screen.queryByText(/selected$/)).not.toBeInTheDocument();
  });

  it('shows the empty state and the error state', () => {
    const { rerender } = renderWithProviders(
      <DataTable<Row>
        caption="Vendors"
        columns={columns}
        data={[]}
        getRowId={(r) => r.id}
        empty={{ icon: IconFileText, title: 'No vendors yet', description: 'Vendors appear here.' }}
      />,
    );
    expect(screen.getByText('No vendors yet')).toBeInTheDocument();
    rerender(
      <DataTable<Row>
        caption="Vendors"
        columns={columns}
        data={undefined}
        getRowId={(r) => r.id}
        error={new ApiError(toProblem(503, { code: 'unavailable', requestId: 'req-9' }))}
        onRetry={() => {}}
        empty={{ icon: IconFileText, title: 'No vendors yet', description: 'Vendors appear here.' }}
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Something went wrong on our side');
    expect(screen.getByRole('alert')).toHaveTextContent('req-9');
  });
});

describe('formatting components', () => {
  it('formats money with its currency code and keeps decimal strings exact', () => {
    const plain = (s: string) => s.replace(/\u00a0/g, ' ');
    expect(plain(formatMoney('1234.5', 'EUR', { locale: 'en-US' }))).toBe('EUR 1,234.50');
    expect(plain(formatMoney('12345678901234.5678', 'USD', { locale: 'en-US' }))).toBe(
      'USD 12,345,678,901,234.57',
    );
    renderWithProviders(
      <MoneyText value={{ amount: '-50.0000', currency: 'GBP' }} highlightNegative />,
    );
    expect(screen.getByText(/GBP/)).toHaveTextContent(/-GBP\s50\.00/);
  });

  it('formats calendar dates without shifting the day', () => {
    expect(formatDate('2026-03-31', 'en-US')).toBe('Mar 31, 2026');
  });

  it('shows confidence as a percentage with its band', () => {
    renderWithProviders(<ConfidenceBadge value={0.92} />);
    expect(screen.getByLabelText('Confidence 92% High')).toBeInTheDocument();
  });

  it('labels known and unknown statuses', () => {
    renderWithProviders(
      <>
        <StatusBadge status="pending_review" />
        <StatusBadge status="awaiting_vendor" />
      </>,
    );
    expect(screen.getByText('Needs review').closest('[data-tone]')).toHaveAttribute(
      'data-tone',
      'info',
    );
    expect(screen.getByText('Awaiting vendor').closest('[data-tone]')).toHaveAttribute(
      'data-tone',
      'neutral',
    );
  });

  it('hides the retry button for problems a retry cannot fix', () => {
    renderWithProviders(
      <ProblemAlert error={new ApiError(toProblem(403, {}))} onRetry={() => {}} />,
    );
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });
});
