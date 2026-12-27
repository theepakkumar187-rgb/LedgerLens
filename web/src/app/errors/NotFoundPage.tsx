import { Button } from '@mantine/core';
import { IconMapPinOff } from '@tabler/icons-react';
import { Link } from 'react-router-dom';

import { StatusPage } from './StatusPage';

export function NotFoundPage() {
  return (
    <StatusPage
      code="404"
      icon={IconMapPinOff}
      title="Page not found"
      message="The page you are looking for does not exist or has moved. Check the address, or use the navigation to find what you need."
      actions={
        <Button component={Link} to="/">
          Go to dashboard
        </Button>
      }
    />
  );
}
