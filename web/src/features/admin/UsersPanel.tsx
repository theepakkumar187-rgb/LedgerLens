import {
  Alert,
  Badge,
  Button,
  Divider,
  Drawer,
  Group,
  Select,
  Stack,
  Table,
  Text,
  TextInput,
  Textarea,
  Title,
  Tooltip,
} from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { IconSearch, IconShieldPlus, IconUsers, IconUserShield } from '@tabler/icons-react';
import { useState } from 'react';

import { describeProblem, fieldErrorMap } from '../../api/problem';
import { useSession } from '../../app/auth/sessionContext';
import {
  ConfirmDialog,
  DataTable,
  DateText,
  ProblemAlert,
  TableSkeleton,
  type DataTableColumn,
} from '../../components';
import {
  useGrantRole,
  useGroupMappings,
  useRevokeRole,
  useUser,
  useUsers,
  type AdminUser,
  type Role,
  type RoleGrant,
} from './api';

const ROLE_OPTIONS: Role[] = ['Admin', 'Owner', 'Finance', 'Viewer'];

function grantLabel(g: { role: string; departmentName?: string | null }) {
  return g.departmentName ? `${g.role} · ${g.departmentName}` : `${g.role} · all departments`;
}

function GrantBadge({ grant }: { grant: RoleGrant }) {
  return (
    <Tooltip
      label={
        grant.source === 'local'
          ? 'Local override added in LedgerLens'
          : 'From an identity provider group'
      }
    >
      <Badge
        variant="light"
        color={grant.source === 'local' ? 'orange' : 'gray'}
        radius="sm"
        tt="none"
      >
        {grantLabel(grant)}
        {grant.source === 'local' ? ' (local)' : ''}
      </Badge>
    </Tooltip>
  );
}

/** Users mirrored from the IdP, with their roles. Admins add audited local overrides here. */
export function UsersPanel() {
  const [q, setQ] = useState('');
  const [role, setRole] = useState<Role | null>(null);
  const [debounced] = useDebouncedValue(q, 250);
  const users = useUsers({ q: debounced, role: role ?? undefined });
  const [selected, setSelected] = useState<string | null>(null);

  const columns: DataTableColumn<AdminUser>[] = [
    {
      id: 'name',
      header: 'User',
      alwaysVisible: true,
      cell: (u) => (
        <Stack gap={0}>
          <Text size="sm" fw={600}>
            {u.displayName}
          </Text>
          <Text size="xs" c="dimmed">
            {u.email}
          </Text>
        </Stack>
      ),
    },
    {
      id: 'roles',
      header: 'Roles and departments',
      cell: (u) =>
        u.grants.length === 0 ? (
          <Text size="sm" c="dimmed">
            No roles
          </Text>
        ) : (
          <Group gap={4}>
            {u.grants.map((g) => (
              <GrantBadge key={g.id} grant={g} />
            ))}
          </Group>
        ),
    },
    {
      id: 'lastLogin',
      header: 'Last sign-in',
      cell: (u) => <DateText value={u.lastLoginAt} mode="relative" fallback="Never" />,
    },
    {
      id: 'subject',
      header: 'IdP subject',
      defaultHidden: true,
      cell: (u) => (
        <Text size="xs" ff="monospace">
          {u.subject}
        </Text>
      ),
    },
  ];

  return (
    <Stack gap="lg">
      <DataTable
        caption="Users"
        storageKey="admin-users"
        columns={columns}
        data={users.data?.items}
        getRowId={(u) => u.id}
        loading={users.isPending}
        fetching={users.isFetching}
        error={users.error}
        onRetry={() => void users.refetch()}
        onRowClick={(u) => setSelected(u.id)}
        toolbar={
          <>
            <TextInput
              aria-label="Search users"
              placeholder="Search name or email"
              leftSection={<IconSearch size={16} aria-hidden />}
              value={q}
              onChange={(e) => setQ(e.currentTarget.value)}
              w={260}
            />
            <Select
              aria-label="Filter by role"
              placeholder="All roles"
              data={ROLE_OPTIONS}
              value={role}
              onChange={(v) => setRole(v as Role | null)}
              clearable
              w={160}
            />
          </>
        }
        empty={{
          icon: IconUsers,
          title: 'No users found',
          description: 'Users appear here after their first sign-in through single sign-on.',
        }}
      />
      <GroupMappingsTable />
      <UserDrawer userId={selected} onClose={() => setSelected(null)} />
    </Stack>
  );
}

function GroupMappingsTable() {
  const mappings = useGroupMappings();
  if (mappings.isPending) return <TableSkeleton rows={3} />;
  if (mappings.error) return <ProblemAlert error={mappings.error} />;
  const departments = new Map(mappings.data.departments.map((d) => [d.code, d.name]));
  return (
    <Stack gap="xs">
      <Title order={3} size="h5">
        Identity provider group mappings
      </Title>
      <Text size="sm" c="dimmed">
        Roles come from these groups at every sign-in.{' '}
        {mappings.data.allDepartmentRoles.join(' and ')} see every department. Change group
        membership in the identity provider; use a local override only for temporary cover.
      </Text>
      <Table.ScrollContainer minWidth={480}>
        <Table verticalSpacing="xs" aria-label="Identity provider group mappings">
          <Table.Thead>
            <Table.Tr>
              <Table.Th scope="col">Group</Table.Th>
              <Table.Th scope="col">Role</Table.Th>
              <Table.Th scope="col">Department</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {mappings.data.items.map((m) => (
              <Table.Tr key={m.group}>
                <Table.Td>
                  <Text size="sm" ff="monospace">
                    {m.group}
                  </Text>
                </Table.Td>
                <Table.Td>{m.role}</Table.Td>
                <Table.Td>
                  {m.departmentCode
                    ? (departments.get(m.departmentCode) ?? m.departmentCode)
                    : 'All departments'}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Stack>
  );
}

function UserDrawer({ userId, onClose }: { userId: string | null; onClose: () => void }) {
  const { me } = useSession();
  const detail = useUser(userId);
  const mappings = useGroupMappings();
  const grant = useGrantRole(userId ?? '');
  const revoke = useRevokeRole(userId ?? '');
  const [role, setRole] = useState<Role | null>(null);
  const [department, setDepartment] = useState<string | null>(null);
  const [reason, setReason] = useState('');
  const [revoking, setRevoking] = useState<RoleGrant | null>(null);
  const allDepartmentRoles = mappings.data?.allDepartmentRoles ?? ['Admin', 'Finance'];
  const needsDepartment = role !== null && !allDepartmentRoles.includes(role);
  const errors = fieldErrorMap(grant.error);
  const user = detail.data;

  const reset = () => {
    setRole(null);
    setDepartment(null);
    setReason('');
    grant.reset();
  };

  return (
    <Drawer
      opened={userId !== null}
      onClose={() => {
        reset();
        onClose();
      }}
      position="right"
      size="lg"
      title={user ? user.displayName : 'User'}
    >
      {detail.isPending ? <TableSkeleton rows={4} /> : null}
      {detail.error ? <ProblemAlert error={detail.error} /> : null}
      {user ? (
        <Stack gap="md">
          <Text size="sm" c="dimmed">
            {user.email} · signed in <DateText value={user.lastLoginAt} mode="relative" />
          </Text>
          <Stack gap="xs">
            <Title order={3} size="h5">
              Active roles
            </Title>
            {user.grants.length === 0 ? (
              <Text size="sm" c="dimmed">
                No active roles.
              </Text>
            ) : (
              user.grants.map((g) => (
                <Group key={g.id} justify="space-between" wrap="nowrap">
                  <GrantBadge grant={g} />
                  {g.source === 'local' ? (
                    <Button
                      size="compact-xs"
                      variant="subtle"
                      color="red"
                      onClick={() => setRevoking(g)}
                      aria-label={`Revoke ${grantLabel(g)}`}
                    >
                      Revoke
                    </Button>
                  ) : (
                    <Text size="xs" c="dimmed">
                      Managed in the IdP
                    </Text>
                  )}
                </Group>
              ))
            )}
          </Stack>
          <Divider />
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!role) return;
              grant.mutate(
                { role, departmentId: needsDepartment ? department : null, reason },
                { onSuccess: reset },
              );
            }}
          >
            <Stack gap="sm">
              <Group gap="xs">
                <IconShieldPlus size={18} aria-hidden />
                <Title order={3} size="h5">
                  Add a local override
                </Title>
              </Group>
              <Text size="sm" c="dimmed">
                Adds a role on top of the identity provider groups, for example cover during leave.
                The change and its reason are written to the audit log.
              </Text>
              <Group grow align="flex-start">
                <Select
                  label="Role"
                  data={ROLE_OPTIONS}
                  value={role}
                  onChange={(v) => setRole(v as Role | null)}
                  required
                  error={errors.role}
                />
                <Select
                  label="Department"
                  data={(mappings.data?.departments ?? []).map((d) => ({
                    value: d.id,
                    label: d.name,
                  }))}
                  value={needsDepartment ? department : null}
                  onChange={setDepartment}
                  disabled={!needsDepartment}
                  placeholder={needsDepartment ? 'Choose a department' : 'All departments'}
                  required={needsDepartment}
                  error={errors.departmentId}
                />
              </Group>
              <Textarea
                label="Reason"
                description="Shown in the audit log."
                value={reason}
                onChange={(e) => setReason(e.currentTarget.value)}
                minLength={3}
                maxLength={500}
                required
                autosize
                minRows={2}
                error={errors.reason}
              />
              {grant.error && Object.keys(errors).length === 0 ? (
                <Alert color="red" title={describeProblem(grant.error).title}>
                  {describeProblem(grant.error).message}
                </Alert>
              ) : null}
              <Group justify="flex-end">
                <Button
                  type="submit"
                  leftSection={<IconUserShield size={16} aria-hidden />}
                  loading={grant.isPending}
                  disabled={!role || reason.trim().length < 3 || (needsDepartment && !department)}
                >
                  Add role
                </Button>
              </Group>
            </Stack>
          </form>
          <Divider />
          <Stack gap="xs">
            <Title order={3} size="h5">
              Role history
            </Title>
            <Table.ScrollContainer minWidth={460}>
              <Table verticalSpacing={6} fz="sm" aria-label="Role history">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th scope="col">Role</Table.Th>
                    <Table.Th scope="col">Source</Table.Th>
                    <Table.Th scope="col">Granted</Table.Th>
                    <Table.Th scope="col">Revoked</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {user.history.map((h) => (
                    <Table.Tr key={h.id}>
                      <Table.Td>{grantLabel(h)}</Table.Td>
                      <Table.Td>{h.source === 'local' ? 'Local override' : 'IdP group'}</Table.Td>
                      <Table.Td>
                        <DateText value={h.grantedAt} mode="datetime" size="sm" />
                      </Table.Td>
                      <Table.Td>
                        <DateText value={h.revokedAt} mode="datetime" size="sm" fallback="Active" />
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </Stack>
        </Stack>
      ) : null}
      <ConfirmDialog
        opened={revoking !== null}
        title="Revoke local override"
        message={
          revoking
            ? `${user?.displayName ?? 'The user'} loses ${grantLabel(revoking)} from their next request. The revocation is audited.`
            : ''
        }
        confirmLabel="Revoke"
        danger
        loading={revoke.isPending}
        onCancel={() => setRevoking(null)}
        onConfirm={() => {
          if (!revoking) return;
          revoke.mutate(
            { grantId: revoking.id, reason: 'Revoked in Admin' },
            { onSettled: () => setRevoking(null) },
          );
        }}
      />
      {me.id === userId ? (
        <Text size="xs" c="dimmed" mt="md">
          You cannot remove your own Admin role.
        </Text>
      ) : null}
    </Drawer>
  );
}
