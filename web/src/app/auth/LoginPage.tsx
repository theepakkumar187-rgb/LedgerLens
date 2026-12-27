import { Alert, Button, Group, Stack, Text, ThemeIcon, Title } from '@mantine/core';
import {
  IconFileSearch,
  IconInfoCircle,
  IconLogin2,
  IconReportMoney,
  IconShieldLock,
} from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { Navigate, useSearchParams } from 'react-router-dom';

import { isMockIdentityProvider } from '../../config';
import { ProblemAlert } from '../../components/ProblemAlert';
import { networkError } from '../../api/problem';
import { Logo } from '../layout/Logo';
import classes from './AuthPages.module.css';
import { useAuth } from './authContext';
import { safeReturnTo } from './returnTo';

const FEATURES = [
  {
    icon: IconFileSearch,
    title: 'Every answer has a source',
    text: 'Key terms, clauses and answers link to the page and passage they came from.',
  },
  {
    icon: IconReportMoney,
    title: 'Contracts, invoices and budget in one place',
    text: 'Match invoices to contracts and budget lines, and see what is left to spend.',
  },
  {
    icon: IconShieldLock,
    title: 'Access by role and department',
    text: 'You only see the documents your role and department allow, everywhere.',
  },
];

export function LoginPage() {
  const { status, signIn, sessionExpired } = useAuth();
  const [params] = useSearchParams();
  const returnTo = safeReturnTo(params.get('returnTo'));
  const expired = sessionExpired || params.get('reason') === 'expired';
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    document.title = 'Sign in | LedgerLens';
  }, []);

  if (status === 'authenticated') return <Navigate to={returnTo} replace />;

  const start = async () => {
    setPending(true);
    setError(null);
    try {
      await signIn(returnTo);
    } catch (cause) {
      setPending(false);
      setError(networkError(cause));
    }
  };

  return (
    <div className={classes.page}>
      <aside className={classes.brandPanel} aria-label="About LedgerLens">
        <Group gap={10}>
          <Logo />
        </Group>
        <Stack gap="xl" maw={520}>
          <Title order={2} fz={30} lh={1.2} c="white">
            Contracts and invoices, with sources.
          </Title>
          <Stack gap="lg">
            {FEATURES.map((f) => (
              <Group key={f.title} align="flex-start" wrap="nowrap" gap="md">
                <ThemeIcon size={36} radius="md" className={classes.featureIcon} aria-hidden>
                  <f.icon size={20} stroke={1.7} />
                </ThemeIcon>
                <div>
                  <Text fw={600} c="white">
                    {f.title}
                  </Text>
                  <Text size="sm" className={classes.brandText}>
                    {f.text}
                  </Text>
                </div>
              </Group>
            ))}
          </Stack>
        </Stack>
        <Text size="xs" className={classes.brandText}>
          LedgerLens keeps an audit trail of every change and every document access.
        </Text>
      </aside>

      <main className={classes.formPanel}>
        <Stack w="100%" maw={380} gap="lg">
          <Logo />
          <div>
            <Title order={1}>Sign in</Title>
            <Text size="sm" c="dimmed" mt={4}>
              Use your organization account to continue.
            </Text>
          </div>
          {expired ? (
            <Alert
              color="yellow"
              variant="light"
              icon={<IconInfoCircle size={18} aria-hidden />}
              title="Your session has ended"
            >
              <Text size="sm">Sign in again to pick up where you left off.</Text>
            </Alert>
          ) : null}
          {error ? <ProblemAlert error={error} title="Sign-in is not available right now" /> : null}
          <Button
            size="md"
            fullWidth
            leftSection={<IconLogin2 size={18} aria-hidden />}
            onClick={() => void start()}
            loading={pending}
            disabled={status === 'loading'}
          >
            Sign in with single sign-on
          </Button>
          {isMockIdentityProvider ? (
            <Text size="xs" c="dimmed">
              Development mode: sign-in uses the local mock identity provider, where you pick one of
              the synthetic users (Admin, Owner, Finance, Viewer).
            </Text>
          ) : null}
        </Stack>
      </main>
    </div>
  );
}
