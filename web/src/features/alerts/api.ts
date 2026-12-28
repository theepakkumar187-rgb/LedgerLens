// Alerts, notification rules and the date queues over the generated client.

import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api, ifMatchHeaders, unwrap } from '../../api/client';
import type { components, paths } from '../../api/generated/schema';
import { createQueryKeys } from '../../api/queryKeys';

export type Alert = components['schemas']['AlertOut'];
export type Rule = components['schemas']['RuleOut'];
export type RuleInput = components['schemas']['RuleIn'];
export type QueueItem = components['schemas']['QueueItemOut'];
export type AlertListParams = NonNullable<paths['/api/v1/alerts']['get']['parameters']['query']>;

export const alertKeys = {
  ...createQueryKeys('alerts'),
  rules: () => ['alerts', 'rules'] as const,
  queue: (queue: string) => ['alerts', 'queue', queue] as const,
};

export const EVENT_LABELS: Record<string, string> = {
  renewal: 'Renewal',
  notice_deadline: 'Notice deadline',
};

export function useAlerts(params: AlertListParams, enabled = true) {
  return useQuery({
    queryKey: alertKeys.list(params),
    enabled,
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/alerts', { params: { query: params }, signal })),
    placeholderData: keepPreviousData,
  });
}

export function useDateQueue(queue: 'needs-date' | 'evergreen') {
  return useQuery({
    queryKey: alertKeys.queue(queue),
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/alert-queues/{queue}', { params: { path: { queue } }, signal })),
  });
}

export function useRules() {
  return useQuery({
    queryKey: alertKeys.rules(),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/notification-rules', { signal })),
  });
}

function useInvalidateAlerts() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: alertKeys.all }),
      queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
    ]);
}

export function useAcknowledge() {
  const invalidate = useInvalidateAlerts();
  return useMutation({
    meta: { successMessage: 'Alert acknowledged.' },
    mutationFn: (alert: Alert) =>
      unwrap(
        api.POST('/api/v1/alerts/{alert_id}/acknowledgements', {
          params: { path: { alert_id: alert.id } },
          headers: ifMatchHeaders(alert.etag),
        }),
      ),
    onSettled: invalidate,
  });
}

export function useSaveRule() {
  const invalidate = useInvalidateAlerts();
  return useMutation({
    meta: { silent: true },
    mutationFn: ({ rule, body }: { rule: Rule | null; body: RuleInput }) =>
      rule
        ? unwrap(
            api.PUT('/api/v1/notification-rules/{rule_id}', {
              params: { path: { rule_id: rule.id } },
              headers: ifMatchHeaders(rule.etag),
              body,
            }),
          )
        : unwrap(api.POST('/api/v1/notification-rules', { body })),
    onSettled: invalidate,
  });
}

export function useArchiveRule() {
  const invalidate = useInvalidateAlerts();
  return useMutation({
    meta: { successMessage: 'Rule archived.' },
    mutationFn: async (rule: Rule) => {
      await unwrap(
        api.DELETE('/api/v1/notification-rules/{rule_id}', {
          params: { path: { rule_id: rule.id } },
          headers: ifMatchHeaders(rule.etag),
        }),
      );
    },
    onSettled: invalidate,
  });
}

export function useRunAlerts() {
  const invalidate = useInvalidateAlerts();
  return useMutation({
    meta: { successMessage: 'Alert check queued. New alerts appear in a few seconds.' },
    mutationFn: () => unwrap(api.POST('/api/v1/alert-runs', { body: { runDate: null } })),
    onSettled: () => {
      window.setTimeout(() => void invalidate(), 3000);
    },
  });
}
