import { AppShell, Progress } from '@mantine/core';
import { useDisclosure, useLocalStorage } from '@mantine/hooks';
import { Outlet, useNavigation } from 'react-router-dom';

import { SessionProvider } from '../auth/SessionProvider';
import { AppBreadcrumbs } from './AppBreadcrumbs';
import classes from './AppLayout.module.css';
import { HeaderBar } from './HeaderBar';
import { useDocumentTitle } from './routeHandle';
import { Sidebar } from './Sidebar';

const NAVBAR_WIDTH = 248;
const NAVBAR_COLLAPSED_WIDTH = 64;

function Shell() {
  const [mobileOpened, { toggle: toggleMobile, close: closeMobile }] = useDisclosure(false);
  const [collapsed, setCollapsed] = useLocalStorage({
    key: 'll.sidebar.collapsed',
    defaultValue: false,
    getInitialValueInEffect: false,
  });
  const navigation = useNavigation();
  useDocumentTitle();

  return (
    <>
      <a href="#main-content" className={classes.skipLink}>
        Skip to main content
      </a>
      {navigation.state !== 'idle' ? (
        <Progress
          value={100}
          animated
          size={2}
          radius={0}
          aria-label="Loading page"
          style={{ position: 'fixed', top: 0, left: 0, right: 0, zIndex: 1000 }}
        />
      ) : null}
      <AppShell
        header={{ height: 56 }}
        navbar={{
          width: collapsed ? NAVBAR_COLLAPSED_WIDTH : NAVBAR_WIDTH,
          breakpoint: 'sm',
          collapsed: { mobile: !mobileOpened },
        }}
        padding={0}
      >
        <AppShell.Header className={classes.header}>
          <HeaderBar mobileOpened={mobileOpened} onToggleMobile={toggleMobile} />
        </AppShell.Header>
        <AppShell.Navbar className={classes.navbar}>
          <Sidebar
            collapsed={collapsed && !mobileOpened}
            onToggleCollapsed={() => setCollapsed((c) => !c)}
            onNavigate={closeMobile}
          />
        </AppShell.Navbar>
        <AppShell.Main className={classes.main} id="main-content" tabIndex={-1}>
          <div className={classes.content}>
            <AppBreadcrumbs />
            <Outlet />
          </div>
        </AppShell.Main>
      </AppShell>
    </>
  );
}

/** Authenticated application shell: header, role-filtered sidebar, breadcrumbs and page outlet. */
export function AppLayout() {
  return (
    <SessionProvider>
      <Shell />
    </SessionProvider>
  );
}
