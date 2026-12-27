// TanStack Query key convention: [module, resource, params]. Mutations invalidate by prefix, for
// example queryClient.invalidateQueries({ queryKey: contractKeys.lists() }).

export function createQueryKeys<const M extends string>(module: M) {
  return {
    all: [module] as const,
    lists: () => [module, 'list'] as const,
    list: <P extends object>(params: P) => [module, 'list', params] as const,
    details: () => [module, 'detail'] as const,
    detail: (id: string) => [module, 'detail', id] as const,
  };
}

export const identityKeys = {
  all: ['identity'] as const,
  me: () => ['identity', 'me'] as const,
};

export const healthKeys = {
  ready: () => ['health', 'ready'] as const,
};

export const jobKeys = createQueryKeys('jobs');
