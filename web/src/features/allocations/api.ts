// Allocation queries and commands (exceptions queue, confirm, reject, reassign, split, reverse,
// bulk confirm) and ledger balances, over the generated client.

import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api, ifMatchHeaders, unwrap } from '../../api/client';
import type { components, paths } from '../../api/generated/schema';
import { createQueryKeys } from '../../api/queryKeys';

export type Allocation = components['schemas']['AllocationOut'];
export type Candidate = components['schemas']['CandidateOut'];
export type LedgerEntry = components['schemas']['LedgerEntryOut'];
export type Balance = components['schemas']['BalanceOut'];
export type Burn = components['schemas']['BurnOut'];
export type ExceptionParams = NonNullable<
  paths['/api/v1/allocation-exceptions']['get']['parameters']['query']
>;
export type BalanceParams = NonNullable<
  paths['/api/v1/budget-balances']['get']['parameters']['query']
>;

export const allocationKeys = {
  ...createQueryKeys('allocations'),
  exceptions: (params: object) => ['allocations', 'exceptions', params] as const,
  ledger: (id: string) => ['allocations', 'detail', id, 'ledger'] as const,
  candidateLines: (id: string, q: string) => ['allocations', 'detail', id, 'lines', q] as const,
};
export const balanceKeys = {
  ...createQueryKeys('balances'),
  burn: (fiscalYear?: string) => ['balances', 'burn', fiscalYear ?? 'current'] as const,
  lineLedger: (lineKey: string) => ['balances', 'ledger', lineKey] as const,
};

export const REASON_LABELS: Record<string, string> = {
  missing_project_code: 'No project code',
  vendor_unconfirmed: 'Vendor not confirmed',
  vendor_unknown: 'Unknown vendor',
  over_budget: 'Over budget',
  low_confidence: 'Low confidence',
  invoice_needs_review: 'Invoice checks failed',
  ranking_unavailable: 'Model unavailable',
  no_candidates: 'No matching budget line',
  no_budget: 'No budget for the year',
  no_fiscal_year: 'No invoice date',
  no_amount: 'No amount',
  no_match: 'Model found no line',
  reversed: 'Reversed',
};

export function reasonLabel(code: string): string {
  return REASON_LABELS[code] ?? code.replace(/_/g, ' ');
}

export function useExceptions(params: ExceptionParams) {
  return useQuery({
    queryKey: allocationKeys.exceptions(params),
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/allocation-exceptions', { params: { query: params }, signal })),
    placeholderData: keepPreviousData,
  });
}

export function useAllocation(id: string | undefined) {
  return useQuery({
    queryKey: allocationKeys.detail(id ?? ''),
    enabled: Boolean(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/allocations/{allocation_id}', {
          params: { path: { allocation_id: id ?? '' } },
          signal,
        }),
      ),
  });
}

export function useAllocationLedger(id: string | undefined) {
  return useQuery({
    queryKey: allocationKeys.ledger(id ?? ''),
    enabled: Boolean(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/allocations/{allocation_id}/ledger-entries', {
          params: { path: { allocation_id: id ?? '' } },
          signal,
        }),
      ),
  });
}

export function useCandidateLines(id: string | undefined, q: string) {
  return useQuery({
    queryKey: allocationKeys.candidateLines(id ?? '', q),
    enabled: Boolean(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/allocations/{allocation_id}/candidate-lines', {
          params: { path: { allocation_id: id ?? '' }, query: { q: q || undefined } },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

export function useBalances(params: BalanceParams) {
  return useQuery({
    queryKey: balanceKeys.list(params),
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/budget-balances', { params: { query: params }, signal })),
    placeholderData: keepPreviousData,
  });
}

export function useBudgetBurn(fiscalYear?: string, enabled = true) {
  return useQuery({
    queryKey: balanceKeys.burn(fiscalYear),
    enabled,
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/budget-burn', {
          params: { query: { fiscalYear: fiscalYear || undefined } },
          signal,
        }),
      ),
  });
}

export function useLineLedger(lineKey: string | undefined) {
  return useQuery({
    queryKey: balanceKeys.lineLedger(lineKey ?? ''),
    enabled: Boolean(lineKey),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/budget-balances/ledger-entries', {
          params: { query: { lineKey: lineKey ?? '', limit: 100 } },
          signal,
        }),
      ),
  });
}

/** Everything that shows allocations, invoices, balances or dashboard figures. */
function useInvalidateFinance() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all(
      [['allocations'], ['balances'], ['invoices'], ['dashboard']].map((queryKey) =>
        queryClient.invalidateQueries({ queryKey }),
      ),
    );
}

export interface ConfirmInput {
  allocation: Pick<Allocation, 'id' | 'etag'>;
  budgetLineId?: string | null;
  reason?: string | null;
}

export function useConfirmAllocation() {
  const invalidate = useInvalidateFinance();
  return useMutation({
    meta: { silent: true },
    mutationFn: ({ allocation, budgetLineId, reason }: ConfirmInput) =>
      unwrap(
        api.POST('/api/v1/allocations/{allocation_id}/confirmations', {
          params: { path: { allocation_id: allocation.id } },
          headers: ifMatchHeaders(allocation.etag),
          body: { budgetLineId: budgetLineId ?? null, reason: reason?.trim() || null },
        }),
      ),
    onSettled: invalidate,
  });
}

export function useRejectAllocation() {
  const invalidate = useInvalidateFinance();
  return useMutation({
    meta: { silent: true, successMessage: 'Allocation rejected.' },
    mutationFn: ({ allocation, reason }: { allocation: Allocation; reason: string }) =>
      unwrap(
        api.POST('/api/v1/allocations/{allocation_id}/rejections', {
          params: { path: { allocation_id: allocation.id } },
          headers: ifMatchHeaders(allocation.etag),
          body: { reason },
        }),
      ),
    onSettled: invalidate,
  });
}

export function useReassignAllocation() {
  const invalidate = useInvalidateFinance();
  return useMutation({
    meta: { silent: true, successMessage: 'Allocation moved to the new budget line.' },
    mutationFn: ({
      allocation,
      budgetLineId,
      reason,
    }: {
      allocation: Allocation;
      budgetLineId: string;
      reason: string;
    }) =>
      unwrap(
        api.POST('/api/v1/allocations/{allocation_id}/reassignments', {
          params: { path: { allocation_id: allocation.id } },
          headers: ifMatchHeaders(allocation.etag),
          body: { budgetLineId, reason },
        }),
      ),
    onSettled: invalidate,
  });
}

export function useSplitAllocation() {
  const invalidate = useInvalidateFinance();
  return useMutation({
    meta: { silent: true, successMessage: 'Allocation split across budget lines.' },
    mutationFn: ({
      allocation,
      parts,
      reason,
    }: {
      allocation: Allocation;
      parts: { budgetLineId: string; amount: string }[];
      reason?: string;
    }) =>
      unwrap(
        api.POST('/api/v1/allocations/{allocation_id}/splits', {
          params: { path: { allocation_id: allocation.id } },
          headers: ifMatchHeaders(allocation.etag),
          body: { parts, reason: reason?.trim() || null },
        }),
      ),
    onSettled: invalidate,
  });
}

export function useReverseAllocation() {
  const invalidate = useInvalidateFinance();
  return useMutation({
    meta: { silent: true, successMessage: 'Postings reversed. The invoice is back in exceptions.' },
    mutationFn: ({ allocation, reason }: { allocation: Allocation; reason: string }) =>
      unwrap(
        api.POST('/api/v1/allocations/{allocation_id}/reversals', {
          params: { path: { allocation_id: allocation.id } },
          headers: ifMatchHeaders(allocation.etag),
          body: { reason },
        }),
      ),
    onSettled: invalidate,
  });
}

export function useBulkConfirm() {
  const invalidate = useInvalidateFinance();
  return useMutation({
    meta: { silent: true },
    mutationFn: (items: { allocationId: string; etag: string }[]) =>
      unwrap(api.POST('/api/v1/allocations/bulk-confirmations', { body: { items } })),
    onSettled: invalidate,
  });
}
