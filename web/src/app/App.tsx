import { MantineProvider, Stack, Text, Title } from '@mantine/core';

import { cssVariablesResolver, theme } from './theme';

export function App() {
  return (
    <MantineProvider
      theme={theme}
      cssVariablesResolver={cssVariablesResolver}
      defaultColorScheme="light"
    >
      <Stack component="main" p="xl" gap="xs">
        <Title order={1}>LedgerLens</Title>
        <Text c="dimmed">Contracts and invoices, with sources.</Text>
      </Stack>
    </MantineProvider>
  );
}
