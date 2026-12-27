import {
  ActionIcon,
  AppShell,
  Divider,
  NavLink,
  ScrollArea,
  Stack,
  Text,
  Tooltip,
} from '@mantine/core';
import { IconLayoutSidebarLeftCollapse, IconLayoutSidebarLeftExpand } from '@tabler/icons-react';
import { matchPath, NavLink as RouterNavLink, useLocation } from 'react-router-dom';

import { useSession } from '../auth/sessionContext';
import { visibleNavSections, type NavItem } from '../navigation';
import classes from './AppLayout.module.css';

function isActive(item: NavItem, pathname: string): boolean {
  if (item.path === '/') return pathname === '/';
  return matchPath({ path: item.path, end: false }, pathname) !== null;
}

export function Sidebar({
  collapsed,
  onToggleCollapsed,
  onNavigate,
}: {
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onNavigate: () => void;
}) {
  const { me } = useSession();
  const { pathname } = useLocation();
  const sections = visibleNavSections(me.permissions);

  return (
    <>
      <AppShell.Section grow component={ScrollArea} px="sm" pb="sm">
        <nav aria-label="Main">
          {sections.map((section, index) => (
            <div key={section.label}>
              {collapsed ? (
                index > 0 ? (
                  <Divider my="sm" />
                ) : (
                  <div style={{ height: 12 }} />
                )
              ) : (
                <Text className={classes.sectionLabel} component="div" id={`nav-${section.label}`}>
                  {section.label}
                </Text>
              )}
              <ul
                style={{ listStyle: 'none', margin: 0, padding: 0 }}
                aria-labelledby={collapsed ? undefined : `nav-${section.label}`}
              >
                {section.items.map((item) => {
                  const active = isActive(item, pathname);
                  const Icon = item.icon;
                  const link = (
                    <NavLink
                      component={RouterNavLink}
                      to={item.path}
                      end={item.path === '/'}
                      onClick={onNavigate}
                      label={collapsed ? undefined : item.label}
                      aria-label={collapsed ? item.label : undefined}
                      leftSection={<Icon size={18} stroke={1.7} aria-hidden />}
                      active={active}
                      className={`${classes.navLink} ${collapsed ? classes.navLinkCollapsed : ''}`}
                      data-nav-key={item.key}
                    />
                  );
                  return (
                    <li key={item.key}>
                      {collapsed ? (
                        <Tooltip label={item.label} position="right" openDelay={0}>
                          {link}
                        </Tooltip>
                      ) : (
                        link
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>
      </AppShell.Section>
      <AppShell.Section p="sm" visibleFrom="sm" style={{ borderTop: '1px solid var(--ll-border)' }}>
        <Stack align={collapsed ? 'center' : 'flex-end'}>
          <Tooltip label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} position="right">
            <ActionIcon
              onClick={onToggleCollapsed}
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              aria-expanded={!collapsed}
              size="lg"
            >
              {collapsed ? (
                <IconLayoutSidebarLeftExpand size={18} aria-hidden />
              ) : (
                <IconLayoutSidebarLeftCollapse size={18} aria-hidden />
              )}
            </ActionIcon>
          </Tooltip>
        </Stack>
      </AppShell.Section>
    </>
  );
}
