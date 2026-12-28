import { Button, Group, Modal, Stack, Text, Textarea } from '@mantine/core';
import { useEffect, useState, type ReactNode } from 'react';

export interface ReasonModalProps {
  opened: boolean;
  title: string;
  message: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  loading?: boolean;
  error?: string | null;
  onConfirm: (reason: string) => void;
  onCancel: () => void;
}

/** Asks for the reason a consequential finance decision needs (kept in the audit log). */
export function ReasonModal({
  opened,
  title,
  message,
  confirmLabel,
  danger,
  loading,
  error,
  onConfirm,
  onCancel,
}: ReasonModalProps) {
  const [reason, setReason] = useState('');
  useEffect(() => {
    if (opened) setReason('');
  }, [opened]);
  const trimmed = reason.trim();
  return (
    <Modal opened={opened} onClose={onCancel} title={title} styles={{ title: { fontWeight: 600 } }}>
      <Stack gap="md">
        <Text size="sm">{message}</Text>
        <Textarea
          label="Reason"
          description="Saved with the decision in the audit log."
          required
          autosize
          minRows={3}
          maxLength={1000}
          value={reason}
          error={error ?? undefined}
          onChange={(e) => setReason(e.currentTarget.value)}
          data-autofocus
        />
        <Group justify="flex-end" gap="xs">
          <Button variant="default" onClick={onCancel} disabled={loading}>
            Cancel
          </Button>
          <Button
            color={danger ? 'red' : undefined}
            onClick={() => onConfirm(trimmed)}
            disabled={!trimmed}
            loading={loading}
          >
            {confirmLabel}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
