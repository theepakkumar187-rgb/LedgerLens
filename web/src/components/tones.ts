export type Tone = 'success' | 'warning' | 'danger' | 'info' | 'progress' | 'neutral';

export interface StatusDefinition {
  label: string;
  tone: Tone;
}

// Statuses used across modules. Unknown statuses render as neutral with a humanised label.
export const STATUSES: Record<string, StatusDefinition> = {
  active: { label: 'Active', tone: 'success' },
  approved: { label: 'Approved', tone: 'success' },
  confirmed: { label: 'Confirmed', tone: 'success' },
  matched: { label: 'Matched', tone: 'success' },
  paid: { label: 'Paid', tone: 'success' },
  succeeded: { label: 'Succeeded', tone: 'success' },
  draft: { label: 'Draft', tone: 'neutral' },
  archived: { label: 'Archived', tone: 'neutral' },
  cancelled: { label: 'Cancelled', tone: 'neutral' },
  queued: { label: 'Queued', tone: 'neutral' },
  pending: { label: 'Pending', tone: 'info' },
  pending_review: { label: 'Needs review', tone: 'info' },
  in_review: { label: 'In review', tone: 'progress' },
  running: { label: 'Running', tone: 'progress' },
  processing: { label: 'Processing', tone: 'progress' },
  expiring: { label: 'Expiring soon', tone: 'warning' },
  on_hold: { label: 'On hold', tone: 'warning' },
  partially_matched: { label: 'Partially matched', tone: 'warning' },
  retrying: { label: 'Retrying', tone: 'warning' },
  expired: { label: 'Expired', tone: 'danger' },
  rejected: { label: 'Rejected', tone: 'danger' },
  exception: { label: 'Exception', tone: 'danger' },
  failed: { label: 'Failed', tone: 'danger' },
  dead: { label: 'Dead-lettered', tone: 'danger' },
  overdue: { label: 'Overdue', tone: 'danger' },
  // Connectors and their items
  ok: { label: 'Healthy', tone: 'success' },
  idle: { label: 'Idle', tone: 'neutral' },
  syncing: { label: 'Syncing', tone: 'progress' },
  throttled: { label: 'Throttled', tone: 'warning' },
  degraded: { label: 'Degraded', tone: 'warning' },
  error: { label: 'Error', tone: 'danger' },
  imported: { label: 'Imported', tone: 'success' },
  synced: { label: 'Synced', tone: 'success' },
  duplicate: { label: 'Duplicate', tone: 'info' },
  skipped: { label: 'Skipped', tone: 'neutral' },
  closed: { label: 'Closed', tone: 'neutral' },
};

export function humanise(value: string): string {
  const text = value.replace(/[_-]+/g, ' ').trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function statusDefinition(status: string): StatusDefinition {
  return STATUSES[status.toLowerCase()] ?? { label: humanise(status), tone: 'neutral' };
}

export type ConfidenceLevel = 'high' | 'medium' | 'low';

/** Computed confidence (0..1) bands shared with the review queue. */
export function confidenceLevel(value: number): ConfidenceLevel {
  if (value >= 0.85) return 'high';
  if (value >= 0.6) return 'medium';
  return 'low';
}

export const CONFIDENCE_TONE: Record<ConfidenceLevel, Tone> = {
  high: 'success',
  medium: 'warning',
  low: 'danger',
};
