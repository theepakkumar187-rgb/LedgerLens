// Invoice queries over the generated client.

import { keepPreviousData, useQuery } from '@tanstack/react-query';

import { api, unwrap } from '../../api/client';
import type { components, paths } from '../../api/generated/schema';
import { createQueryKeys } from '../../api/queryKeys';

export type Invoice = components['schemas']['InvoiceOut'];
export type InvoiceDetail = components['schemas']['InvoiceDetail'];
export type InvoiceListParams = NonNullable<
  paths['/api/v1/invoices']['get']['parameters']['query']
>;

export const invoiceKeys = createQueryKeys('invoices');

export const KIND_LABELS: Record<string, string> = {
  invoice: 'Invoice',
  credit_note: 'Credit note',
  quote: 'Quote',
  proforma: 'Proforma',
};

export const INVOICE_STATUS: Record<string, { label: string; status: string }> = {
  ready: { label: 'Ready', status: 'approved' },
  needs_review: { label: 'Checks failed', status: 'pending_review' },
  duplicate: { label: 'Duplicate', status: 'cancelled' },
  excluded: { label: 'Not payable', status: 'archived' },
};

export const CHECK_LABELS: Record<string, string> = {
  required_fields: 'Required fields',
  line_math: 'Quantity x unit price',
  lines_total: 'Lines add up to subtotal',
  total: 'Subtotal + tax - discount = total',
};

export function useInvoices(params: InvoiceListParams, enabled = true) {
  return useQuery({
    queryKey: invoiceKeys.list(params),
    enabled,
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/invoices', { params: { query: params }, signal })),
    placeholderData: keepPreviousData,
  });
}

export function useInvoice(id: string) {
  return useQuery({
    queryKey: invoiceKeys.detail(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/invoices/{invoice_id}', {
          params: { path: { invoice_id: id } },
          signal,
        }),
      ),
  });
}
