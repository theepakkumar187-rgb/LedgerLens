import { Badge, type BadgeProps } from '@mantine/core';

import classes from './Tone.module.css';
import { statusDefinition, type Tone } from './tones';

export interface StatusBadgeProps extends Omit<BadgeProps, 'color' | 'variant' | 'children'> {
  status: string;
  /** Override the label from the shared status map. */
  label?: string;
  /** Override the tone from the shared status map. */
  tone?: Tone;
}

/** A status shown as text plus colour, never colour alone. */
export function StatusBadge({ status, label, tone, ...props }: StatusBadgeProps) {
  const def = statusDefinition(status);
  return (
    <Badge
      {...props}
      className={classes.tone}
      data-tone={tone ?? def.tone}
      variant="light"
      radius="sm"
      size={props.size ?? 'md'}
    >
      {label ?? def.label}
    </Badge>
  );
}
