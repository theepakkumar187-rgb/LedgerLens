// Budget import wizard, versions and diffs over the generated client.

import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api, ifMatchHeaders, unwrap, unwrapWithEtag } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { createQueryKeys } from '../../api/queryKeys';

export type BudgetImport = components['schemas']['BudgetImportOut'];
export type ColumnMapping = components['schemas']['ColumnMapping'];
export type Preview = components['schemas']['PreviewOut'];
export type PreviewRow = components['schemas']['PreviewRowOut'];
export type BudgetVersion = components['schemas']['BudgetVersionOut'];
export type BudgetLine = components['schemas']['BudgetLineOut'];
export type VersionDiff = components['schemas']['DiffOut'];
export type MappingInput = components['schemas']['MappingIn'];

export const budgetKeys = {
  ...createQueryKeys('budget'),
  versions: () => ['budget', 'versions'] as const,
  versionLines: (id: string, q: string) => ['budget', 'versions', id, 'lines', q] as const,
  diff: (id: string, against?: string) =>
    ['budget', 'versions', id, 'diff', against ?? ''] as const,
  templates: () => ['budget', 'templates'] as const,
};

export const FIELD_LABELS: Record<keyof ColumnMapping, string> = {
  department: 'Department',
  costCentre: 'Cost centre',
  projectCode: 'Project code',
  vendor: 'Vendor',
  description: 'Description',
  fiscalYear: 'Fiscal year',
  amount: 'Budget amount',
  currency: 'Currency',
};
export const REQUIRED_FIELDS: (keyof ColumnMapping)[] = [
  'department',
  'costCentre',
  'projectCode',
  'amount',
];

export function useBudgetVersions() {
  return useQuery({
    queryKey: budgetKeys.versions(),
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/budget-versions', { params: { query: { limit: 100 } }, signal })),
  });
}

export function useVersionLines(id: string | null, q: string) {
  return useQuery({
    queryKey: budgetKeys.versionLines(id ?? '', q),
    enabled: Boolean(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/budget-versions/{version_id}/lines', {
          params: { path: { version_id: id ?? '' }, query: { q: q || undefined, limit: 200 } },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

export function useVersionDiff(id: string | null, against?: string | null) {
  return useQuery({
    queryKey: budgetKeys.diff(id ?? '', against ?? undefined),
    enabled: Boolean(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/budget-versions/{version_id}/diff', {
          params: { path: { version_id: id ?? '' }, query: { against: against ?? undefined } },
          signal,
        }),
      ),
  });
}

export function useUploadBudget() {
  return useMutation({
    meta: { silent: true },
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append('file', file);
      return unwrapWithEtag(
        api.POST('/api/v1/budget-imports', {
          // The generated type describes the multipart fields; the body is sent as FormData.
          body: { file: file.name },
          bodySerializer: () => form,
        }),
      );
    },
  });
}

export function useSetMapping() {
  return useMutation({
    meta: { silent: true },
    mutationFn: ({ id, etag, body }: { id: string; etag: string; body: MappingInput }) =>
      unwrapWithEtag(
        api.PUT('/api/v1/budget-imports/{import_id}/mapping', {
          params: { path: { import_id: id } },
          headers: ifMatchHeaders(etag),
          body,
        }),
      ),
  });
}

export function useCommitImport() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { silent: true, successMessage: 'Budget imported as a new version.' },
    mutationFn: ({
      id,
      etag,
      skipInvalidRows,
    }: {
      id: string;
      etag: string;
      skipInvalidRows: boolean;
    }) =>
      unwrap(
        api.POST('/api/v1/budget-imports/{import_id}/commits', {
          params: { path: { import_id: id } },
          headers: ifMatchHeaders(etag),
          body: { skipInvalidRows },
        }),
      ),
    onSettled: () =>
      Promise.all(
        [['budget'], ['balances'], ['dashboard'], ['allocations']].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      ),
  });
}
