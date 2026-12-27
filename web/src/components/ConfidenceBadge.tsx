import { Badge, Tooltip } from '@mantine/core';

import { formatPercent } from './format';
import classes from './Tone.module.css';
import { CONFIDENCE_TONE, confidenceLevel } from './tones';

const LEVEL_LABEL = { high: 'High', medium: 'Medium', low: 'Low' } as const;

/** Computed confidence (0..1) of an AI-extracted value, with its band spelled out. */
export function ConfidenceBadge({ value, explanation }: { value: number; explanation?: string }) {
  const clamped = Math.min(1, Math.max(0, value));
  const level = confidenceLevel(clamped);
  const text = `${formatPercent(clamped)} ${LEVEL_LABEL[level]}`;
  return (
    <Tooltip
      label={explanation ?? 'Computed from source quote match, schema checks and model agreement.'}
      multiline
      w={260}
    >
      <Badge
        className={classes.tone}
        data-tone={CONFIDENCE_TONE[level]}
        variant="light"
        radius="sm"
        aria-label={`Confidence ${text}`}
        tabIndex={0}
      >
        {text}
      </Badge>
    </Tooltip>
  );
}
