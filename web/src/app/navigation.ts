import {
  IconAlertTriangle,
  IconBell,
  IconBuildingStore,
  IconChecklist,
  IconFileInvoice,
  IconFileText,
  IconLayoutDashboard,
  IconMessageChatbot,
  IconReportMoney,
  IconSearch,
  IconSettings,
  type Icon,
} from '@tabler/icons-react';

export interface NavItem {
  key: string;
  label: string;
  path: string;
  icon: Icon;
  /** Backend permission (from /api/v1/me) required to see and open this area. */
  permission: string;
  description: string;
}

export interface NavSection {
  label: string;
  items: NavItem[];
}

// Keep permissions in sync with the area permissions in backend/ledgerlens/core/authz.py.
export const NAV_SECTIONS: NavSection[] = [
  {
    label: 'Overview',
    items: [
      {
        key: 'dashboard',
        label: 'Dashboard',
        path: '/',
        icon: IconLayoutDashboard,
        permission: 'dashboard:read',
        description: 'Renewals, spend and work waiting for you.',
      },
    ],
  },
  {
    label: 'Documents',
    items: [
      {
        key: 'contracts',
        label: 'Contracts',
        path: '/contracts',
        icon: IconFileText,
        permission: 'contracts:read',
        description: 'Contracts, versions, key terms and clauses with sources.',
      },
      {
        key: 'review',
        label: 'Review queue',
        path: '/review',
        icon: IconChecklist,
        permission: 'review:read',
        description: 'Extracted fields waiting for a person to confirm.',
      },
      {
        key: 'invoices',
        label: 'Invoices',
        path: '/invoices',
        icon: IconFileInvoice,
        permission: 'invoices:read',
        description: 'Invoices matched to contracts and budget lines.',
      },
      {
        key: 'exceptions',
        label: 'Exceptions',
        path: '/exceptions',
        icon: IconAlertTriangle,
        permission: 'exceptions:read',
        description: 'Invoices that do not match their contract or budget.',
      },
    ],
  },
  {
    label: 'Finance',
    items: [
      {
        key: 'budget',
        label: 'Budget',
        path: '/budget',
        icon: IconReportMoney,
        permission: 'budget:read',
        description: 'Budget lines, allocations and remaining balance.',
      },
      {
        key: 'vendors',
        label: 'Vendors',
        path: '/vendors',
        icon: IconBuildingStore,
        permission: 'vendors:read',
        description: 'Vendors with their contracts and spend.',
      },
    ],
  },
  {
    label: 'Insights',
    items: [
      {
        key: 'search',
        label: 'Search',
        path: '/search',
        icon: IconSearch,
        permission: 'search:use',
        description: 'Find text across every document you can see.',
      },
      {
        key: 'chat',
        label: 'Chat',
        path: '/chat',
        icon: IconMessageChatbot,
        permission: 'chat:use',
        description: 'Ask questions and get answers with page-cited sources.',
      },
      {
        key: 'alerts',
        label: 'Alerts',
        path: '/alerts',
        icon: IconBell,
        permission: 'alerts:read',
        description: 'Renewal, notice period and budget alerts.',
      },
    ],
  },
  {
    label: 'Administration',
    items: [
      {
        key: 'admin',
        label: 'Admin',
        path: '/admin',
        icon: IconSettings,
        permission: 'admin:access',
        description: 'Users and roles, rules, connectors and the audit log.',
      },
    ],
  },
];

export const NAV_ITEMS: NavItem[] = NAV_SECTIONS.flatMap((s) => s.items);

export function navItem(key: string): NavItem {
  const item = NAV_ITEMS.find((i) => i.key === key);
  if (!item) throw new Error(`unknown navigation item ${key}`);
  return item;
}

/** Sections and items the user may see; empty sections are dropped. */
export function visibleNavSections(permissions: Iterable<string>): NavSection[] {
  const granted = new Set(permissions);
  return NAV_SECTIONS.map((section) => ({
    ...section,
    items: section.items.filter((item) => granted.has(item.permission)),
  })).filter((section) => section.items.length > 0);
}

export function visibleNavItems(permissions: Iterable<string>): NavItem[] {
  return visibleNavSections(permissions).flatMap((s) => s.items);
}
