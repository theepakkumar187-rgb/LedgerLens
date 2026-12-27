import { Button } from '@mantine/core';
import { IconLogout } from '@tabler/icons-react';
import { useEffect } from 'react';
import { Link } from 'react-router-dom';

import { StatusPage } from '../errors/StatusPage';

export function SignedOutPage() {
  useEffect(() => {
    document.title = 'Signed out | LedgerLens';
  }, []);
  return (
    <main style={{ minHeight: '100vh', background: 'var(--ll-app-bg)' }}>
      <StatusPage
        icon={IconLogout}
        title="You have signed out"
        message="Your LedgerLens session has ended on this device."
        actions={
          <Button component={Link} to="/login">
            Sign in again
          </Button>
        }
      />
    </main>
  );
}
