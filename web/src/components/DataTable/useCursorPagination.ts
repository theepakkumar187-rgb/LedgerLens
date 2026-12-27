import { useCallback, useState } from 'react';

/**
 * Client state for server cursor pagination. The API returns `nextCursor`; previous pages are
 * reached by remembering the cursors already visited.
 */
export function useCursorPagination(initialPageSize = 25) {
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  const [pageSize, setPageSizeState] = useState(initialPageSize);

  const cursor = cursors[cursors.length - 1] ?? null;
  const pageIndex = cursors.length - 1;

  const next = useCallback((nextCursor: string | null | undefined) => {
    if (nextCursor) setCursors((c) => [...c, nextCursor]);
  }, []);
  const previous = useCallback(() => {
    setCursors((c) => (c.length > 1 ? c.slice(0, -1) : c));
  }, []);
  const reset = useCallback(() => setCursors([null]), []);
  const setPageSize = useCallback((size: number) => {
    setPageSizeState(size);
    setCursors([null]);
  }, []);

  return {
    cursor,
    pageIndex,
    pageSize,
    next,
    previous,
    reset,
    setPageSize,
    hasPrevious: pageIndex > 0,
  };
}
