import {
  Avatar,
  Badge,
  Button,
  Divider,
  Group,
  Popover,
  Stack,
  Text,
  UnstyledButton,
  VisuallyHidden,
} from '@mantine/core';
import { useDisclosure } from '@mantine/hooks';
import { IconChevronDown, IconLogout } from '@tabler/icons-react';

import { useAuth } from '../auth/authContext';
import { useSession } from '../auth/sessionContext';
import classes from './AppLayout.module.css';
import { departmentSummary, initials } from './userFormat';

/** Account panel: who is signed in, with which roles and departments, and sign out. */
export function UserMenu() {
  const { me } = useSession();
  const { signOut } = useAuth();
  const [opened, { toggle, close }] = useDisclosure(false);
  const primaryRole = me.roles[0] ?? 'No role';

  return (
    <Popover
      opened={opened}
      onChange={(o) => (o ? undefined : close())}
      position="bottom-end"
      width={280}
      shadow="md"
      radius="md"
      trapFocus
      returnFocus
      withinPortal
    >
      <Popover.Target>
        <UnstyledButton
          data-testid="user-menu"
          onClick={toggle}
          aria-expanded={opened}
          aria-haspopup="dialog"
          style={{ borderRadius: 'var(--mantine-radius-md)', padding: '4px 6px' }}
        >
          <Group gap="xs" wrap="nowrap">
            <Avatar color="brand" radius="xl" size={32} variant="filled" aria-hidden>
              {initials(me.displayName)}
            </Avatar>
            <Stack gap={0} className={classes.userText}>
              <Text size="sm" fw={600} lh={1.3}>
                {me.displayName}
              </Text>
              <Text size="xs" c="dimmed" lh={1.3}>
                {primaryRole} · {departmentSummary(me)}
              </Text>
            </Stack>
            <VisuallyHidden>Account menu</VisuallyHidden>
            <IconChevronDown size={14} aria-hidden />
          </Group>
        </UnstyledButton>
      </Popover.Target>
      <Popover.Dropdown p={0} aria-label="Account">
        <Stack gap={6} p="sm">
          <div>
            <Text size="sm" fw={600}>
              {me.displayName}
            </Text>
            <Text size="xs" c="dimmed">
              {me.email}
            </Text>
          </div>
          <Group gap={6}>
            {me.roles.map((role) => (
              <Badge key={role} color="brand" variant="light" tt="none" data-testid="user-role">
                {role}
              </Badge>
            ))}
          </Group>
          <Text size="xs" c="dimmed" data-testid="user-departments">
            {departmentSummary(me)}
          </Text>
        </Stack>
        <Divider />
        <Stack p={6}>
          <Button
            variant="subtle"
            color="gray"
            justify="flex-start"
            fullWidth
            leftSection={<IconLogout size={16} aria-hidden />}
            onClick={() => {
              close();
              void signOut();
            }}
            styles={{ label: { color: 'var(--mantine-color-text)' } }}
          >
            Sign out
          </Button>
        </Stack>
      </Popover.Dropdown>
    </Popover>
  );
}
