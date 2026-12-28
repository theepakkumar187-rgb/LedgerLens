import { Text } from '@mantine/core';

import classes from './SourceQuote.module.css';

/** The exact source text of a value, with its page, as a semantic figure. */
export function SourceQuote({ quote, page }: { quote: string; page?: number | null }) {
  return (
    <figure className={classes.figure}>
      <blockquote className={classes.quote}>
        <Text size="xs" component="span">
          {quote}
        </Text>
      </blockquote>
      {page ? (
        <figcaption>
          <Text size="xs" c="dimmed" component="span">
            Page {page}
          </Text>
        </figcaption>
      ) : null}
    </figure>
  );
}
