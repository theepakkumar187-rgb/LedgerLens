// Admin queries: documents waiting for a cost approval, and the search index.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api, unwrap } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { createQueryKeys } from '../../api/queryKeys';

export type DocumentItem = components['schemas']['DocumentOut'];
export type IndexStatus = components['schemas']['IndexStatusOut'];

export const approvalKeys = createQueryKeys('approvals');
export const indexKeys = createQueryKeys('search-index');

export function useAwaitingApproval() {
  return useQuery({
    queryKey: approvalKeys.lists(),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/documents', {
          params: { query: { status: 'awaiting_approval', limit: 100 } },
          signal,
        }),
      ),
  });
}

export function useApproveCost() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { successMessage: 'Approved. The document is being read now.' },
    mutationFn: (documentId: string) =>
      unwrap(
        api.POST('/api/v1/documents/{document_id}/cost-approvals', {
          params: { path: { document_id: documentId } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: approvalKeys.all }),
  });
}

export function useIndexStatus() {
  return useQuery({
    queryKey: indexKeys.details(),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/search-index', { signal })),
  });
}

export function useRebuildIndex() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { successMessage: 'The search index job is queued.' },
    mutationFn: (mode: 'reembed' | 'rebuild') =>
      unwrap(api.POST('/api/v1/search-index/rebuilds', { body: { mode } })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: indexKeys.all }),
  });
}
