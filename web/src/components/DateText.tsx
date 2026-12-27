import { Text, Tooltip, type TextProps } from '@mantine/core';

import { formatDate, formatDateTime, formatRelative } from './format';

export interface DateTextProps extends Omit<TextProps, 'children'> {
  value: string | Date | null | undefined;
  /** date: "Mar 31, 2026"; datetime: with time; relative: "in 3 days" with the date on hover. */
  mode?: 'date' | 'datetime' | 'relative';
  fallback?: string;
}

/** A date in the user's locale inside a semantic <time> element. */
export function DateText({ value, mode = 'date', fallback = 'Not set', ...props }: DateTextProps) {
  if (!value) {
    return (
      <Text component="span" c="dimmed" {...props}>
        {fallback}
      </Text>
    );
  }
  const iso = value instanceof Date ? value.toISOString() : value;
  const absolute = mode === 'date' ? formatDate(value) : formatDateTime(value);
  const text = mode === 'relative' ? formatRelative(value) : absolute;
  const node = (
    <Text
      component="time"
      dateTime={iso}
      style={{ whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}
      {...props}
    >
      {text}
    </Text>
  );
  return mode === 'relative' ? <Tooltip label={absolute}>{node}</Tooltip> : node;
}
