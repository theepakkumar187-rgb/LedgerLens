import { Button } from '@mantine/core';
import { IconLock } from '@tabler/icons-react';
import { Link } from 'react-router-dom';

import { StatusPage } from './StatusPage';

/** 403. Deliberately says nothing about the resource, only that the role lacks access. */
export function ForbiddenPage() {
  return (
    <StatusPage
      code="403"
      icon={IconLock}
      title="You do not have access to this page"
      message="Your role does not include this area. If you need it for your work, ask a LedgerLens administrator to update your access."
      actions={
        <Button component={Link} to="/">
          Go to dashboard
        </Button>
      }
    />
  );
}
