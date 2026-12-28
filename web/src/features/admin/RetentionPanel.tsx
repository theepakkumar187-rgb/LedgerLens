import {
  Alert,
  Badge,
  Button,
  Group,
  Modal,
  NumberInput,
  Select,
  Stack,
  Switch,
  Table,
  Text,
  TextInput,
  VisuallyHidden,
} from '@mantine/core';
import { IconArchive, IconClockShield, IconPlus } from '@tabler/icons-react';
import { useEffect, useState } from 'react';

import { describeProblem, fieldErrorMap } from '../../api/problem';
import { ConfirmDialog, EmptyState, ProblemAlert, TableSkeleton } from '../../components';
import {
  useArchiveRetentionRule,
  useRetentionRules,
  useRunRetention,
  useSaveRetentionRule,
  type RetentionRule,
  type RetentionRuleInput,
} from './api';

const TYPE_LABEL: Record<RetentionRule['documentType'], string> = {
  contract: 'Contracts',
  invoice: 'Invoices',
  purchase_order: 'Purchase orders',
  other: 'Other documents',
};

function keepFor(days: number): string {
  if (days % 365 === 0) return `${days / 365} year${days === 365 ? '' : 's'}`;
  if (days >= 365) return `${(days / 365).toFixed(1)} years (${days} days)`;
  return `${days} day${days === 1 ? '' : 's'}`;
}

/** How long each document type is kept. Retention archives (never deletes) and audits each. */
export function RetentionPanel() {
  const rules = useRetentionRules();
  const run = useRunRetention();
  const archive = useArchiveRetentionRule();
  const [editing, setEditing] = useState<RetentionRule | 'new' | null>(null);
  const [archiving, setArchiving] = useState<RetentionRule | null>(null);
  const [confirmRun, setConfirmRun] = useState(false);
  if (rules.isPending) return <TableSkeleton rows={3} />;
  if (rules.error) return <ProblemAlert error={rules.error} onRetry={() => void rules.refetch()} />;
  const { items, maxRules, documentTypes } = rules.data;
  const used = new Set(items.map((r) => r.documentType));
  const free = documentTypes.filter((t) => !used.has(t));
  const eligible = items.filter((r) => r.enabled).reduce((n, r) => n + r.eligibleNow, 0);

  return (
    <Stack gap="md">
      <Group justify="space-between" align="flex-start">
        <Text size="sm" c="dimmed" maw={640}>
          Documents older than their rule are archived every day: they disappear from lists, search
          and chat, but the rows and stored files are kept and every archive is in the audit log.
          Nothing is deleted. Up to {maxRules} rules, one per document type.
        </Text>
        <Group gap="xs">
          <Button
            variant="default"
            leftSection={<IconArchive size={16} aria-hidden />}
            onClick={() => setConfirmRun(true)}
          >
            Run retention now
          </Button>
          <Button
            leftSection={<IconPlus size={16} aria-hidden />}
            disabled={free.length === 0 || items.length >= maxRules}
            onClick={() => setEditing('new')}
          >
            New rule
          </Button>
        </Group>
      </Group>
      {items.length === 0 ? (
        <EmptyState
          icon={IconClockShield}
          title="No retention rules"
          description="Without rules every document is kept indefinitely."
        />
      ) : (
        <Table.ScrollContainer minWidth={720}>
          <Table verticalSpacing="sm" aria-label="Retention rules">
            <Table.Thead>
              <Table.Tr>
                <Table.Th scope="col">Document type</Table.Th>
                <Table.Th scope="col">Keep for</Table.Th>
                <Table.Th scope="col">Status</Table.Th>
                <Table.Th scope="col" ta="right">
                  Would archive now
                </Table.Th>
                <Table.Th scope="col">
                  <VisuallyHidden>Actions</VisuallyHidden>
                </Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {items.map((r) => (
                <Table.Tr key={r.id} data-testid="retention-row">
                  <Table.Td>
                    <Text size="sm" fw={600}>
                      {TYPE_LABEL[r.documentType]}
                    </Text>
                    {r.description ? (
                      <Text size="xs" c="dimmed">
                        {r.description}
                      </Text>
                    ) : null}
                  </Table.Td>
                  <Table.Td>{keepFor(r.retainDays)} after upload</Table.Td>
                  <Table.Td>
                    <Badge
                      variant="light"
                      radius="sm"
                      color={r.enabled ? 'green' : 'gray'}
                      tt="none"
                    >
                      {r.enabled ? 'Enabled' : 'Paused'}
                    </Badge>
                  </Table.Td>
                  <Table.Td ta="right">{r.eligibleNow}</Table.Td>
                  <Table.Td>
                    <Group gap={4} justify="flex-end" wrap="nowrap">
                      <Button
                        size="compact-xs"
                        variant="subtle"
                        onClick={() => setEditing(r)}
                        aria-label={`Edit the ${TYPE_LABEL[r.documentType]} rule`}
                      >
                        Edit
                      </Button>
                      <Button
                        size="compact-xs"
                        variant="subtle"
                        color="red"
                        onClick={() => setArchiving(r)}
                        aria-label={`Archive the ${TYPE_LABEL[r.documentType]} rule`}
                      >
                        Archive
                      </Button>
                    </Group>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      <RuleModal
        rule={editing === 'new' ? null : editing}
        opened={editing !== null}
        types={editing === 'new' ? free : documentTypes}
        onClose={() => setEditing(null)}
      />
      <ConfirmDialog
        opened={archiving !== null}
        title="Archive the retention rule"
        message={
          archiving
            ? `${TYPE_LABEL[archiving.documentType]} will be kept indefinitely. Documents already archived stay archived.`
            : ''
        }
        confirmLabel="Archive rule"
        danger
        loading={archive.isPending}
        onCancel={() => setArchiving(null)}
        onConfirm={() =>
          archiving && archive.mutate(archiving, { onSettled: () => setArchiving(null) })
        }
      />
      <ConfirmDialog
        opened={confirmRun}
        title="Run retention now"
        message={`${eligible} document${eligible === 1 ? '' : 's'} past an enabled rule will be archived now. Archived documents leave lists, search and chat; they are not deleted, and each one is recorded in the audit log.`}
        confirmLabel="Run retention"
        loading={run.isPending}
        onCancel={() => setConfirmRun(false)}
        onConfirm={() => run.mutate(undefined, { onSettled: () => setConfirmRun(false) })}
      />
    </Stack>
  );
}

function RuleModal({
  rule,
  opened,
  types,
  onClose,
}: {
  rule: RetentionRule | null;
  opened: boolean;
  types: RetentionRule['documentType'][];
  onClose: () => void;
}) {
  const save = useSaveRetentionRule();
  const [input, setInput] = useState<RetentionRuleInput>({
    documentType: 'contract',
    retainDays: 2555,
    enabled: true,
    description: '',
  });
  useEffect(() => {
    if (!opened) return;
    save.reset();
    setInput(
      rule
        ? {
            documentType: rule.documentType,
            retainDays: rule.retainDays,
            enabled: rule.enabled,
            description: rule.description,
          }
        : {
            documentType: types[0] ?? 'other',
            retainDays: 2555,
            enabled: true,
            description: '',
          },
    );
    // Reset only when the dialog opens for another rule.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened, rule?.id]);
  const errors = fieldErrorMap(save.error);
  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title={rule ? `Edit the ${TYPE_LABEL[rule.documentType]} rule` : 'New retention rule'}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate({ rule, input }, { onSuccess: onClose });
        }}
      >
        <Stack gap="sm">
          <Select
            label="Document type"
            data={types.map((t) => ({ value: t, label: TYPE_LABEL[t] }))}
            value={input.documentType}
            onChange={(v) =>
              v && setInput((i) => ({ ...i, documentType: v as RetentionRule['documentType'] }))
            }
            disabled={rule !== null}
            allowDeselect={false}
            required
            error={errors.documentType}
          />
          <NumberInput
            label="Keep for (days after upload)"
            description={`That is ${keepFor(input.retainDays)}.`}
            min={1}
            max={36500}
            value={input.retainDays}
            onChange={(v) => setInput((i) => ({ ...i, retainDays: Number(v) || 1 }))}
            required
            error={errors.retainDays}
          />
          <TextInput
            label="Description"
            value={input.description ?? ''}
            onChange={(e) => {
              const value = e.currentTarget.value;
              setInput((i) => ({ ...i, description: value }));
            }}
            maxLength={500}
          />
          <Switch
            label="Enabled"
            checked={input.enabled ?? true}
            onChange={(e) => {
              const checked = e.currentTarget.checked;
              setInput((i) => ({ ...i, enabled: checked }));
            }}
          />
          {save.error && Object.keys(errors).length === 0 ? (
            <Alert color="red" title={describeProblem(save.error).title}>
              {describeProblem(save.error).message}
            </Alert>
          ) : null}
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" loading={save.isPending}>
              Save rule
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
