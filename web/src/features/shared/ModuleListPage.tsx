import { Button, Select, TextInput, Tooltip } from '@mantine/core';
import { IconSearch } from '@tabler/icons-react';
import { useState, type ReactNode } from 'react';

import {
  DataTable,
  PageHeader,
  useCursorPagination,
  type DataTableColumn,
  type SortState,
} from '../../components';
import type { DataTableEmpty } from '../../components/DataTable/DataTable';

export interface ModuleListPageProps<T> {
  title: string;
  description: string;
  caption: string;
  columns: DataTableColumn<T>[];
  getRowId: (row: T) => string;
  empty: DataTableEmpty;
  storageKey: string;
  statusOptions?: { value: string; label: string }[];
  searchPlaceholder: string;
  /** Primary action that the module will enable once its API exists. */
  pendingAction?: { label: string; icon: ReactNode; reason: string };
  defaultSort?: SortState;
}

/**
 * List page scaffold shared by modules whose API is not built yet: header, filters and an empty
 * DataTable wired to the same sort and pagination state the real lists will use.
 */
export function ModuleListPage<T>({
  title,
  description,
  caption,
  columns,
  getRowId,
  empty,
  storageKey,
  statusOptions,
  searchPlaceholder,
  pendingAction,
  defaultSort,
}: ModuleListPageProps<T>) {
  const [sort, setSort] = useState<SortState | null>(defaultSort ?? null);
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState<string | null>(null);
  const pages = useCursorPagination(25);
  const rows: T[] = [];

  return (
    <>
      <PageHeader
        title={title}
        description={description}
        actions={
          pendingAction ? (
            <Tooltip label={pendingAction.reason}>
              <span>
                <Button leftSection={pendingAction.icon} disabled>
                  {pendingAction.label}
                </Button>
              </span>
            </Tooltip>
          ) : null
        }
      />
      <DataTable<T>
        caption={caption}
        columns={columns}
        data={rows}
        getRowId={getRowId}
        sort={sort}
        onSortChange={(next) => {
          setSort(next);
          pages.reset();
        }}
        storageKey={storageKey}
        empty={empty}
        toolbar={
          <>
            <TextInput
              size="xs"
              w={260}
              placeholder={searchPlaceholder}
              aria-label={`Filter ${title.toLowerCase()}`}
              leftSection={<IconSearch size={14} aria-hidden />}
              value={search}
              onChange={(e) => setSearch(e.currentTarget.value)}
            />
            {statusOptions ? (
              <Select
                size="xs"
                w={180}
                placeholder="All statuses"
                aria-label="Filter by status"
                data={statusOptions}
                value={status}
                onChange={setStatus}
                clearable
              />
            ) : null}
          </>
        }
        pagination={{
          pageIndex: pages.pageIndex,
          pageSize: pages.pageSize,
          hasPreviousPage: pages.hasPrevious,
          hasNextPage: false,
          onPreviousPage: pages.previous,
          onNextPage: () => pages.next(null),
          onPageSizeChange: pages.setPageSize,
        }}
      />
    </>
  );
}
