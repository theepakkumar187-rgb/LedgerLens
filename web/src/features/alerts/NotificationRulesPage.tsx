import {
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  Group,
  Modal,
  MultiSelect,
  Select,
  SimpleGrid,
  Stack,
  Switch,
  TagsInput,
  Text,
  TextInput,
  Title,
} from '@mantine/core';
import { IconBellPlus, IconPencil, IconTrash } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import { describeProblem, fieldErrorMap } from '../../api/problem';
import { useSession } from '../../app/auth/sessionContext';
import {
  ConfirmDialog,
  EmptyState,
  MoneyText,
  PageHeader,
  ProblemAlert,
  TableSkeleton,
} from '../../components';
import { CONTRACT_TYPE_LABELS } from '../contracts/format';
import {
  EVENT_LABELS,
  useArchiveRule,
  useRules,
  useSaveRule,
  type Rule,
  type RuleInput,
} from './api';

const CHANNEL_LABELS: Record<string, string> = { email: 'Email', teams: 'Microsoft Teams' };
const DAY_OPTIONS = ['180', '120', '90', '60', '45', '30', '14', '7', '1'];

function emptyRule(): RuleInput {
  return {
    name: '',
    enabled: true,
    eventTypes: ['renewal', 'notice_deadline'],
    contractTypes: [],
    departmentId: null,
    minValue: null,
    maxValue: null,
    valueCurrency: null,
    daysBefore: [90, 60, 30],
    channels: ['email'],
    recipients: [],
    notifyOwners: true,
  };
}

function toInput(rule: Rule): RuleInput {
  return {
    name: rule.name,
    enabled: rule.enabled,
    eventTypes: rule.eventTypes as RuleInput['eventTypes'],
    contractTypes: rule.contractTypes as RuleInput['contractTypes'],
    departmentId: rule.departmentId,
    minValue: rule.minValue ? String(Number(rule.minValue)) : null,
    maxValue: rule.maxValue ? String(Number(rule.maxValue)) : null,
    valueCurrency: rule.valueCurrency,
    daysBefore: rule.daysBefore,
    channels: rule.channels as RuleInput['channels'],
    recipients: rule.recipients,
    notifyOwners: rule.notifyOwners,
  };
}

function RuleEditor({
  opened,
  rule,
  onClose,
}: {
  opened: boolean;
  rule: Rule | null;
  onClose: () => void;
}) {
  const { me } = useSession();
  const [form, setForm] = useState<RuleInput>(emptyRule());
  const save = useSaveRule();
  useEffect(() => {
    if (opened) {
      setForm(rule ? toInput(rule) : emptyRule());
      save.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened, rule]);
  const problem = save.error ? describeProblem(save.error) : null;
  const errors = fieldErrorMap(save.error);
  const fieldError = (pointer: string) => errors[pointer.replace('/', '')];
  const set = <K extends keyof RuleInput>(key: K, value: RuleInput[K]) =>
    setForm({ ...form, [key]: value });

  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title={rule ? 'Edit notification rule' : 'New notification rule'}
      size="lg"
      styles={{ title: { fontWeight: 600 } }}
    >
      <Stack gap="md">
        <TextInput
          label="Name"
          required
          value={form.name}
          onChange={(e) => set('name', e.currentTarget.value)}
          error={fieldError('/name')}
          data-autofocus
        />
        <Checkbox.Group
          label="Alert on"
          value={form.eventTypes}
          onChange={(v) => set('eventTypes', v as RuleInput['eventTypes'])}
          error={fieldError('/eventTypes')}
        >
          <Group mt={4}>
            {Object.entries(EVENT_LABELS).map(([value, label]) => (
              <Checkbox key={value} value={value} label={label} />
            ))}
          </Group>
        </Checkbox.Group>
        <MultiSelect
          label="Days before"
          description="An alert is sent when the date is this many days away; each threshold once."
          data={Array.from(new Set([...DAY_OPTIONS, ...form.daysBefore.map(String)]))}
          value={form.daysBefore.map(String)}
          onChange={(v) =>
            set(
              'daysBefore',
              v.map(Number).sort((a, b) => b - a),
            )
          }
          searchable
          error={fieldError('/daysBefore')}
        />
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <MultiSelect
            label="Contract types"
            placeholder="Every type"
            data={Object.entries(CONTRACT_TYPE_LABELS).map(([value, label]) => ({ value, label }))}
            value={form.contractTypes}
            onChange={(v) => set('contractTypes', v as RuleInput['contractTypes'])}
            clearable
          />
          <Select
            label="Department"
            placeholder="Every department"
            data={me.departments.map((d) => ({ value: d.id, label: d.name }))}
            value={form.departmentId ?? null}
            onChange={(v) => set('departmentId', v)}
            clearable
          />
        </SimpleGrid>
        <SimpleGrid cols={{ base: 1, sm: 3 }}>
          <TextInput
            label="Annual value from"
            inputMode="decimal"
            placeholder="Any"
            value={form.minValue ?? ''}
            onChange={(e) => set('minValue', e.currentTarget.value.trim() || null)}
            error={fieldError('/minValue')}
          />
          <TextInput
            label="Annual value up to"
            inputMode="decimal"
            placeholder="Any"
            value={form.maxValue ?? ''}
            onChange={(e) => set('maxValue', e.currentTarget.value.trim() || null)}
            error={fieldError('/maxValue')}
          />
          <Select
            label="Currency of the band"
            data={['EUR', 'GBP', 'USD']}
            value={form.valueCurrency ?? null}
            onChange={(v) => set('valueCurrency', v)}
            clearable
            error={fieldError('/valueCurrency')}
          />
        </SimpleGrid>
        <Checkbox.Group
          label="Channels"
          value={form.channels}
          onChange={(v) => set('channels', v as RuleInput['channels'])}
          error={fieldError('/channels')}
        >
          <Group mt={4}>
            {Object.entries(CHANNEL_LABELS).map(([value, label]) => (
              <Checkbox key={value} value={value} label={label} />
            ))}
          </Group>
        </Checkbox.Group>
        <TagsInput
          label="Email recipients"
          description="Press Enter after each address."
          value={form.recipients}
          onChange={(v) => set('recipients', v)}
          error={fieldError('/recipients')}
        />
        <Switch
          label="Also notify the contract owners of the department"
          checked={form.notifyOwners}
          onChange={(e) => set('notifyOwners', e.currentTarget.checked)}
        />
        <Switch
          label="Rule is on"
          checked={form.enabled}
          onChange={(e) => set('enabled', e.currentTarget.checked)}
        />
        {problem && problem.fieldErrors.length === 0 ? (
          <Alert color="red" variant="light" role="alert">
            {problem.message}
          </Alert>
        ) : null}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={save.isPending}
            onClick={() => save.mutate({ rule, body: form }, { onSuccess: onClose })}
          >
            {rule ? 'Save rule' : 'Create rule'}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function RuleCard({
  rule,
  canManage,
  onEdit,
  onArchive,
}: {
  rule: Rule;
  canManage: boolean;
  onEdit: () => void;
  onArchive: () => void;
}) {
  return (
    <Card component="article" aria-labelledby={`rule-${rule.id}`}>
      <Group justify="space-between" align="flex-start" wrap="nowrap">
        <Stack gap={4} style={{ minWidth: 0 }}>
          <Group gap="xs">
            <Title order={2} fz="md" id={`rule-${rule.id}`}>
              {rule.name}
            </Title>
            <Badge variant="light" color={rule.enabled ? 'teal' : 'gray'} radius="sm">
              {rule.enabled ? 'On' : 'Off'}
            </Badge>
          </Group>
          <Text size="sm">
            {rule.eventTypes.map((e) => EVENT_LABELS[e] ?? e).join(' and ')} ·{' '}
            {rule.daysBefore.join(', ')} days before
          </Text>
          <Text size="xs" c="dimmed">
            {rule.contractTypes.length
              ? rule.contractTypes.map((t) => CONTRACT_TYPE_LABELS[t] ?? t).join(', ')
              : 'Every contract type'}{' '}
            · {rule.departmentName ?? 'Every department'}
            {rule.minValue || rule.maxValue ? (
              <>
                {' '}
                · annual value{' '}
                {rule.minValue ? (
                  <>
                    from{' '}
                    <MoneyText
                      value={{ amount: rule.minValue, currency: rule.valueCurrency ?? 'EUR' }}
                      size="xs"
                      span
                    />
                  </>
                ) : null}
                {rule.maxValue ? (
                  <>
                    {' '}
                    up to{' '}
                    <MoneyText
                      value={{ amount: rule.maxValue, currency: rule.valueCurrency ?? 'EUR' }}
                      size="xs"
                      span
                    />
                  </>
                ) : null}
              </>
            ) : null}
          </Text>
          <Text size="xs" c="dimmed">
            {rule.channels.map((c) => CHANNEL_LABELS[c] ?? c).join(' and ')} to{' '}
            {[...rule.recipients, ...(rule.notifyOwners ? ['department owners'] : [])].join(', ') ||
              'nobody'}
          </Text>
        </Stack>
        {canManage ? (
          <Group gap={6} wrap="nowrap">
            <Button
              size="compact-sm"
              variant="default"
              leftSection={<IconPencil size={14} aria-hidden />}
              onClick={onEdit}
              aria-label={`Edit ${rule.name}`}
            >
              Edit
            </Button>
            <Button
              size="compact-sm"
              variant="default"
              color="red"
              leftSection={<IconTrash size={14} aria-hidden />}
              onClick={onArchive}
              aria-label={`Archive ${rule.name}`}
            >
              Archive
            </Button>
          </Group>
        ) : null}
      </Group>
    </Card>
  );
}

/** The rules list with its editor; used by the Alerts rules page and by Admin. */
export function NotificationRulesManager({ embedded = false }: { embedded?: boolean }) {
  const { can } = useSession();
  const canManage = can('alerts:manage');
  const query = useRules();
  const archive = useArchiveRule();
  const [editing, setEditing] = useState<Rule | null>(null);
  const [creating, setCreating] = useState(false);
  const [archiving, setArchiving] = useState<Rule | null>(null);
  const rules = query.data?.items ?? [];
  const max = query.data?.maxRules ?? 25;
  const newRule = canManage ? (
    <Button
      leftSection={<IconBellPlus size={16} aria-hidden />}
      onClick={() => setCreating(true)}
      disabled={rules.length >= max}
    >
      New rule
    </Button>
  ) : null;
  const count = query.data ? (
    <Badge variant="light" color="gray" radius="sm">
      {rules.length} of {max}
    </Badge>
  ) : null;

  return (
    <>
      {embedded ? (
        <Group justify="space-between" mb="sm">
          <Group gap="xs">
            <Text size="sm" c="dimmed">
              Who hears about which renewals and notice deadlines, and when.
            </Text>
            {count}
          </Group>
          {newRule}
        </Group>
      ) : (
        <PageHeader
          title="Notification rules"
          description={`Who hears about which renewals and notice deadlines, and when. Up to ${max} rules.`}
          badge={count}
          actions={
            <>
              <Button component={Link} to="/alerts" variant="default">
                Back to alerts
              </Button>
              {newRule}
            </>
          }
        />
      )}
      {query.error ? (
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      ) : null}
      {query.isPending ? (
        <TableSkeleton rows={3} columns={2} />
      ) : rules.length === 0 ? (
        <EmptyState
          icon={IconBellPlus}
          title="No notification rules"
          description="Create a rule to be told ahead of renewals and the last day to give notice."
        />
      ) : (
        <Stack gap="sm">
          {rules.map((rule) => (
            <RuleCard
              key={rule.id}
              rule={rule}
              canManage={canManage}
              onEdit={() => setEditing(rule)}
              onArchive={() => setArchiving(rule)}
            />
          ))}
        </Stack>
      )}
      <RuleEditor
        opened={creating || Boolean(editing)}
        rule={editing}
        onClose={() => {
          setCreating(false);
          setEditing(null);
        }}
      />
      <ConfirmDialog
        opened={Boolean(archiving)}
        title="Archive rule"
        message={`"${archiving?.name ?? ''}" stops creating alerts. Existing alerts stay.`}
        confirmLabel="Archive"
        danger
        loading={archive.isPending}
        onCancel={() => setArchiving(null)}
        onConfirm={() =>
          archiving && archive.mutate(archiving, { onSettled: () => setArchiving(null) })
        }
      />
    </>
  );
}

export function NotificationRulesPage() {
  return <NotificationRulesManager />;
}
