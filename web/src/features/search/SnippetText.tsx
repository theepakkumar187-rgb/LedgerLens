import { Text, type TextProps } from '@mantine/core';

import classes from './Search.module.css';

export interface SnippetSegment {
  text: string;
  match: boolean;
}

/** Search snippet with matched words in <mark>. Segments are plain text (never HTML). */
export function SnippetText({ segments, ...props }: { segments: SnippetSegment[] } & TextProps) {
  return (
    <Text size="sm" className={classes.snippet} {...props}>
      {segments.map((segment, index) =>
        segment.match ? (
          <mark key={index}>{segment.text}</mark>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </Text>
  );
}
