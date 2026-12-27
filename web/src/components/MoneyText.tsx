import { Text, type TextProps } from '@mantine/core';

import { formatMoney, isNegativeAmount } from './format';

export interface Money {
  /** Decimal string, for example "1250.0000". */
  amount: string;
  /** ISO 4217 code. */
  currency: string;
}

export interface MoneyTextProps extends Omit<TextProps, 'children'> {
  value: Money | null | undefined;
  compact?: boolean;
  /** Show negative amounts in the danger colour. */
  highlightNegative?: boolean;
  /** Placeholder for missing values. */
  fallback?: string;
}

/** Money with its currency, in tabular figures so columns line up. */
export function MoneyText({
  value,
  compact,
  highlightNegative,
  fallback = 'Not set',
  ...props
}: MoneyTextProps) {
  if (!value) {
    return (
      <Text component="span" c="dimmed" {...props}>
        {fallback}
      </Text>
    );
  }
  const negative = isNegativeAmount(value.amount);
  return (
    <Text
      component="span"
      style={{
        fontVariantNumeric: 'tabular-nums',
        whiteSpace: 'nowrap',
        color: highlightNegative && negative ? 'var(--ll-negative)' : undefined,
      }}
      title={compact ? formatMoney(value.amount, value.currency) : undefined}
      {...props}
    >
      {formatMoney(value.amount, value.currency, { compact })}
    </Text>
  );
}
