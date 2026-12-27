// Locale-aware formatting with Intl. Money always shows its currency (standards section 10).

function userLocale(): string | undefined {
  return typeof navigator === 'undefined' ? undefined : navigator.language;
}

/**
 * Format a decimal-string amount. Strings are passed straight to Intl (ES2023 accepts decimal
 * strings), so values beyond 2^53 keep their digits.
 */
export function formatMoney(
  amount: string | number,
  currency: string,
  options: {
    locale?: string;
    compact?: boolean;
    signDisplay?: 'auto' | 'always' | 'exceptZero';
  } = {},
): string {
  const formatter = new Intl.NumberFormat(options.locale ?? userLocale(), {
    style: 'currency',
    currency,
    currencyDisplay: 'code',
    notation: options.compact ? 'compact' : 'standard',
    signDisplay: options.signDisplay ?? 'auto',
    minimumFractionDigits: options.compact ? 0 : 2,
    maximumFractionDigits: options.compact ? 1 : 2,
  });
  // TS lib typing predates string support in Intl.NumberFormat.format.
  return formatter.format(amount as unknown as number);
}

export function isNegativeAmount(amount: string | number): boolean {
  return typeof amount === 'number' ? amount < 0 : amount.trim().startsWith('-');
}

function toDate(value: string | Date): Date | null {
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** Calendar dates ("2026-03-31") are formatted in UTC so they never shift by a day. */
function isDateOnly(value: string | Date): boolean {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value);
}

export function formatDate(value: string | Date, locale = userLocale()): string {
  const date = toDate(value);
  if (!date) return '';
  return new Intl.DateTimeFormat(locale, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    timeZone: isDateOnly(value) ? 'UTC' : undefined,
  }).format(date);
}

export function formatDateTime(value: string | Date, locale = userLocale()): string {
  const date = toDate(value);
  if (!date) return '';
  return new Intl.DateTimeFormat(locale, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

const RELATIVE_UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['year', 365 * 24 * 3600],
  ['month', 30 * 24 * 3600],
  ['week', 7 * 24 * 3600],
  ['day', 24 * 3600],
  ['hour', 3600],
  ['minute', 60],
];

export function formatRelative(
  value: string | Date,
  now: Date = new Date(),
  locale = userLocale(),
): string {
  const date = toDate(value);
  if (!date) return '';
  const seconds = Math.round((date.getTime() - now.getTime()) / 1000);
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' });
  for (const [unit, size] of RELATIVE_UNITS) {
    if (Math.abs(seconds) >= size) return rtf.format(Math.round(seconds / size), unit);
  }
  return rtf.format(0, 'minute');
}

export function formatPercent(ratio: number, locale = userLocale()): string {
  return new Intl.NumberFormat(locale, { style: 'percent', maximumFractionDigits: 0 }).format(
    ratio,
  );
}
