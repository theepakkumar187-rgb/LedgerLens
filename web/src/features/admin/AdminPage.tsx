import { Card, Tabs, Text } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import {
  IconBell,
  IconClockShield,
  IconCoin,
  IconDatabaseSearch,
  IconEye,
  IconHistory,
  IconListCheck,
  IconPlugConnected,
  IconSparkles,
  IconUsers,
  type Icon,
} from '@tabler/icons-react';
import type { ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';

import { PageHeader } from '../../components';
import { NotificationRulesManager } from '../alerts/NotificationRulesPage';
import { ApprovalsPanel, SearchIndexPanel } from './AdminPanels';
import { ConnectorsPanel } from './ConnectorsPanel';
import { JobsPanel } from './JobsPanel';
import { AccessLogPanel, AuditLogPanel } from './LogsPanel';
import { RetentionPanel } from './RetentionPanel';
import { UsagePanel } from './UsagePanel';
import { UsersPanel } from './UsersPanel';

interface AdminTab {
  value: string;
  label: string;
  icon: Icon;
  description: string;
  content: ReactNode;
}

const TABS: AdminTab[] = [
  {
    value: 'users',
    label: 'Users and roles',
    icon: IconUsers,
    description: 'Roles from identity provider groups, and audited local overrides.',
    content: <UsersPanel />,
  },
  {
    value: 'connectors',
    label: 'Connectors',
    icon: IconPlugConnected,
    description: 'Sources that bring documents and project codes in, with their sync health.',
    content: <ConnectorsPanel />,
  },
  {
    value: 'jobs',
    label: 'Jobs',
    icon: IconListCheck,
    description: 'Background work with retries; dead-lettered jobs can be retried.',
    content: <JobsPanel />,
  },
  {
    value: 'audit',
    label: 'Audit log',
    icon: IconHistory,
    description: 'Every change: who, what, when, before and after.',
    content: <AuditLogPanel />,
  },
  {
    value: 'access',
    label: 'Access log',
    icon: IconEye,
    description: 'Who opened which document, searched, or saw which chat sources.',
    content: <AccessLogPanel />,
  },
  {
    value: 'usage',
    label: 'LLM usage',
    icon: IconSparkles,
    description: 'Model calls, tokens and spend against the daily cap.',
    content: <UsagePanel />,
  },
  {
    value: 'notifications',
    label: 'Notification rules',
    icon: IconBell,
    description: 'Renewal and notice alerts by email and Teams.',
    content: <NotificationRulesManager embedded />,
  },
  {
    value: 'retention',
    label: 'Retention',
    icon: IconClockShield,
    description: 'How long each document type is kept before it is archived.',
    content: <RetentionPanel />,
  },
  {
    value: 'approvals',
    label: 'Approvals',
    icon: IconCoin,
    description: 'Very long documents wait here for a cost approval.',
    content: <ApprovalsPanel />,
  },
  {
    value: 'search',
    label: 'Search index',
    icon: IconDatabaseSearch,
    description: 'Chunks per embedding model; re-embed or rebuild.',
    content: <SearchIndexPanel />,
  },
];

export function AdminPage() {
  const [params, setParams] = useSearchParams();
  const wide = useMediaQuery('(min-width: 75em)', true);
  const current = TABS.find((t) => t.value === params.get('tab')) ?? TABS[0];
  return (
    <>
      <PageHeader
        title="Admin"
        description="Users and roles, connectors, jobs, the audit and access logs, LLM spend, rules, retention, approvals and the search index."
      />
      <Card padding={0}>
        <Tabs
          value={current?.value}
          onChange={(value) => setParams(value ? { tab: value } : {}, { replace: true })}
          keepMounted={false}
          orientation={wide ? 'vertical' : 'horizontal'}
          variant={wide ? 'pills' : 'default'}
        >
          <Tabs.List
            aria-label="Administration areas"
            {...(wide ? { p: 'sm' } : { px: 'md', pt: 'xs' })}
            miw={wide ? 220 : undefined}
            style={
              wide
                ? { borderRight: '1px solid var(--mantine-color-default-border)' }
                : { flexWrap: 'wrap' }
            }
          >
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
            <Tabs.Panel key={t.value} value={t.value} p="md" style={{ minWidth: 0, flex: 1 }}>
              <Text size="lg" fw={600} component="h2" mb={2}>
                {t.label}
              </Text>
              <Text size="sm" c="dimmed" mb="md">
                {t.description}
              </Text>
              {t.content}
            </Tabs.Panel>
          ))}
        </Tabs>
      </Card>
    </>
  );
}
