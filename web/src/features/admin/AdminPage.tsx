import { Card, Tabs } from '@mantine/core';
import { IconHistory, IconPlugConnected, IconRuler2, IconUsers } from '@tabler/icons-react';

import { EmptyState, PageHeader } from '../../components';

const TABS = [
  {
    value: 'users',
    label: 'Users and roles',
    icon: IconUsers,
    title: 'Users and roles',
    description:
      'Users are created on first sign-in. Roles and departments come from identity provider groups. Management screens arrive in Phase 7.',
  },
  {
    value: 'audit',
    label: 'Audit log',
    icon: IconHistory,
    title: 'Audit log',
    description:
      'Every change and every document access is recorded. The audit log viewer with filters arrives in Phase 7.',
  },
  {
    value: 'rules',
    label: 'Rules',
    icon: IconRuler2,
    title: 'Notification and retention rules',
    description:
      'Configure renewal alerts and retention periods per document type. Arrives in Phases 3 and 7.',
  },
  {
    value: 'connectors',
    label: 'Connectors',
    icon: IconPlugConnected,
    title: 'Connectors',
    description:
      'SharePoint, mailbox, ManageEngine and PPM connectors with their sync status. Arrives in Phase 7.',
  },
];

export function AdminPage() {
  return (
    <>
      <PageHeader
        title="Admin"
        description="Users and roles, rules, connectors and the audit log."
      />
      <Card padding={0}>
        <Tabs defaultValue="users" keepMounted={false}>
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
            <Tabs.Panel key={t.value} value={t.value}>
              <EmptyState icon={t.icon} title={t.title} description={t.description} />
            </Tabs.Panel>
          ))}
        </Tabs>
      </Card>
    </>
  );
}
