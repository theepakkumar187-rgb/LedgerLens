import {
  ActionIcon,
  Badge,
  Burger,
  Group,
  Kbd,
  TextInput,
  Tooltip,
  useComputedColorScheme,
  useMantineColorScheme,
} from '@mantine/core';
import { useHotkeys } from '@mantine/hooks';
import { IconBell, IconMoon, IconSearch, IconSun } from '@tabler/icons-react';
import { useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { config } from '../../config';
import { useSession } from '../auth/sessionContext';
import classes from './AppLayout.module.css';
import { Logo } from './Logo';
import { UserMenu } from './UserMenu';

export function HeaderBar({
  mobileOpened,
  onToggleMobile,
}: {
  mobileOpened: boolean;
  onToggleMobile: () => void;
}) {
  const { can } = useSession();
  const navigate = useNavigate();
  const searchRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState('');
  const { setColorScheme } = useMantineColorScheme();
  const scheme = useComputedColorScheme('light');

  useHotkeys([['mod+K', () => searchRef.current?.focus()]]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const q = query.trim();
    navigate(q ? `/search?${new URLSearchParams({ q }).toString()}` : '/search');
  };

  return (
    <Group h="100%" px="md" justify="space-between" wrap="nowrap" gap="md">
      <Group gap="sm" wrap="nowrap">
        <Burger
          opened={mobileOpened}
          onClick={onToggleMobile}
          hiddenFrom="sm"
          size="sm"
          aria-label={mobileOpened ? 'Close navigation' : 'Open navigation'}
        />
        <Link
          to="/"
          aria-label="LedgerLens home"
          style={{ color: 'inherit', textDecoration: 'none' }}
        >
          <Logo />
        </Link>
        {config.environment !== 'production' ? (
          <Badge
            variant="outline"
            color="gray"
            size="sm"
            className={classes.envBadge}
            visibleFrom="sm"
          >
            {config.environment}
          </Badge>
        ) : null}
      </Group>

      {can('search:use') ? (
        <form role="search" onSubmit={submit} style={{ flex: '0 1 480px' }}>
          <TextInput
            ref={searchRef}
            value={query}
            onChange={(e) => setQuery(e.currentTarget.value)}
            placeholder="Search contracts, invoices and vendors"
            aria-label="Search documents"
            leftSection={<IconSearch size={16} aria-hidden />}
            rightSection={<Kbd className={classes.searchKbd}>⌘K</Kbd>}
            rightSectionWidth={44}
            visibleFrom="sm"
          />
        </form>
      ) : (
        <span />
      )}

      <Group gap={4} wrap="nowrap">
        <Tooltip label={scheme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}>
          <ActionIcon
            size="lg"
            onClick={() => setColorScheme(scheme === 'dark' ? 'light' : 'dark')}
            aria-label={scheme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
          >
            {scheme === 'dark' ? (
              <IconSun size={18} aria-hidden />
            ) : (
              <IconMoon size={18} aria-hidden />
            )}
          </ActionIcon>
        </Tooltip>
        {can('alerts:read') ? (
          <Tooltip label="Alerts">
            <ActionIcon component={Link} to="/alerts" size="lg" aria-label="Alerts">
              <IconBell size={18} aria-hidden />
            </ActionIcon>
          </Tooltip>
        ) : null}
        <UserMenu />
      </Group>
    </Group>
  );
}
