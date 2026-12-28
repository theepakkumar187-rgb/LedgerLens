// Vendor master queries and commands over the generated client.

import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api, ifMatchHeaders, unwrap } from '../../api/client';
import type { components, paths } from '../../api/generated/schema';
import { createQueryKeys } from '../../api/queryKeys';

export type Vendor = components['schemas']['VendorOut'];
export type VendorDetail = components['schemas']['VendorDetail'];
export type Proposal = components['schemas']['ProposalOut'];
export type VendorListParams = NonNullable<paths['/api/v1/vendors']['get']['parameters']['query']>;

const base = createQueryKeys('vendors');
export const vendorKeys = {
  ...base,
  proposals: (status: string) => ['vendors', 'proposals', status] as const,
};

export function useVendors(params: VendorListParams) {
  return useQuery({
    queryKey: vendorKeys.list(params),
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/vendors', { params: { query: params }, signal })),
    placeholderData: keepPreviousData,
  });
}

export function useVendor(id: string | null) {
  return useQuery({
    queryKey: vendorKeys.detail(id ?? ''),
    enabled: Boolean(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/vendors/{vendor_id}', {
          params: { path: { vendor_id: id ?? '' } },
          signal,
        }),
      ),
  });
}

export function useProposals(status: 'pending' | 'accepted' | 'rejected') {
  return useQuery({
    queryKey: vendorKeys.proposals(status),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/vendor-match-proposals', {
          params: { query: { status, limit: 200 } },
          signal,
        }),
      ),
  });
}

function useInvalidateVendors() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: vendorKeys.all });
}

export function useAcceptProposal() {
  const invalidate = useInvalidateVendors();
  return useMutation({
    meta: { successMessage: 'Match accepted. The name is now an alias of the vendor.' },
    mutationFn: ({ proposal, vendorId }: { proposal: Proposal; vendorId?: string | null }) =>
      unwrap(
        api.POST('/api/v1/vendor-match-proposals/{proposal_id}/acceptances', {
          params: { path: { proposal_id: proposal.id } },
          headers: ifMatchHeaders(proposal.etag),
          body: { vendorId: vendorId ?? null },
        }),
      ),
    onSettled: invalidate,
  });
}

export function useRejectProposal() {
  const invalidate = useInvalidateVendors();
  return useMutation({
    meta: { successMessage: 'Match rejected.' },
    mutationFn: (proposal: Proposal) =>
      unwrap(
        api.POST('/api/v1/vendor-match-proposals/{proposal_id}/rejections', {
          params: { path: { proposal_id: proposal.id } },
          headers: ifMatchHeaders(proposal.etag),
        }),
      ),
    onSettled: invalidate,
  });
}

export function useImportVendors() {
  const invalidate = useInvalidateVendors();
  return useMutation({
    meta: { silent: true },
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append('file', file);
      return unwrap(
        api.POST('/api/v1/vendor-imports', {
          // The generated type describes the multipart fields; the body is sent as FormData.
          body: { file: file.name },
          bodySerializer: () => form,
        }),
      );
    },
    onSettled: invalidate,
  });
}

export function useCreateVendor() {
  const invalidate = useInvalidateVendors();
  return useMutation({
    meta: { silent: true, successMessage: 'Vendor created.' },
    mutationFn: (body: { name: string; country?: string | null; aliases: string[] }) =>
      unwrap(api.POST('/api/v1/vendors', { body: { ...body, taxId: null } })),
    onSettled: invalidate,
  });
}

export function useMergeVendor() {
  const invalidate = useInvalidateVendors();
  return useMutation({
    meta: { silent: true, successMessage: 'Vendors merged.' },
    mutationFn: ({ target, sourceVendorId }: { target: VendorDetail; sourceVendorId: string }) =>
      unwrap(
        api.POST('/api/v1/vendors/{vendor_id}/merges', {
          params: { path: { vendor_id: target.id } },
          headers: ifMatchHeaders(target.etag),
          body: { sourceVendorId },
        }),
      ),
    onSettled: invalidate,
  });
}
