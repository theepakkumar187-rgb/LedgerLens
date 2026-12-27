import { Button, Center, Loader, Stack, Text } from '@mantine/core';
import { IconAlertTriangle } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { StatusPage } from '../errors/StatusPage';
import { useAuth } from './authContext';

/** Redirect target of the identity provider: exchanges the code (PKCE) and returns the user. */
export function CallbackPage() {
  const { completeSignIn } = useAuth();
  const navigate = useNavigate();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    completeSignIn()
      .then((returnTo) => {
        if (active) navigate(returnTo, { replace: true });
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
    };
  }, [completeSignIn, navigate]);

  if (failed) {
    return (
      <main>
        <StatusPage
          icon={IconAlertTriangle}
          title="Sign-in could not be completed"
          message="The sign-in response was invalid or has expired. Start again from the sign-in page."
          actions={
            <Button onClick={() => navigate('/login', { replace: true })}>Back to sign in</Button>
          }
        />
      </main>
    );
  }

  return (
    <Center component="main" mih="100vh">
      <Stack align="center" gap="sm">
        <Loader aria-hidden />
        <Text size="sm" c="dimmed" role="status">
          Signing you in
        </Text>
      </Stack>
    </Center>
  );
}
