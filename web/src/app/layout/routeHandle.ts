import { useEffect } from 'react';
import { useMatches } from 'react-router-dom';

/** Metadata on router entries: breadcrumb label and document title. */
export interface RouteHandle {
  crumb?: string;
  title?: string;
}

export interface Crumb {
  label: string;
  path: string;
}

function handleOf(match: { handle: unknown }): RouteHandle {
  return (match.handle ?? {}) as RouteHandle;
}

export function useBreadcrumbs(): Crumb[] {
  const matches = useMatches();
  const crumbs: Crumb[] = [];
  for (const match of matches) {
    const label = handleOf(match).crumb;
    if (label && crumbs.at(-1)?.label !== label) crumbs.push({ label, path: match.pathname });
  }
  return crumbs;
}

/** Sets document.title from the deepest route with a title, for screen readers and tabs. */
export function useDocumentTitle(): void {
  const matches = useMatches();
  const title = [...matches]
    .reverse()
    .map((m) => handleOf(m).title ?? handleOf(m).crumb)
    .find(Boolean);
  useEffect(() => {
    document.title = title ? `${title} | LedgerLens` : 'LedgerLens';
  }, [title]);
}
