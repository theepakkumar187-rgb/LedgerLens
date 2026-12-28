import { formatDate, formatMoney } from '../../components/format';
import type { ContractField, FieldValue } from './api';

export const CONTRACT_TYPE_LABELS: Record<string, string> = {
  saas: 'SaaS subscription',
  services: 'Services',
  licence: 'Software licence',
  maintenance: 'Maintenance',
  lease: 'Lease',
  other: 'Other',
};

export const DOCUMENT_KIND_LABELS: Record<string, string> = {
  agreement: 'Agreement',
  amendment: 'Amendment',
  renewal: 'Renewal',
  other: 'Other',
};

export const REVIEW_REASON_LABELS: Record<string, string> = {
  quote_not_found: 'Source quote not found on the document',
  quote_missing: 'No source quote was given',
  value_unparseable: 'Value is not in the expected format',
  missing_required: 'Required term not found',
  second_reading_disagrees: 'The quote does not state this value',
  low_confidence: 'Low confidence',
  'rule:end_after_start': 'End date is not after the start date',
  'rule:term_matches_dates': 'Term length does not match the dates',
  'rule:renewal_term_needs_auto_renew': 'Renewal term set but the contract does not auto-renew',
  'rule:positive_amount': 'Amount must be positive',
  conflicting_values: 'The document states different values in different places',
};

export const CLAUSE_LABELS: Record<string, string> = {
  termination: 'Termination',
  liability: 'Limitation of liability',
  indemnity: 'Indemnity',
  confidentiality: 'Confidentiality',
  data_protection: 'Data protection',
  sla: 'Service levels',
  price_adjustment: 'Price adjustment',
  assignment: 'Assignment',
  governing_law: 'Governing law',
  renewal: 'Renewal',
  payment: 'Payment',
  warranty: 'Warranty',
  other: 'Other',
};

export function reviewReasonLabel(reason: string): string {
  return REVIEW_REASON_LABELS[reason] ?? reason.replace(/[_:]+/g, ' ');
}

function isMoney(value: FieldValue): value is { amount: string; currency: string } {
  return typeof value === 'object' && value !== null && 'amount' in value;
}

/** Human-readable value of a field for display. */
export function formatFieldValue(
  field: Pick<ContractField, 'name' | 'valueType'>,
  value: FieldValue,
) {
  if (value === null || value === undefined) return '';
  if (isMoney(value)) return formatMoney(value.amount, value.currency);
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (field.valueType === 'date' && typeof value === 'string') return formatDate(value);
  if (field.name === 'contract_type' && typeof value === 'string') {
    return CONTRACT_TYPE_LABELS[value] ?? value;
  }
  if (field.name === 'document_kind' && typeof value === 'string') {
    return DOCUMENT_KIND_LABELS[value] ?? value;
  }
  if (field.name.endsWith('_months') && typeof value === 'number') {
    return `${value} ${value === 1 ? 'month' : 'months'}`;
  }
  if (field.name.endsWith('_days') && typeof value === 'number') {
    return `${value} ${value === 1 ? 'day' : 'days'}`;
  }
  return String(value);
}

export function isMoneyValue(value: FieldValue) {
  return isMoney(value);
}

/** Days from today (local calendar) to an ISO date; negative when in the past. */
export function daysUntil(isoDate: string, today: Date = new Date()): number {
  const [y, m, d] = isoDate.split('-').map(Number);
  const target = Date.UTC(y ?? 1970, (m ?? 1) - 1, d ?? 1);
  const now = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.round((target - now) / 86_400_000);
}
