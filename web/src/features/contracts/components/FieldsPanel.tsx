import {
  ActionIcon,
  Alert,
  Button,
  Group,
  List,
  Paper,
  Stack,
  Text,
  Title,
  Tooltip,
  UnstyledButton,
} from '@mantine/core';
import {
  IconCheck,
  IconEye,
  IconInfoCircle,
  IconPencil,
  IconRobot,
  IconUserCheck,
  IconUserEdit,
} from '@tabler/icons-react';
import { useState } from 'react';

import { ConfidenceBadge, StatusBadge } from '../../../components';
import type { ContractField, FieldValue, SourceBox } from '../api';
import { formatFieldValue, reviewReasonLabel } from '../format';
import { FieldEditor } from './FieldEditor';
import { SourceQuote } from './SourceQuote';
import classes from './FieldsPanel.module.css';

const FIELD_GROUPS: { title: string; names: string[] }[] = [
  {
    title: 'Parties and identity',
    names: [
      'title',
      'contract_number',
      'parent_reference',
      'document_kind',
      'contract_type',
      'vendor_name',
      'customer_name',
    ],
  },
  {
    title: 'Term and renewal',
    names: [
      'effective_date',
      'end_date',
      'initial_term_months',
      'auto_renew',
      'renewal_term_months',
      'notice_period_days',
    ],
  },
  { title: 'Commercial terms', names: ['annual_value', 'payment_terms_days', 'governing_law'] },
];

export interface FieldsPanelProps {
  fields: ContractField[];
  selected: string | null;
  canEdit: boolean;
  editing: string | null;
  onEdit: (name: string | null) => void;
  onShowSource: (field: ContractField) => void;
  onSave: (field: ContractField, value: FieldValue, reason: string) => void;
  onConfirm: (field: ContractField) => void;
  saving: boolean;
  saveError: unknown;
  confirming: string | null;
  onReload: () => void;
  onOpenVersion: (contractId: string) => void;
  /** Show any quote on the document (conflicting statements of a value). */
  onShowQuote?: (page: number, bbox: SourceBox | null, label: string) => void;
}

function SourceBadge({ field }: { field: ContractField }) {
  if (field.status === 'confirmed') {
    return (
      <StatusBadge
        status="confirmed"
        size="sm"
        leftSection={<IconUserCheck size={12} aria-hidden />}
      />
    );
  }
  if (field.source === 'manual') {
    return (
      <StatusBadge
        status="edited"
        tone="info"
        label="Edited"
        size="sm"
        leftSection={<IconUserEdit size={12} aria-hidden />}
      />
    );
  }
  return (
    <Tooltip
      label={`Extracted by ${field.modelId ?? 'the model'} with ${field.promptVersion ?? 'a versioned prompt'}`}
    >
      <StatusBadge
        status="ai"
        tone="neutral"
        label="AI"
        size="sm"
        leftSection={<IconRobot size={12} aria-hidden />}
      />
    </Tooltip>
  );
}

interface ConflictCandidate {
  value: string;
  currency?: string | null;
  page?: number | null;
  quote?: string | null;
  partKind?: string;
  verified?: boolean;
  bbox?: SourceBox | null;
}

function conflictsOf(field: ContractField): ConflictCandidate[] {
  const raw = field.confidenceFactors.conflicts;
  return Array.isArray(raw) ? (raw as ConflictCandidate[]) : [];
}

/** Every statement of a value found in different parts of a long document (path C). */
function ConflictList({ field, props }: { field: ContractField; props: FieldsPanelProps }) {
  const conflicts = conflictsOf(field);
  if (conflicts.length === 0) return null;
  const resolution = field.confidenceFactors.conflictResolution;
  return (
    <Paper withBorder p="xs" mt={6} radius="sm" data-testid="field-conflicts">
      <Text size="xs" fw={600} mb={4}>
        {conflicts.length} statements in this document
        {resolution === 'amendment_prevails'
          ? '. The amendment prevails, so its value is shown.'
          : '. The first statement is shown.'}
      </Text>
      <Stack gap={6}>
        {conflicts.map((c, index) => (
          <Group key={index} justify="space-between" wrap="nowrap" align="flex-start" gap="xs">
            <Stack gap={2} style={{ minWidth: 0 }}>
              <Group gap={6}>
                <StatusBadge
                  status={c.partKind ?? 'base'}
                  tone={c.partKind === 'amendment' ? 'info' : 'neutral'}
                  label={c.partKind === 'amendment' ? 'Amendment' : 'Agreement'}
                  size="xs"
                />
                <Text size="xs" fw={600}>
                  {c.currency ? `${c.currency} ${c.value}` : c.value}
                </Text>
              </Group>
              {c.quote ? <SourceQuote quote={c.quote} page={c.page} /> : null}
            </Stack>
            {c.page && c.bbox && props.onShowQuote ? (
              <Button
                size="compact-xs"
                variant="subtle"
                aria-label={`Show statement ${index + 1} of ${field.label} on page ${c.page}`}
                onClick={() => props.onShowQuote?.(c.page ?? 1, c.bbox ?? null, field.label)}
              >
                Page {c.page}
              </Button>
            ) : null}
          </Group>
        ))}
      </Stack>
    </Paper>
  );
}

function FieldRow({ field, props }: { field: ContractField; props: FieldsPanelProps }) {
  const isEditing = props.editing === field.name;
  const hasValue = field.value !== null && field.value !== undefined;
  const needsReview = field.status === 'needs_review';
  const display = formatFieldValue(field, field.value);
  const inherited = !hasValue && field.inherited ? field.inherited : null;
  const hasSource = Boolean(field.page && field.quote && field.bbox);
  const [showProposal, setShowProposal] = useState(false);

  return (
    <div
      className={classes.row}
      data-selected={props.selected === field.name || undefined}
      data-review={needsReview || undefined}
      data-testid={`field-${field.name}`}
      id={`field-${field.name}`}
    >
      <Group justify="space-between" align="flex-start" wrap="nowrap" gap="xs">
        <Stack gap={2} style={{ minWidth: 0, flex: 1 }}>
          <Text size="xs" c="dimmed" fw={500} component="h3" m={0}>
            {field.label}
          </Text>
          {hasValue ? (
            <Text size="sm" fw={600} data-testid="field-value" style={{ overflowWrap: 'anywhere' }}>
              {display}
            </Text>
          ) : inherited ? (
            <Group gap={6} wrap="wrap">
              <Text size="sm" fw={600} data-testid="field-value">
                {formatFieldValue(field, inherited.value)}
              </Text>
              <UnstyledButton onClick={() => props.onOpenVersion(inherited.contractId)}>
                <Text size="xs" c="dimmed" td="underline">
                  from version {inherited.versionNo}
                </Text>
              </UnstyledButton>
            </Group>
          ) : (
            <Text size="sm" c="dimmed" fs="italic" data-testid="field-value">
              Not stated in this document
            </Text>
          )}
        </Stack>
        <Group gap={4} wrap="nowrap">
          {hasSource ? (
            <Tooltip label={`Show source on page ${field.page}`}>
              <ActionIcon
                variant={props.selected === field.name ? 'light' : 'subtle'}
                aria-label={`Show source of ${field.label}`}
                onClick={() => props.onShowSource(field)}
              >
                <IconEye size={16} aria-hidden />
              </ActionIcon>
            </Tooltip>
          ) : null}
          {props.canEdit ? (
            <Tooltip label={`Edit ${field.label}`}>
              <ActionIcon
                variant="subtle"
                aria-label={`Edit ${field.label}`}
                onClick={() => props.onEdit(isEditing ? null : field.name)}
              >
                <IconPencil size={16} aria-hidden />
              </ActionIcon>
            </Tooltip>
          ) : null}
        </Group>
      </Group>

      <Group gap={6} mt={6} wrap="wrap">
        {hasValue ? (
          <ConfidenceBadge
            value={field.confidence}
            explanation={
              field.source === 'manual'
                ? 'Entered by a person.'
                : 'Computed from the source quote match, value format, business rules and a second reading of the quote.'
            }
          />
        ) : null}
        {hasValue || field.source === 'manual' ? <SourceBadge field={field} /> : null}
        {needsReview ? <StatusBadge status="pending_review" size="sm" /> : null}
      </Group>

      {needsReview && field.reviewReasons.length > 0 ? (
        <List
          size="xs"
          mt={6}
          spacing={2}
          c="dimmed"
          icon={<IconInfoCircle size={12} aria-hidden />}
        >
          {field.reviewReasons.map((r) => (
            <List.Item key={r}>{reviewReasonLabel(r)}</List.Item>
          ))}
        </List>
      ) : null}

      <ConflictList field={field} props={props} />

      {hasSource ? <SourceQuote quote={field.quote ?? ''} page={field.page} /> : null}

      {needsReview && !hasValue && field.proposedValue ? (
        <Stack gap={4} mt={6}>
          <Button
            variant="subtle"
            size="compact-xs"
            onClick={() => setShowProposal((s) => !s)}
            aria-expanded={showProposal}
            w="fit-content"
          >
            {showProposal ? 'Hide' : 'Show'} what the model proposed
          </Button>
          {showProposal ? (
            <Alert variant="light" color="gray" p="xs">
              <Text size="xs">
                Proposed value: <strong>{field.proposedValue}</strong>
                {field.proposedPage ? ` (page ${field.proposedPage})` : ''}
              </Text>
              {field.proposedQuote ? (
                <Text size="xs" c="dimmed">
                  Quote that was not found: {field.proposedQuote}
                </Text>
              ) : null}
            </Alert>
          ) : null}
        </Stack>
      ) : null}

      {needsReview && hasValue && props.canEdit && !isEditing ? (
        <Group gap="xs" mt="xs">
          <Button
            size="compact-xs"
            variant="default"
            leftSection={<IconCheck size={12} aria-hidden />}
            loading={props.confirming === field.name}
            onClick={() => props.onConfirm(field)}
          >
            Confirm value
          </Button>
        </Group>
      ) : null}

      {isEditing ? (
        <Paper withBorder p="sm" mt="sm" radius="sm">
          <FieldEditor
            field={field}
            saving={props.saving}
            error={props.saveError}
            onCancel={() => props.onEdit(null)}
            onSave={(value, reason) => props.onSave(field, value, reason)}
            onReload={props.onReload}
          />
        </Paper>
      ) : null}
    </div>
  );
}

/** Extracted terms grouped by topic, each with value, confidence, source and review state. */
export function FieldsPanel(props: FieldsPanelProps) {
  const byName = new Map(props.fields.map((f) => [f.name, f]));
  const reviewCount = props.fields.filter((f) => f.status === 'needs_review').length;
  return (
    <Stack gap="md">
      {reviewCount > 0 ? (
        <Alert variant="light" color="yellow" icon={<IconInfoCircle size={16} aria-hidden />}>
          <Text size="sm">
            {reviewCount === 1 ? '1 value needs' : `${reviewCount} values need`} review. Check each
            one against its source page, then confirm or correct it.
          </Text>
        </Alert>
      ) : null}
      {FIELD_GROUPS.map((group) => {
        const groupFields = group.names
          .map((n) => byName.get(n))
          .filter((f): f is ContractField => Boolean(f));
        if (groupFields.length === 0) return null;
        return (
          <section key={group.title} aria-labelledby={`group-${group.title}`}>
            <Title order={2} fz="sm" mb={6} id={`group-${group.title}`}>
              {group.title}
            </Title>
            <Stack gap={0} className={classes.group}>
              {groupFields.map((field) => (
                <FieldRow key={field.name} field={field} props={props} />
              ))}
            </Stack>
          </section>
        );
      })}
    </Stack>
  );
}
