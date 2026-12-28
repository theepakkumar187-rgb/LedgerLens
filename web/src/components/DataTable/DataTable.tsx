import {
  ActionIcon,
  Button,
  Checkbox,
  Group,
  Loader,
  Menu,
  Select,
  Skeleton,
  Table,
  Text,
  Tooltip,
  UnstyledButton,
  VisuallyHidden,
} from '@mantine/core';
import { useLocalStorage } from '@mantine/hooks';
import {
  IconArrowDown,
  IconArrowUp,
  IconArrowsSort,
  IconChevronLeft,
  IconChevronRight,
  IconColumns3,
  type Icon,
} from '@tabler/icons-react';
import { useMemo, type KeyboardEvent, type ReactNode } from 'react';

import { EmptyState } from '../EmptyState';
import { ProblemAlert } from '../ProblemAlert';
import classes from './DataTable.module.css';

export interface DataTableColumn<T> {
  id: string;
  header: string;
  cell: (row: T) => ReactNode;
  sortable?: boolean;
  align?: 'left' | 'center' | 'right';
  width?: number | string;
  /** Hidden until the user turns it on in the column menu. */
  defaultHidden?: boolean;
  /** Cannot be hidden, for example the identifying column. */
  alwaysVisible?: boolean;
}

export type SortDirection = 'asc' | 'desc';

export interface SortState {
  columnId: string;
  direction: SortDirection;
}

export interface CursorPaginationProps {
  pageIndex: number;
  pageSize: number;
  hasPreviousPage: boolean;
  hasNextPage: boolean;
  onPreviousPage: () => void;
  onNextPage: () => void;
  onPageSizeChange?: (size: number) => void;
  pageSizeOptions?: number[];
  /** Optional total from the API; cursor APIs often do not provide one. */
  totalCount?: number;
}

export interface DataTableSelection {
  selectedIds: string[];
  onChange: (ids: string[]) => void;
  /** Rendered in the selection bar, for example bulk approve. */
  actions?: (ids: string[]) => ReactNode;
}

export interface DataTableEmpty {
  icon: Icon;
  title: string;
  description: ReactNode;
  action?: ReactNode;
}

export interface DataTableProps<T> {
  /** Accessible name of the table (visually hidden caption). */
  caption: string;
  columns: DataTableColumn<T>[];
  data: T[] | undefined;
  getRowId: (row: T) => string;
  /** Human label for a row, used in selection checkbox labels. */
  getRowLabel?: (row: T) => string;
  loading?: boolean;
  /** Background refetch indicator. */
  fetching?: boolean;
  error?: unknown;
  onRetry?: () => void;
  sort?: SortState | null;
  onSortChange?: (sort: SortState) => void;
  pagination?: CursorPaginationProps;
  /** Filters and actions shown above the table. */
  toolbar?: ReactNode;
  selection?: DataTableSelection;
  empty: DataTableEmpty;
  onRowClick?: (row: T) => void;
  /** Persist column visibility in localStorage under this key. */
  storageKey?: string;
  maxHeight?: number | string;
}

function nextSort(current: SortState | null | undefined, columnId: string): SortState {
  if (current?.columnId === columnId) {
    return { columnId, direction: current.direction === 'asc' ? 'desc' : 'asc' };
  }
  return { columnId, direction: 'asc' };
}

function ariaSort(sort: SortState | null | undefined, columnId: string) {
  if (sort?.columnId !== columnId) return 'none' as const;
  return sort.direction === 'asc' ? ('ascending' as const) : ('descending' as const);
}

/**
 * Dense, accessible data table for server-driven lists: sorting, cursor pagination, filters,
 * column visibility and row selection. Sorting and paging are delegated to the caller so the API
 * stays the source of truth.
 */
export function DataTable<T>({
  caption,
  columns,
  data,
  getRowId,
  getRowLabel,
  loading = false,
  fetching = false,
  error,
  onRetry,
  sort,
  onSortChange,
  pagination,
  toolbar,
  selection,
  empty,
  onRowClick,
  storageKey,
  maxHeight,
}: DataTableProps<T>) {
  const defaultHidden = useMemo(
    () => columns.filter((c) => c.defaultHidden).map((c) => c.id),
    [columns],
  );
  const [hidden, setHidden] = useLocalStorage<string[]>({
    key: storageKey ? `ll.table.${storageKey}.hidden` : 'll.table.unsaved.hidden',
    defaultValue: defaultHidden,
    getInitialValueInEffect: false,
  });
  const visible = columns.filter((c) => c.alwaysVisible || !hidden.includes(c.id));
  const rows = data ?? [];
  const pageIds = rows.map(getRowId);
  const selected = new Set(selection?.selectedIds ?? []);
  const selectedOnPage = pageIds.filter((id) => selected.has(id));
  const allSelected = pageIds.length > 0 && selectedOnPage.length === pageIds.length;
  const someSelected = selectedOnPage.length > 0 && !allSelected;
  const colSpan = visible.length + (selection ? 1 : 0);
  const showError = error !== undefined && error !== null && !loading;

  const toggleAll = () => {
    if (!selection) return;
    const others = selection.selectedIds.filter((id) => !pageIds.includes(id));
    selection.onChange(allSelected ? others : [...others, ...pageIds]);
  };
  const toggleRow = (id: string) => {
    if (!selection) return;
    selection.onChange(
      selected.has(id)
        ? selection.selectedIds.filter((x) => x !== id)
        : [...selection.selectedIds, id],
    );
  };
  const onRowKey = (event: KeyboardEvent<HTMLTableRowElement>, row: T) => {
    if (
      onRowClick &&
      (event.key === 'Enter' || event.key === ' ') &&
      event.target === event.currentTarget
    ) {
      event.preventDefault();
      onRowClick(row);
    }
  };

  const hideable = columns.filter((c) => !c.alwaysVisible);

  return (
    <div className={classes.wrapper}>
      {(toolbar || hideable.length > 0) && (
        <Group className={classes.toolbar} justify="space-between" gap="sm" wrap="wrap">
          <Group gap="xs" wrap="wrap" style={{ flex: 1 }}>
            {toolbar}
          </Group>
          <Group gap={4}>
            {fetching && !loading ? <Loader size="xs" aria-label="Refreshing" /> : null}
            {hideable.length > 0 ? (
              <Menu closeOnItemClick={false} position="bottom-end">
                <Menu.Target>
                  <Tooltip label="Columns">
                    <ActionIcon variant="default" size="md" aria-label="Choose columns">
                      <IconColumns3 size={16} aria-hidden />
                    </ActionIcon>
                  </Tooltip>
                </Menu.Target>
                <Menu.Dropdown>
                  <Menu.Label>Visible columns</Menu.Label>
                  {hideable.map((c) => (
                    <Menu.Item key={c.id} component="div">
                      <Checkbox
                        size="xs"
                        label={c.header}
                        checked={!hidden.includes(c.id)}
                        onChange={(e) => {
                          const show = e.currentTarget.checked;
                          setHidden((h) => (show ? h.filter((x) => x !== c.id) : [...h, c.id]));
                        }}
                      />
                    </Menu.Item>
                  ))}
                </Menu.Dropdown>
              </Menu>
            ) : null}
          </Group>
        </Group>
      )}

      {selection && selection.selectedIds.length > 0 ? (
        <Group className={classes.selectionBar} justify="space-between" gap="sm">
          <Text size="sm" fw={500} aria-live="polite">
            {selection.selectedIds.length} selected
          </Text>
          <Group gap="xs">
            {selection.actions?.(selection.selectedIds)}
            <Button size="xs" variant="subtle" onClick={() => selection.onChange([])}>
              Clear selection
            </Button>
          </Group>
        </Group>
      ) : null}

      <div
        className={classes.scroll}
        style={maxHeight ? { maxHeight } : undefined}
        // A height-limited table scrolls on its own: make it reachable from the keyboard.
        {...(maxHeight ? { tabIndex: 0, role: 'region', 'aria-label': caption } : {})}
      >
        <Table
          className={classes.table}
          highlightOnHover={rows.length > 0}
          striped={false}
          aria-busy={loading || undefined}
          miw={640}
        >
          <caption>
            <VisuallyHidden>{caption}</VisuallyHidden>
          </caption>
          <Table.Thead>
            <Table.Tr>
              {selection ? (
                <Table.Th w={40}>
                  <Checkbox
                    size="xs"
                    aria-label="Select all rows on this page"
                    checked={allSelected}
                    indeterminate={someSelected}
                    onChange={toggleAll}
                    disabled={rows.length === 0}
                  />
                </Table.Th>
              ) : null}
              {visible.map((c) => {
                const canSort = c.sortable && onSortChange;
                const state = ariaSort(sort, c.id);
                const SortIcon =
                  state === 'ascending'
                    ? IconArrowUp
                    : state === 'descending'
                      ? IconArrowDown
                      : IconArrowsSort;
                return (
                  <Table.Th
                    key={c.id}
                    w={c.width}
                    ta={c.align}
                    aria-sort={canSort ? state : undefined}
                    scope="col"
                  >
                    {canSort ? (
                      <UnstyledButton
                        className={classes.sortButton}
                        onClick={() => onSortChange(nextSort(sort, c.id))}
                      >
                        {c.header}
                        <SortIcon
                          size={14}
                          aria-hidden
                          style={{ opacity: state === 'none' ? 0.5 : 1 }}
                        />
                      </UnstyledButton>
                    ) : (
                      c.header
                    )}
                  </Table.Th>
                );
              })}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {loading
              ? Array.from({ length: Math.min(pagination?.pageSize ?? 8, 10) }, (_, i) => (
                  <Table.Tr key={`skeleton-${i}`} aria-hidden>
                    {Array.from({ length: colSpan }, (_, j) => (
                      <Table.Td key={j}>
                        <Skeleton height={10} my={4} />
                      </Table.Td>
                    ))}
                  </Table.Tr>
                ))
              : null}
            {showError ? (
              <Table.Tr>
                <Table.Td colSpan={colSpan} p="md">
                  <ProblemAlert error={error} onRetry={onRetry} />
                </Table.Td>
              </Table.Tr>
            ) : null}
            {!loading && !showError && rows.length === 0 ? (
              <Table.Tr>
                <Table.Td colSpan={colSpan}>
                  <EmptyState
                    icon={empty.icon}
                    title={empty.title}
                    description={empty.description}
                    action={empty.action}
                  />
                </Table.Td>
              </Table.Tr>
            ) : null}
            {!loading && !showError
              ? rows.map((row) => {
                  const id = getRowId(row);
                  const isSelected = selected.has(id);
                  return (
                    <Table.Tr
                      key={id}
                      bg={isSelected ? 'var(--ll-nav-active-bg)' : undefined}
                      className={onRowClick ? classes.clickableRow : undefined}
                      onClick={onRowClick ? () => onRowClick(row) : undefined}
                      onKeyDown={onRowClick ? (e) => onRowKey(e, row) : undefined}
                      tabIndex={onRowClick ? 0 : undefined}
                      aria-selected={selection ? isSelected : undefined}
                    >
                      {selection ? (
                        <Table.Td onClick={(e) => e.stopPropagation()}>
                          <Checkbox
                            size="xs"
                            aria-label={`Select ${getRowLabel?.(row) ?? `row ${id}`}`}
                            checked={isSelected}
                            onChange={() => toggleRow(id)}
                          />
                        </Table.Td>
                      ) : null}
                      {visible.map((c) => (
                        <Table.Td key={c.id} ta={c.align}>
                          {c.cell(row)}
                        </Table.Td>
                      ))}
                    </Table.Tr>
                  );
                })
              : null}
          </Table.Tbody>
        </Table>
      </div>

      {pagination ? <PaginationFooter {...pagination} rowCount={rows.length} /> : null}
    </div>
  );
}

function PaginationFooter({
  pageIndex,
  pageSize,
  hasPreviousPage,
  hasNextPage,
  onPreviousPage,
  onNextPage,
  onPageSizeChange,
  pageSizeOptions = [25, 50, 100],
  totalCount,
  rowCount,
}: CursorPaginationProps & { rowCount: number }) {
  const first = rowCount === 0 ? 0 : pageIndex * pageSize + 1;
  const last = pageIndex * pageSize + rowCount;
  return (
    <Group className={classes.footer} justify="space-between" gap="sm">
      <Group gap="xs">
        {onPageSizeChange ? (
          <>
            <Text size="xs" c="dimmed" component="label" htmlFor="ll-page-size">
              Rows per page
            </Text>
            <Select
              id="ll-page-size"
              size="xs"
              w={76}
              data={pageSizeOptions.map(String)}
              value={String(pageSize)}
              onChange={(v) => v && onPageSizeChange(Number(v))}
              allowDeselect={false}
              comboboxProps={{ withinPortal: true }}
            />
          </>
        ) : null}
      </Group>
      <Group gap="xs">
        <Text size="xs" c="dimmed" aria-live="polite">
          {rowCount === 0
            ? 'No rows'
            : totalCount !== undefined
              ? `${first}-${last} of ${totalCount}`
              : `${first}-${last}`}
        </Text>
        <ActionIcon
          variant="default"
          size="md"
          aria-label="Previous page"
          disabled={!hasPreviousPage}
          onClick={onPreviousPage}
        >
          <IconChevronLeft size={16} aria-hidden />
        </ActionIcon>
        <ActionIcon
          variant="default"
          size="md"
          aria-label="Next page"
          disabled={!hasNextPage}
          onClick={onNextPage}
        >
          <IconChevronRight size={16} aria-hidden />
        </ActionIcon>
      </Group>
    </Group>
  );
}
