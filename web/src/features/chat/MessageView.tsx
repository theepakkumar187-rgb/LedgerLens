import {
  Alert,
  Anchor,
  Box,
  Button,
  Group,
  Paper,
  Stack,
  Table,
  Text,
  Tooltip,
} from '@mantine/core';
import {
  IconAlertTriangle,
  IconFileSearch,
  IconPlugConnectedX,
  IconRobot,
  IconUser,
} from '@tabler/icons-react';
import { Fragment, type ReactNode } from 'react';
import { Link } from 'react-router-dom';

import { DateText, StatusBadge } from '../../components';
import { SourceQuote } from '../contracts/components/SourceQuote';
import { ANSWER_LABELS, type ChatMessage, type Citation, type ToolResult } from './api';
import classes from './Chat.module.css';

const MARKER = /\[(S\d{1,2})\]/g;

function citationLabel(citation: Citation, number: number): string {
  return `Source ${number}: ${citation.title ?? citation.filename}, page ${citation.page}`;
}

/** Answer text with [S1] markers turned into buttons that open the cited page. */
export function AnswerText({
  text,
  citations,
  onOpen,
}: {
  text: string;
  citations: Citation[];
  onOpen: (citation: Citation) => void;
}) {
  const refs = [...new Set(citations.map((c) => c.ref))];
  const parts: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(MARKER)) {
    const ref = match[1] ?? '';
    const index = match.index;
    parts.push(text.slice(last, index));
    const citation = citations.find((c) => c.ref === ref);
    if (citation) {
      const number = refs.indexOf(ref) + 1;
      parts.push(
        <Tooltip key={`${index}-${ref}`} label={citationLabel(citation, number)} withArrow>
          <button
            type="button"
            className={classes.marker}
            aria-label={`Open ${citationLabel(citation, number)}`}
            data-testid="citation-marker"
            onClick={() => onOpen(citation)}
          >
            {number}
          </button>
        </Tooltip>,
      );
    }
    last = index + match[0].length;
  }
  parts.push(text.slice(last));
  return (
    <Text size="sm" className={classes.answer} component="div">
      {parts.map((part, i) => (
        <Fragment key={i}>{part}</Fragment>
      ))}
    </Text>
  );
}

export function CitationList({
  citations,
  onOpen,
}: {
  citations: Citation[];
  onOpen: (citation: Citation) => void;
}) {
  const refs = [...new Set(citations.map((c) => c.ref))];
  return (
    <Stack gap="xs" mt="sm" component="section" aria-label="Sources">
      <Text size="xs" fw={600} c="dimmed" tt="uppercase">
        Sources
      </Text>
      {citations.map((citation, index) => (
        <Paper
          key={`${citation.ref}-${index}`}
          withBorder
          p="xs"
          radius="sm"
          data-testid="citation"
          className={classes.citation}
        >
          <Group justify="space-between" wrap="nowrap" gap="xs" align="flex-start">
            <Box style={{ minWidth: 0 }}>
              <Text size="sm" fw={600} lineClamp={1}>
                {refs.indexOf(citation.ref) + 1}. {citation.title ?? citation.filename}
              </Text>
              <Text size="xs" c="dimmed" lineClamp={1}>
                {citation.sectionTitle ? `${citation.sectionTitle} · ` : ''}
                {citation.filename}
              </Text>
              <SourceQuote quote={citation.quote} page={citation.page} />
            </Box>
            <Button
              size="compact-xs"
              variant="light"
              leftSection={<IconFileSearch size={14} aria-hidden />}
              onClick={() => onOpen(citation)}
              aria-label={`Show page ${citation.page} of ${citation.title ?? citation.filename}`}
            >
              Page {citation.page}
            </Button>
          </Group>
        </Paper>
      ))}
    </Stack>
  );
}

function ToolTable({ tool }: { tool: ToolResult }) {
  if (tool.rows.length === 0) return null;
  return (
    <Table.ScrollContainer minWidth={480} mt="sm">
      <Table striped withTableBorder fz="xs" aria-label={tool.label}>
        <Table.Thead>
          <Table.Tr>
            {tool.columns.map((c) => (
              <Table.Th key={c} scope="col">
                {c}
              </Table.Th>
            ))}
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {tool.rows.map((row, index) => (
            <Table.Tr key={index}>
              {tool.columns.map((column, ci) => {
                const value = String(row[column] ?? '');
                const contractId = typeof row.contractId === 'string' ? row.contractId : null;
                return (
                  <Table.Td key={column}>
                    {ci === 0 && contractId ? (
                      <Anchor component={Link} to={`/contracts/${contractId}`} size="xs">
                        {value}
                      </Anchor>
                    ) : (
                      value
                    )}
                  </Table.Td>
                );
              })}
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

export function UserMessage({ message }: { message: Pick<ChatMessage, 'content' | 'createdAt'> }) {
  return (
    <Paper className={classes.user} p="sm" radius="md" data-testid="user-message">
      <Group gap={6} mb={4} wrap="nowrap">
        <IconUser size={14} aria-hidden />
        <Text size="xs" fw={600}>
          You
        </Text>
        <DateText value={message.createdAt} mode="relative" size="xs" c="dimmed" />
      </Group>
      <Text size="sm" className={classes.answer}>
        {message.content}
      </Text>
    </Paper>
  );
}

export function AssistantMessage({
  message,
  onOpen,
}: {
  message: ChatMessage;
  onOpen: (citation: Citation) => void;
}) {
  const view = ANSWER_LABELS[message.answerType ?? 'answered'] ?? ANSWER_LABELS.answered;
  return (
    <Paper
      className={classes.assistant}
      withBorder
      p="md"
      radius="md"
      data-testid="assistant-message"
      data-answer-type={message.answerType ?? ''}
    >
      <Group gap={6} mb="xs" wrap="wrap">
        <IconRobot size={16} aria-hidden />
        <Text size="xs" fw={600}>
          LedgerLens
        </Text>
        {view ? (
          <StatusBadge
            status={message.answerType ?? ''}
            tone={view.tone}
            label={view.label}
            size="sm"
          />
        ) : null}
        {message.offline ? (
          <Tooltip label="No AI model is configured, so the answer quotes the most relevant passages as written.">
            <span>
              <StatusBadge
                status="offline"
                tone="warning"
                label="Offline mode"
                size="sm"
                data-testid="offline-badge"
              />
            </span>
          </Tooltip>
        ) : null}
      </Group>
      {message.status === 'failed' ? (
        <Alert
          color="red"
          variant="light"
          icon={<IconPlugConnectedX size={16} aria-hidden />}
          title="The answer could not be completed"
        >
          {message.content}
        </Alert>
      ) : (
        <AnswerText text={message.content} citations={message.citations} onOpen={onOpen} />
      )}
      {message.answerType === 'unverified' ? (
        <Alert
          mt="sm"
          color="yellow"
          variant="light"
          icon={<IconAlertTriangle size={16} aria-hidden />}
        >
          None of the quotes in this answer could be found in your documents. Check the documents
          before relying on it.
        </Alert>
      ) : null}
      {message.tool ? <ToolTable tool={message.tool} /> : null}
      {message.citations.length > 0 ? (
        <CitationList citations={message.citations} onOpen={onOpen} />
      ) : null}
      {message.answerType !== 'tool' &&
      message.sources.length > 0 &&
      message.citations.length === 0 ? (
        <Text size="xs" c="dimmed" mt="xs">
          Searched {message.sources.length} passages from{' '}
          {new Set(message.sources.map((s) => s.documentId)).size} documents you can see.
        </Text>
      ) : null}
    </Paper>
  );
}
