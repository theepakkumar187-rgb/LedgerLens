// Search queries over the generated client. Keys follow [module, resource, params].

import { keepPreviousData, useInfiniteQuery } from '@tanstack/react-query';

import { api, unwrap } from '../../api/client';
import type { components, operations } from '../../api/generated/schema';
import { createQueryKeys } from '../../api/queryKeys';

export type SearchHit = components['schemas']['SearchHitOut'];
export type SearchResults = components['schemas']['SearchResultsOut'];
export type HighlightBox = components['schemas']['HighlightBox'];
export type SearchParams = NonNullable<
  operations['search_documents_api_v1_search_get']['parameters']['query']
>;

export const searchKeys = createQueryKeys('search');

export const DOCUMENT_TYPE_LABELS: Record<string, string> = {
  contract: 'Contracts',
  invoice: 'Invoices',
  purchase_order: 'Purchase orders',
  other: 'Other documents',
};

export const SECTION_KIND_LABELS: Record<string, string> = {
  cover: 'Cover and parties',
  body: 'Clauses',
  definitions: 'Definitions',
  schedule: 'Schedules and exhibits',
  amendment: 'Amendments',
  signature: 'Signature pages',
};

/** Search with cursor paging ("Show more results"). Runs once the query has 2 characters. */
export function useSearch(params: Omit<SearchParams, 'cursor'>) {
  return useInfiniteQuery({
    queryKey: searchKeys.list(params),
    enabled: (params.q ?? '').trim().length >= 2,
    initialPageParam: null as string | null,
    placeholderData: keepPreviousData,
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET('/api/v1/search', {
          params: { query: { ...params, cursor: pageParam ?? undefined } },
          signal,
        }),
      ),
    getNextPageParam: (last) => last.nextCursor ?? null,
  });
}

/** Encode a highlight box for a deep link (?page=3&hl=x0,top,x1,bottom,width,height). */
export interface BoxLike {
  x0: number;
  top: number;
  x1: number;
  bottom: number;
  pageWidth?: number | null;
  pageHeight?: number | null;
}

export function highlightParam(box: BoxLike | null | undefined): string | null {
  if (!box) return null;
  return [box.x0, box.top, box.x1, box.bottom, box.pageWidth ?? 0, box.pageHeight ?? 0]
    .map((n) => Math.round(n * 10) / 10)
    .join(',');
}

/** Decode `hl` from a deep link into a viewer highlight box. */
export function parseHighlight(value: string | null) {
  if (!value) return null;
  const parts = value.split(',').map(Number);
  if (parts.length < 4 || parts.some((n) => !Number.isFinite(n))) return null;
  const [x0 = 0, top = 0, x1 = 0, bottom = 0, pageWidth = 0, pageHeight = 0] = parts;
  if (x1 <= x0 || bottom <= top) return null;
  return {
    x0,
    top,
    x1,
    bottom,
    lines: [],
    pageWidth: pageWidth || null,
    pageHeight: pageHeight || null,
  };
}

/** Where a search hit or a citation opens: the contract page, or the document viewer. */
export function documentLink(
  target: { documentId: string; contractId?: string | null },
  page: number,
  box?: BoxLike | null,
): string {
  const params = new URLSearchParams({ page: String(page) });
  const hl = highlightParam(box);
  if (hl) params.set('hl', hl);
  return target.contractId
    ? `/contracts/${target.contractId}?${params.toString()}`
    : `/search/documents/${target.documentId}?${params.toString()}`;
}
