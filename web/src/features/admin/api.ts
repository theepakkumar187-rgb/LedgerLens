// Admin queries: cost approvals, the search index, users and local role overrides, connectors,
// jobs, the audit and access logs, LLM usage and retention rules.

import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api, ifMatchHeaders, unwrap } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { createQueryKeys, jobKeys } from '../../api/queryKeys';

export type DocumentItem = components['schemas']['DocumentOut'];
export type IndexStatus = components['schemas']['IndexStatusOut'];
export type AdminUser = components['schemas']['UserOut'];
export type AdminUserDetail = components['schemas']['UserDetail'];
export type RoleGrant = components['schemas']['RoleGrantOut'];
export type GroupMappings = components['schemas']['GroupMappingList'];
export type Connector = components['schemas']['ConnectorOut'];
export type ConnectorRun = components['schemas']['ConnectorRunOut'];
export type ConnectorItem = components['schemas']['ConnectorItemOut'];
export type ExternalProject = components['schemas']['ExternalProjectOut'];
export type JobSummary = components['schemas']['JobSummaryOut'];
export type AuditEntry = components['schemas']['AuditEntryOut'];
export type AccessEntry = components['schemas']['AccessEntryOut'];
export type Usage = components['schemas']['UsageOut'];
export type RetentionRule = components['schemas']['RetentionRuleOut'];
export type RetentionRuleInput = components['schemas']['RetentionRuleIn'];
export type Role = RoleGrant['role'];

export const approvalKeys = createQueryKeys('approvals');
export const indexKeys = createQueryKeys('search-index');
export const userKeys = createQueryKeys('admin-users');
export const connectorKeys = createQueryKeys('connectors');
export const adminJobKeys = createQueryKeys('admin-jobs');
export const auditKeys = createQueryKeys('audit-log');
export const accessKeys = createQueryKeys('access-log');
export const usageKeys = createQueryKeys('llm-usage');
export const retentionKeys = createQueryKeys('retention-rules');

// --------------------------------------------------------------------------- approvals and index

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

// --------------------------------------------------------------------------- users and roles

export function useUsers(params: { q?: string; role?: Role }) {
  return useQuery({
    queryKey: userKeys.list(params),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/users', {
          params: { query: { q: params.q || undefined, role: params.role, limit: 500 } },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

export function useUser(userId: string | null) {
  return useQuery({
    queryKey: userKeys.detail(userId ?? ''),
    enabled: Boolean(userId),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/users/{user_id}', {
          params: { path: { user_id: userId ?? '' } },
          signal,
        }),
      ),
  });
}

export function useGroupMappings() {
  return useQuery({
    queryKey: [...userKeys.all, 'group-mappings'] as const,
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/group-mappings', { signal })),
    staleTime: 5 * 60_000,
  });
}

export function useGrantRole(userId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { successMessage: 'Role added. It applies from the user’s next request.' },
    mutationFn: (body: { role: Role; departmentId: string | null; reason: string }) =>
      unwrap(
        api.POST('/api/v1/users/{user_id}/role-grants', {
          params: { path: { user_id: userId } },
          body,
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: userKeys.all }),
  });
}

export function useRevokeRole(userId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { successMessage: 'Role override revoked.' },
    mutationFn: ({ grantId, reason }: { grantId: string; reason: string }) =>
      unwrap(
        api.DELETE('/api/v1/users/{user_id}/role-grants/{grant_id}', {
          params: {
            path: { user_id: userId, grant_id: grantId },
            query: { reason: reason || undefined },
          },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: userKeys.all }),
  });
}

// --------------------------------------------------------------------------- connectors

export function useConnectors() {
  return useQuery({
    queryKey: connectorKeys.lists(),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/connectors', { signal })),
    // A sync updates the status in the background; keep the page live while one runs.
    refetchInterval: (query) =>
      query.state.data?.items.some((c) => c.status === 'syncing') ? 2000 : 15_000,
  });
}

export function useConnectorRuns(connectorId: string | null) {
  return useQuery({
    queryKey: [...connectorKeys.detail(connectorId ?? ''), 'runs'] as const,
    enabled: Boolean(connectorId),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/connectors/{connector_id}/runs', {
          params: { path: { connector_id: connectorId ?? '' }, query: { limit: 20 } },
          signal,
        }),
      ),
    refetchInterval: 5000,
  });
}

export function useConnectorItems(
  connectorId: string | null,
  params: { cursor: string | null; limit: number; status?: ConnectorItem['status'] },
) {
  return useQuery({
    queryKey: [...connectorKeys.detail(connectorId ?? ''), 'items', params] as const,
    enabled: Boolean(connectorId),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/connectors/{connector_id}/items', {
          params: {
            path: { connector_id: connectorId ?? '' },
            query: {
              cursor: params.cursor ?? undefined,
              limit: params.limit,
              status: params.status,
            },
          },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

export function useUpdateConnector() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      connector,
      enabled,
      syncIntervalMinutes,
    }: {
      connector: Connector;
      enabled?: boolean;
      syncIntervalMinutes?: number;
    }) =>
      unwrap(
        api.PATCH('/api/v1/connectors/{connector_id}', {
          params: { path: { connector_id: connector.id } },
          headers: ifMatchHeaders(connector.etag),
          body: { enabled, syncIntervalMinutes },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: connectorKeys.all }),
  });
}

export function useStartSync() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { successMessage: 'Sync started. Status updates here as it runs.' },
    mutationFn: (connectorId: string) =>
      unwrap(
        api.POST('/api/v1/connectors/{connector_id}/syncs', {
          params: { path: { connector_id: connectorId } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: connectorKeys.all }),
  });
}

export function useExternalProjects() {
  return useQuery({
    queryKey: [...connectorKeys.all, 'external-projects'] as const,
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/external-projects', { signal })),
  });
}

// --------------------------------------------------------------------------- jobs

export interface JobParams {
  status?: JobSummary['status'];
  jobType?: string;
  cursor: string | null;
  limit: number;
}

export function useAdminJobs(params: JobParams) {
  return useQuery({
    queryKey: adminJobKeys.list(params),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/jobs', {
          params: {
            query: {
              status: params.status,
              jobType: params.jobType || undefined,
              cursor: params.cursor ?? undefined,
              limit: params.limit,
            },
          },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
    refetchInterval: 10_000,
  });
}

export function useRetryJob() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { successMessage: 'The job is queued again with a fresh set of attempts.' },
    mutationFn: (jobId: string) =>
      unwrap(api.POST('/api/v1/jobs/{job_id}/retries', { params: { path: { job_id: jobId } } })),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: adminJobKeys.all });
      void queryClient.invalidateQueries({ queryKey: jobKeys.all });
    },
  });
}

// --------------------------------------------------------------------------- logs

export interface LogParams {
  action?: string;
  type?: string;
  person?: string;
  entityId?: string;
  dateFrom?: string;
  dateTo?: string;
  cursor: string | null;
  limit: number;
}

export function useAuditLog(params: LogParams) {
  return useQuery({
    queryKey: auditKeys.list(params),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/audit-log', {
          params: {
            query: {
              action: params.action || undefined,
              entityType: params.type || undefined,
              actorId: params.person || undefined,
              entityId: params.entityId || undefined,
              dateFrom: params.dateFrom || undefined,
              dateTo: params.dateTo || undefined,
              cursor: params.cursor ?? undefined,
              limit: params.limit,
            },
          },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

export function useAccessLog(params: LogParams) {
  return useQuery({
    queryKey: accessKeys.list(params),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/access-log', {
          params: {
            query: {
              action: params.action || undefined,
              resourceType: params.type || undefined,
              userId: params.person || undefined,
              resourceId: params.entityId || undefined,
              dateFrom: params.dateFrom || undefined,
              dateTo: params.dateTo || undefined,
              cursor: params.cursor ?? undefined,
              limit: params.limit,
            },
          },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

export function useLogFilters(log: 'audit' | 'access') {
  return useQuery({
    queryKey: [...(log === 'audit' ? auditKeys.all : accessKeys.all), 'filters'] as const,
    queryFn: ({ signal }) =>
      unwrap(
        log === 'audit'
          ? api.GET('/api/v1/audit-log/filters', { signal })
          : api.GET('/api/v1/access-log/filters', { signal }),
      ),
    staleTime: 60_000,
  });
}

// --------------------------------------------------------------------------- LLM usage

export function useLlmUsage(days: number) {
  return useQuery({
    queryKey: usageKeys.list({ days }),
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/llm-usage', { params: { query: { days } }, signal })),
    placeholderData: keepPreviousData,
  });
}

// --------------------------------------------------------------------------- retention

export function useRetentionRules() {
  return useQuery({
    queryKey: retentionKeys.lists(),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/retention-rules', { signal })),
  });
}

export function useSaveRetentionRule() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { successMessage: 'Retention rule saved.' },
    mutationFn: ({ rule, input }: { rule: RetentionRule | null; input: RetentionRuleInput }) =>
      rule
        ? unwrap(
            api.PUT('/api/v1/retention-rules/{rule_id}', {
              params: { path: { rule_id: rule.id } },
              headers: ifMatchHeaders(rule.etag),
              body: {
                retainDays: input.retainDays,
                enabled: input.enabled ?? true,
                description: input.description ?? '',
              },
            }),
          )
        : unwrap(api.POST('/api/v1/retention-rules', { body: input })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: retentionKeys.all }),
  });
}

export function useArchiveRetentionRule() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { successMessage: 'Retention rule archived.' },
    mutationFn: (rule: RetentionRule) =>
      unwrap(
        api.DELETE('/api/v1/retention-rules/{rule_id}', {
          params: { path: { rule_id: rule.id } },
          headers: ifMatchHeaders(rule.etag),
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: retentionKeys.all }),
  });
}

export function useRunRetention() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { successMessage: 'Retention run queued. Archived documents appear in the audit log.' },
    mutationFn: () => unwrap(api.POST('/api/v1/retention-runs')),
    onSettled: () => queryClient.invalidateQueries({ queryKey: retentionKeys.all }),
  });
}
