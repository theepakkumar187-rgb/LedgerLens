import { Card, Tabs } from '@mantine/core';
import {
  IconCoin,
  IconDatabaseSearch,
  IconHistory,
  IconPlugConnected,
  IconRuler2,
  IconUsers,
  type Icon,
} from '@tabler/icons-react';
import type { ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';

import { EmptyState, PageHeader } from '../../components';
import { ApprovalsPanel, SearchIndexPanel } from './AdminPanels';

interface AdminTab {
  value: string;
  label: string;
  icon: Icon;
  content: ReactNode;
}

const TABS: AdminTab[] = [
  { value: 'approvals', label: 'Approvals', icon: IconCoin, content: <ApprovalsPanel /> },
  {
    value: 'search',
    label: 'Search index',
    icon: IconDatabaseSearch,
    content: <SearchIndexPanel />,
  },
  {
    value: 'users',
    label: 'Users and roles',
    icon: IconUsers,
    content: (
      <EmptyState
        icon={IconUsers}
        title="Users and roles"
        description="Users are created on first sign-in. Roles and departments come from identity provider groups. Management screens arrive in Phase 7."
      />
    ),
  },
  {
    value: 'audit',
    label: 'Audit log',
    icon: IconHistory,
    content: (
      <EmptyState
        icon={IconHistory}
        title="Audit log"
        description="Every change and every document access is recorded. The audit log viewer with filters arrives in Phase 7."
      />
    ),
  },
  {
    value: 'rules',
    label: 'Rules',
    icon: IconRuler2,
    content: (
      <EmptyState
        icon={IconRuler2}
        title="Notification and retention rules"
        description="Renewal alert rules are under Alerts. Retention periods per document type arrive in Phase 7."
      />
    ),
  },
  {
    value: 'connectors',
    label: 'Connectors',
    icon: IconPlugConnected,
    content: (
      <EmptyState
        icon={IconPlugConnected}
        title="Connectors"
        description="SharePoint, mailbox, ManageEngine and PPM connectors with their sync status. Arrives in Phase 7."
      />
    ),
  },
];

export function AdminPage() {
  const [params, setParams] = useSearchParams();
  const tab = TABS.some((t) => t.value === params.get('tab')) ? params.get('tab') : 'approvals';
  return (
    <>
      <PageHeader
        title="Admin"
        description="Cost approvals for long documents, the search index, users and roles, rules, connectors and the audit log."
      />
      <Card padding={0}>
        <Tabs
          value={tab}
          onChange={(value) => setParams(value ? { tab: value } : {}, { replace: true })}
          keepMounted={false}
        >
          <Tabs.List px="md" pt="xs">
            {TABS.map((t) => (
              <Tabs.Tab
                key={t.value}
                value={t.value}
                leftSection={<t.icon size={16} aria-hidden />}
              >
                {t.label}
              </Tabs.Tab>
            ))}
          </Tabs.List>
          {TABS.map((t) => (
            <Tabs.Panel key={t.value} value={t.value} p="md">
              {t.content}
            </Tabs.Panel>
          ))}
        </Tabs>
      </Card>
    </>
  );
}
