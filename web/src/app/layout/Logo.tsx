import { Group, Text } from '@mantine/core';

export function LogoMark({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden focusable="false">
      <rect width="32" height="32" rx="7" fill="var(--mantine-color-brand-8)" />
      <path d="M9 8h3v13h9v3H9z" fill="#fff" />
      <circle cx="20" cy="13" r="4.2" fill="none" stroke="#fff" strokeWidth="2.2" />
      <path d="M23 16l2.6 2.6" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" />
    </svg>
  );
}

export function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <Group gap={10} wrap="nowrap">
      <LogoMark />
      {compact ? null : (
        <Text fw={700} fz={17} style={{ letterSpacing: -0.2 }}>
          LedgerLens
        </Text>
      )}
    </Group>
  );
}
