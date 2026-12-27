import {
  Anchor,
  Card,
  Group,
  SimpleGrid,
  Skeleton,
  Stack,
  Text,
  ThemeIcon,
  Title,
} from '@mantine/core';
import { IconArrowRight, IconCircleCheck, IconCircleX } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';

import { api, unwrap } from '../../api/client';
import { healthKeys } from '../../api/queryKeys';
import { useSession } from '../../app/auth/sessionContext';
import { departmentSummary } from '../../app/layout/userFormat';
import { visibleNavItems } from '../../app/navigation';
import { PageHeader } from '../../components';

interface Kpi {
  label: string;
  permission: string;
  hint: string;
}

const KPIS: Kpi[] = [
  {
    label: 'Active contracts',
    permission: 'contracts:read',
    hint: 'Available once contracts are uploaded',
  },
  {
    label: 'Renewals in 90 days',
    permission: 'contracts:read',
    hint: 'Notice periods are tracked per contract',
  },
  {
    label: 'Open exceptions',
    permission: 'exceptions:read',
    hint: 'Invoices that need a decision',
  },
  {
    label: 'Budget remaining',
    permission: 'budget:read',
    hint: 'After allocations, this financial year',
  },
  { label: 'Awaiting review', permission: 'review:read', hint: 'Extracted values to confirm' },
];

function greeting(now = new Date()): string {
  const hour = now.getHours();
  if (hour < 12) return 'Good morning';
  if (hour < 18) return 'Good afternoon';
  return 'Good evening';
}

function SystemStatus() {
  const ready = useQuery({
    queryKey: healthKeys.ready(),
    queryFn: ({ signal }) => unwrap(api.GET('/health/ready', { signal })),
    refetchInterval: 60_000,
    retry: false,
  });
  const ok = ready.data?.status === 'ok';
  return (
    <Card>
      <Title order={2} fz="md" mb="sm">
        System status
      </Title>
      {ready.isPending ? (
        <Skeleton height={20} width="60%" />
      ) : (
        <Group gap="xs" role="status">
          <ThemeIcon size={22} radius="xl" variant="light" color={ok ? 'green' : 'red'} aria-hidden>
            {ok ? <IconCircleCheck size={16} /> : <IconCircleX size={16} />}
          </ThemeIcon>
          <Text size="sm">{ok ? 'All services are running' : 'Some services are not ready'}</Text>
        </Group>
      )}
      {ready.data ? (
        <Stack gap={4} mt="sm">
          {Object.entries(ready.data.checks).map(([name, value]) => (
            <Group key={name} justify="space-between">
              <Text size="xs" c="dimmed" tt="capitalize">
                {name}
              </Text>
              <Text size="xs">{value}</Text>
            </Group>
          ))}
        </Stack>
      ) : null}
    </Card>
  );
}

export function DashboardPage() {
  const { me, can } = useSession();
  const firstName = me.displayName.split(' ')[0] ?? me.displayName;
  const areas = visibleNavItems(me.permissions).filter((i) => i.key !== 'dashboard');
  const kpis = KPIS.filter((k) => can(k.permission)).slice(0, 4);

  return (
    <>
      <PageHeader
        title="Dashboard"
        description={`${greeting()}, ${firstName}. You are signed in as ${me.roles.join(', ')} with access to ${
          me.allDepartments
            ? 'all departments'
            : `the ${departmentSummary(me)} department${me.departments.length > 1 ? 's' : ''}`
        }.`}
      />

      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }} spacing="md" mb="lg">
        {kpis.map((kpi) => (
          <Card key={kpi.label} padding="md">
            <Text size="xs" c="dimmed" fw={600} tt="uppercase" style={{ letterSpacing: 0.4 }}>
              {kpi.label}
            </Text>
            <Text fz={20} fw={600} mt={6} c="dimmed">
              No data yet
            </Text>
            <Text size="xs" c="dimmed" mt={2}>
              {kpi.hint}
            </Text>
          </Card>
        ))}
      </SimpleGrid>

      <SimpleGrid cols={{ base: 1, lg: 3 }} spacing="md">
        <Card style={{ gridColumn: 'span 2' }}>
          <Title order={2} fz="md" mb={4}>
            Your areas
          </Title>
          <Text size="sm" c="dimmed" mb="md">
            What your role can open. Areas appear as they are switched on for your role.
          </Text>
          <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">
            {areas.map((item) => (
              <Card
                key={item.key}
                padding="sm"
                component={Link}
                to={item.path}
                style={{ textDecoration: 'none' }}
              >
                <Group wrap="nowrap" align="flex-start" gap="sm">
                  <ThemeIcon variant="light" size={32} radius="md" aria-hidden>
                    <item.icon size={18} stroke={1.7} />
                  </ThemeIcon>
                  <div style={{ flex: 1 }}>
                    <Group justify="space-between" wrap="nowrap">
                      <Text size="sm" fw={600}>
                        {item.label}
                      </Text>
                      <IconArrowRight size={14} aria-hidden />
                    </Group>
                    <Text size="xs" c="dimmed">
                      {item.description}
                    </Text>
                  </div>
                </Group>
              </Card>
            ))}
          </SimpleGrid>
        </Card>
        <Stack gap="md">
          <SystemStatus />
          <Card>
            <Title order={2} fz="md" mb="xs">
              Need more access?
            </Title>
            <Text size="sm" c="dimmed">
              Access follows your groups in the identity provider. Ask a LedgerLens administrator to
              change your role or departments.
            </Text>
            {can('admin:access') ? (
              <Anchor component={Link} to="/admin" size="sm" mt="xs" display="inline-block">
                Open administration
              </Anchor>
            ) : null}
          </Card>
        </Stack>
      </SimpleGrid>
    </>
  );
}
