import { ROLE_PERMISSIONS } from '../test/fixtures';
import { NAV_ITEMS, visibleNavItems, visibleNavSections } from './navigation';

const labels = (permissions: string[]) => visibleNavItems(permissions).map((i) => i.label);

describe('role-based navigation', () => {
  it('shows every area to Admin, in menu order', () => {
    expect(labels(ROLE_PERMISSIONS.Admin ?? [])).toEqual([
      'Dashboard',
      'Contracts',
      'Review queue',
      'Invoices',
      'Exceptions',
      'Budget',
      'Vendors',
      'Search',
      'Chat',
      'Alerts',
      'Admin',
    ]);
  });

  it('hides Exceptions and Admin from Owner', () => {
    expect(labels(ROLE_PERMISSIONS.Owner ?? [])).toEqual([
      'Dashboard',
      'Contracts',
      'Review queue',
      'Invoices',
      'Budget',
      'Vendors',
      'Search',
      'Chat',
      'Alerts',
    ]);
  });

  it('hides only Admin from Finance', () => {
    expect(labels(ROLE_PERMISSIONS.Finance ?? [])).not.toContain('Admin');
    expect(labels(ROLE_PERMISSIONS.Finance ?? [])).toContain('Exceptions');
  });

  it('gives Viewer read-only areas', () => {
    expect(labels(ROLE_PERMISSIONS.Viewer ?? [])).toEqual([
      'Dashboard',
      'Contracts',
      'Vendors',
      'Search',
      'Chat',
    ]);
  });

  it('drops sections with no visible items', () => {
    const sections = visibleNavSections(ROLE_PERMISSIONS.Viewer ?? []).map((s) => s.label);
    expect(sections).toEqual(['Overview', 'Documents', 'Finance', 'Insights']);
  });

  it('shows nothing without permissions (deny by default)', () => {
    expect(visibleNavItems([])).toEqual([]);
  });

  it('uses unique keys, paths and resource:action permissions', () => {
    expect(new Set(NAV_ITEMS.map((i) => i.key)).size).toBe(NAV_ITEMS.length);
    expect(new Set(NAV_ITEMS.map((i) => i.path)).size).toBe(NAV_ITEMS.length);
    for (const item of NAV_ITEMS) expect(item.permission).toMatch(/^[a-z-]+:[a-z-]+$/);
  });
});
