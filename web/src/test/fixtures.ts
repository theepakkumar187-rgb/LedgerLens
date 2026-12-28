import type { Me } from '../app/auth/sessionContext';

const WRITE = ['documents:upload', 'contracts:edit', 'alerts:acknowledge'];
const FINANCE_WRITE = [
  'vendors:manage',
  'budget:import',
  'budget:export',
  'allocations:confirm',
  'alerts:manage',
];

const BASE = [
  'me:read',
  'jobs:read',
  'dashboard:read',
  'contracts:read',
  'documents:read',
  'vendors:read',
  'search:use',
  'chat:use',
  'contracts:summarize',
];

// Mirrors backend/ledgerlens/core/authz.py (tested there by test_area_permissions_per_role).
export const ROLE_PERMISSIONS: Record<string, string[]> = {
  Admin: [
    ...BASE,
    ...WRITE,
    ...FINANCE_WRITE,
    'jobs:manage',
    'audit:read',
    'review:read',
    'invoices:read',
    'exceptions:read',
    'budget:read',
    'alerts:read',
    'admin:access',
    'documents:approve',
    'search:manage',
    'connectors:manage',
    'users:manage',
    'retention:manage',
    'usage:read',
  ],
  Owner: [...BASE, ...WRITE, 'review:read', 'invoices:read', 'budget:read', 'alerts:read'],
  Finance: [
    ...BASE,
    ...WRITE,
    ...FINANCE_WRITE,
    'review:read',
    'invoices:read',
    'exceptions:read',
    'budget:read',
    'alerts:read',
  ],
  Viewer: [...BASE],
};

export function makeMe(role: keyof typeof ROLE_PERMISSIONS, overrides: Partial<Me> = {}): Me {
  const all = role === 'Admin' || role === 'Finance';
  return {
    id: '01890000-0000-7000-8000-000000000001',
    subject: `mock|${role.toLowerCase()}`,
    email: `${role.toLowerCase()}@ledgerlens.example`,
    displayName: `${role} User`,
    roles: [role],
    departments: all
      ? []
      : [{ id: '01890000-0000-7000-8000-0000000000aa', code: 'IT', name: 'IT' }],
    allDepartments: all,
    permissions: ROLE_PERMISSIONS[role] ?? [],
    ...overrides,
  };
}
