import {
  Alert,
  Button,
  Group,
  NumberInput,
  SegmentedControl,
  Select,
  Stack,
  Text,
  TextInput,
  Textarea,
} from '@mantine/core';
import { IconAlertTriangle } from '@tabler/icons-react';
import { useState } from 'react';

import { ApiError, describeProblem, fieldErrorMap } from '../../../api/problem';
import type { ContractField, FieldValue } from '../api';
import { CONTRACT_TYPE_LABELS, DOCUMENT_KIND_LABELS, isMoneyValue } from '../format';

export interface FieldEditorProps {
  field: ContractField;
  saving: boolean;
  error: unknown;
  onSave: (value: FieldValue, reason: string) => void;
  onCancel: () => void;
  onReload: () => void;
}

const CURRENCIES = ['EUR', 'USD', 'GBP', 'CHF', 'SEK', 'NOK', 'DKK', 'PLN', 'JPY', 'CAD', 'AUD'];

function initialText(field: ContractField): string {
  const value = field.value ?? field.inherited?.value ?? null;
  if (value === null || typeof value === 'object') return '';
  return String(value);
}

/** Inline editor for one field, typed by the field's value type. */
export function FieldEditor({
  field,
  saving,
  error,
  onSave,
  onCancel,
  onReload,
}: FieldEditorProps) {
  const money = isMoneyValue(field.value) ? field.value : null;
  const [text, setText] = useState(initialText(field));
  const [amount, setAmount] = useState<string | number>(money ? Number(money.amount) : '');
  const [currency, setCurrency] = useState<string | null>(money?.currency ?? 'EUR');
  const [bool, setBool] = useState<string>(
    field.value === true ? 'yes' : field.value === false ? 'no' : '',
  );
  const [reason, setReason] = useState('');
  const [localError, setLocalError] = useState<string | null>(null);
  const serverErrors = fieldErrorMap(error);
  const conflict = error instanceof ApiError && error.kind === 'conflict';
  const problem = error && !conflict ? describeProblem(error) : null;
  const inputId = `edit-${field.name}`;
  const valueError = localError ?? serverErrors.value ?? null;

  function value(): FieldValue | undefined {
    setLocalError(null);
    switch (field.valueType) {
      case 'integer': {
        if (text.trim() === '') return null;
        const n = Number(text);
        if (!Number.isInteger(n)) {
          setLocalError('Enter a whole number.');
          return undefined;
        }
        return n;
      }
      case 'boolean':
        return bool === '' ? null : bool === 'yes';
      case 'money': {
        if (amount === '' || amount === null) return null;
        if (!currency) {
          setLocalError('Choose a currency.');
          return undefined;
        }
        return { amount: Number(amount).toFixed(4), currency };
      }
      case 'date':
        return text ? text : null;
      default:
        return text.trim() ? text.trim() : null;
    }
  }

  function submit() {
    const next = value();
    if (next !== undefined) onSave(next, reason);
  }

  let input;
  if (field.valueType === 'integer') {
    input = (
      <NumberInput
        id={inputId}
        label={field.label}
        value={text === '' ? '' : Number(text)}
        onChange={(v) => setText(v === '' ? '' : String(v))}
        allowDecimal={false}
        min={0}
        error={valueError}
        data-autofocus
      />
    );
  } else if (field.valueType === 'boolean') {
    input = (
      <Stack gap={4}>
        <Text size="sm" fw={500} id={`${inputId}-label`}>
          {field.label}
        </Text>
        <SegmentedControl
          aria-labelledby={`${inputId}-label`}
          value={bool}
          onChange={setBool}
          data={[
            { value: 'yes', label: 'Yes' },
            { value: 'no', label: 'No' },
            { value: '', label: 'Not stated' },
          ]}
        />
        {valueError ? (
          <Text size="xs" c="red.8">
            {valueError}
          </Text>
        ) : null}
      </Stack>
    );
  } else if (field.valueType === 'money') {
    input = (
      <Group gap="xs" align="flex-start" grow>
        <NumberInput
          id={inputId}
          label={`${field.label} amount`}
          value={amount}
          onChange={setAmount}
          decimalScale={2}
          thousandSeparator=","
          min={0}
          error={valueError}
          data-autofocus
        />
        <Select
          label="Currency"
          data={CURRENCIES}
          value={currency}
          onChange={setCurrency}
          searchable
          allowDeselect={false}
          maw={120}
        />
      </Group>
    );
  } else if (field.valueType === 'enum') {
    const labels = field.name === 'document_kind' ? DOCUMENT_KIND_LABELS : CONTRACT_TYPE_LABELS;
    input = (
      <Select
        id={inputId}
        label={field.label}
        data={Object.entries(labels).map(([v, l]) => ({ value: v, label: l }))}
        value={text || null}
        onChange={(v) => setText(v ?? '')}
        clearable
        error={valueError}
      />
    );
  } else {
    input = (
      <TextInput
        id={inputId}
        type={field.valueType === 'date' ? 'date' : 'text'}
        label={field.label}
        value={text}
        onChange={(e) => setText(e.currentTarget.value)}
        error={valueError}
        maxLength={500}
        data-autofocus
      />
    );
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
      aria-label={`Edit ${field.label}`}
    >
      <Stack gap="sm">
        {conflict ? (
          <Alert
            color="yellow"
            variant="light"
            icon={<IconAlertTriangle size={16} aria-hidden />}
            title="Changed by someone else"
          >
            <Stack gap="xs">
              <Text size="sm">
                This value was updated after you opened it. Reload to see the latest value, then
                edit again.
              </Text>
              <Group>
                <Button size="xs" variant="default" onClick={onReload}>
                  Reload latest
                </Button>
              </Group>
            </Stack>
          </Alert>
        ) : null}
        {problem ? (
          <Alert color="red" variant="light" title={problem.title}>
            <Text size="sm">{problem.message}</Text>
          </Alert>
        ) : null}
        {input}
        <Textarea
          label="Reason for the change"
          description="Recorded in the audit history."
          value={reason}
          onChange={(e) => setReason(e.currentTarget.value)}
          autosize
          minRows={1}
          maxRows={4}
          maxLength={1000}
        />
        <Group justify="flex-end" gap="xs">
          <Button variant="default" size="xs" onClick={onCancel} disabled={saving}>
            Cancel
          </Button>
          <Button type="submit" size="xs" loading={saving} disabled={conflict}>
            Save
          </Button>
        </Group>
      </Stack>
    </form>
  );
}
