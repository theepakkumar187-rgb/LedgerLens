// Contracts queries and mutations over the generated client. Keys follow
// [module, resource, params] so mutations can invalidate by prefix.

import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api, ifMatchHeaders, unwrap } from '../../api/client';
import type { components, operations } from '../../api/generated/schema';
import { createQueryKeys } from '../../api/queryKeys';

export type Contract = components['schemas']['ContractOut'];
export type ContractField = components['schemas']['FieldOut'];
export type FieldValue = ContractField['value'];
export type Clause = components['schemas']['ClauseOut'];
export type HistoryEntry = components['schemas']['HistoryEntryOut'];
export type ReviewItem = components['schemas']['ReviewItemOut'];
export type SourceBox = components['schemas']['SourceBoxOut'];
export type ContractListParams = NonNullable<
  operations['list_contracts_api_v1_contracts_get']['parameters']['query']
>;
export type ReviewQueueParams = NonNullable<
  operations['review_queue_api_v1_review_queue_get']['parameters']['query']
>;

const base = createQueryKeys('contracts');
export const contractKeys = {
  ...base,
  fields: (id: string) => [...base.detail(id), 'fields'] as const,
  clauses: (id: string) => [...base.detail(id), 'clauses'] as const,
  versions: (id: string) => [...base.detail(id), 'versions'] as const,
  history: (id: string) => [...base.detail(id), 'history'] as const,
  summary: (id: string) => [...base.detail(id), 'summary'] as const,
};
export const reviewKeys = createQueryKeys('review');
export const documentKeys = createQueryKeys('documents');

export function useContracts(params: ContractListParams) {
  return useQuery({
    queryKey: contractKeys.list(params),
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/contracts', { params: { query: params }, signal })),
    placeholderData: keepPreviousData,
  });
}

export function useContract(id: string) {
  return useQuery({
    queryKey: contractKeys.detail(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/contracts/{contract_id}', {
          params: { path: { contract_id: id } },
          signal,
        }),
      ),
  });
}

export function useContractFields(id: string) {
  return useQuery({
    queryKey: contractKeys.fields(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/contracts/{contract_id}/fields', {
          params: { path: { contract_id: id } },
          signal,
        }),
      ),
  });
}

export function useClauses(id: string) {
  return useQuery({
    queryKey: contractKeys.clauses(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/contracts/{contract_id}/clauses', {
          params: { path: { contract_id: id } },
          signal,
        }),
      ),
  });
}

export function useVersions(id: string) {
  return useQuery({
    queryKey: contractKeys.versions(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/contracts/{contract_id}/versions', {
          params: { path: { contract_id: id } },
          signal,
        }),
      ),
  });
}

export function useHistory(id: string) {
  return useQuery({
    queryKey: contractKeys.history(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/contracts/{contract_id}/history', {
          params: { path: { contract_id: id } },
          signal,
        }),
      ),
  });
}

export function useReviewQueue(params: ReviewQueueParams) {
  return useQuery({
    queryKey: reviewKeys.list(params),
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/review-queue', { params: { query: params }, signal })),
    placeholderData: keepPreviousData,
  });
}

export type ContractSummaryView = components['schemas']['SummaryOut'];

export function useSummary(id: string) {
  return useQuery({
    queryKey: contractKeys.summary(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/contracts/{contract_id}/summary', {
          params: { path: { contract_id: id } },
          signal,
        }),
      ),
  });
}

/** Queue a new summary; resolves with the job id (follow it with watchJob). */
export function requestSummary(id: string) {
  return unwrap(
    api.POST('/api/v1/contracts/{contract_id}/summaries', {
      params: { path: { contract_id: id } },
    }),
  );
}

/** The document PDF as bytes for the viewer (the generated client adds auth; access is logged). */
export function useDocumentPdf(documentId: string | undefined) {
  return useQuery({
    queryKey: [...documentKeys.detail(documentId ?? ''), 'pdf'] as const,
    enabled: Boolean(documentId),
    staleTime: Infinity,
    gcTime: 5 * 60_000,
    queryFn: async ({ signal }) => {
      const blob = await unwrap(
        api.GET('/api/v1/documents/{document_id}/file', {
          params: { path: { document_id: documentId ?? '' } },
          parseAs: 'blob',
          signal,
        }),
      );
      return new Uint8Array(await (blob as Blob).arrayBuffer());
    },
  });
}

export interface FieldUpdateInput {
  contractId: string;
  field: ContractField;
  value: FieldValue;
  reason?: string;
}

/** Invalidate everything that shows contract data after an edit. */
function useInvalidateContracts() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: contractKeys.all }),
      queryClient.invalidateQueries({ queryKey: reviewKeys.all }),
    ]);
}

export function useUpdateField() {
  const invalidate = useInvalidateContracts();
  return useMutation({
    meta: { silent: true },
    mutationFn: ({ contractId, field, value, reason }: FieldUpdateInput) =>
      unwrap(
        api.PATCH('/api/v1/contracts/{contract_id}/fields/{field_name}', {
          params: { path: { contract_id: contractId, field_name: field.name } },
          headers: ifMatchHeaders(field.etag),
          body: { value, reason: reason?.trim() ? reason.trim() : null },
        }),
      ),
    onSettled: invalidate,
  });
}

export function useConfirmField() {
  const invalidate = useInvalidateContracts();
  return useMutation({
    meta: { silent: true },
    mutationFn: ({ contractId, field }: { contractId: string; field: ContractField }) =>
      unwrap(
        api.POST('/api/v1/contracts/{contract_id}/fields/{field_name}/confirmations', {
          params: { path: { contract_id: contractId, field_name: field.name } },
          headers: ifMatchHeaders(field.etag),
        }),
      ),
    onSettled: invalidate,
  });
}
