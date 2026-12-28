import {
  ActionIcon,
  Alert,
  Button,
  Group,
  List,
  Paper,
  Progress,
  Stack,
  Text,
  Title,
  Tooltip,
} from '@mantine/core';
import { useQueryClient } from '@tanstack/react-query';
import {
  IconAlertTriangle,
  IconEye,
  IconFileDescription,
  IconRefresh,
  IconSparkles,
} from '@tabler/icons-react';
import { useEffect, useRef, useState } from 'react';

import { ApiError } from '../../../api/problem';
import { DateText, EmptyState, PageSkeleton, ProblemAlert, StatusBadge } from '../../../components';
import { watchJob } from '../../documents/api';
import { contractKeys, requestSummary, useSummary, type SourceBox } from '../api';

export interface SummaryPanelProps {
  contractId: string;
  canGenerate: boolean;
  onShowSource: (page: number, bbox: SourceBox | null, label: string) => void;
}

/** Page-cited summary with the faithfulness check: every line links to its page. */
export function SummaryPanel({ contractId, canGenerate, onShowSource }: SummaryPanelProps) {
  const summary = useSummary(contractId);
  const queryClient = useQueryClient();
  const [working, setWorking] = useState<string | null>(null);
  const [failure, setFailure] = useState<unknown>(null);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  async function generate() {
    setFailure(null);
    setWorking('Queued');
    const abort = new AbortController();
    controller.current = abort;
    try {
      const { jobId } = await requestSummary(contractId);
      await watchJob(
        jobId,
        (job) => {
          setWorking(
            job.status === 'running' ? 'Reading the contract and checking every quote' : 'Queued',
          );
          if (job.status === 'dead') setFailure(new Error(job.lastError ?? 'failed'));
        },
        abort.signal,
      );
      await queryClient.invalidateQueries({ queryKey: contractKeys.summary(contractId) });
    } catch (cause) {
      if (!abort.signal.aborted) setFailure(cause);
    } finally {
      setWorking(null);
    }
  }

  const notFound = summary.error instanceof ApiError && summary.error.kind === 'notFound';
  if (summary.isPending) return <PageSkeleton />;
  if (summary.error && !notFound) {
    return <ProblemAlert error={summary.error} onRetry={() => void summary.refetch()} />;
  }

  const action = canGenerate ? (
    <Button
      leftSection={<IconSparkles size={16} aria-hidden />}
      onClick={() => void generate()}
      loading={working !== null}
    >
      Generate summary
    </Button>
  ) : undefined;

  if (notFound || !summary.data) {
    return (
      <Stack>
        {working ? <WorkingBar label={working} /> : null}
        {failure ? <ProblemAlert error={failure} /> : null}
        <EmptyState
          icon={IconFileDescription}
          order={3}
          title="No summary yet"
          description={`A summary covers parties, term and renewal, money, obligations, risks and notable clauses. Every line quotes the page it comes from, and quotes are checked against the document.${canGenerate ? '' : ' Summaries use the AI model, so the contract owner, Finance or an administrator generates them.'}`}
          action={action}
        />
      </Stack>
    );
  }

  const s = summary.data;
  const lines = s.sections.flatMap((section) => section.lines);
  return (
    <Stack gap="md" data-testid="contract-summary">
      {working ? <WorkingBar label={working} /> : null}
      {failure ? <ProblemAlert error={failure} /> : null}
      <Paper withBorder p="sm" radius="md">
        <Group justify="space-between" wrap="wrap" gap="xs">
          <Group gap={6} wrap="wrap">
            {s.source === 'offline' ? (
              <Tooltip label="No AI model is configured, so the summary lists the verified values and clauses of this contract.">
                <span>
                  <StatusBadge status="offline" tone="warning" label="Offline summary" size="sm" />
                </span>
              </Tooltip>
            ) : (
              <StatusBadge status="ai" tone="neutral" label="AI summary" size="sm" />
            )}
            <StatusBadge
              status={s.status === 'ready' ? 'approved' : 'pending_review'}
              label={s.status === 'ready' ? 'Quotes verified' : 'Check the flagged lines'}
              size="sm"
            />
            <Text size="xs" c="dimmed">
              {s.verifiedLines} of {s.totalLines} quotes found on their page
            </Text>
          </Group>
          <Group gap={6}>
            <Text size="xs" c="dimmed">
              <DateText value={s.generatedAt} mode="relative" size="xs" c="dimmed" />
            </Text>
            {canGenerate ? (
              <Tooltip label="Generate again">
                <ActionIcon
                  variant="subtle"
                  aria-label="Generate the summary again"
                  onClick={() => void generate()}
                  loading={working !== null}
                >
                  <IconRefresh size={16} aria-hidden />
                </ActionIcon>
              </Tooltip>
            ) : null}
          </Group>
        </Group>
        {s.truncated ? (
          <Text size="xs" c="dimmed" mt={4}>
            The document is long; the summary covers its first part.
          </Text>
        ) : null}
      </Paper>
      {s.sections.map((section) => (
        <section key={section.key} aria-labelledby={`summary-${section.key}`}>
          <Title order={3} fz="sm" mb={6} id={`summary-${section.key}`}>
            {section.label}
          </Title>
          {section.lines.length === 0 ? (
            <Text size="sm" c="dimmed" fs="italic">
              The document says nothing about this.
            </Text>
          ) : (
            <List spacing={6} size="sm" listStyleType="disc" withPadding>
              {section.lines.map((line, index) => (
                <List.Item key={index} data-testid="summary-line">
                  <Group gap={6} wrap="nowrap" align="flex-start">
                    <Text size="sm" style={{ flex: 1 }}>
                      {line.text}
                    </Text>
                    {line.verified && line.page ? (
                      <Button
                        size="compact-xs"
                        variant="subtle"
                        leftSection={<IconEye size={12} aria-hidden />}
                        aria-label={`Page ${line.page}: show the source of "${line.text}"`}
                        onClick={() => onShowSource(line.page ?? 1, line.bbox ?? null, line.text)}
                      >
                        Page {line.page}
                      </Button>
                    ) : (
                      <Tooltip
                        label={`The quote "${line.quote ?? ''}" was not found on the document`}
                      >
                        <span>
                          <StatusBadge
                            status="unverified"
                            tone="warning"
                            label="Quote not found"
                            size="xs"
                            leftSection={<IconAlertTriangle size={10} aria-hidden />}
                          />
                        </span>
                      </Tooltip>
                    )}
                  </Group>
                </List.Item>
              ))}
            </List>
          )}
        </section>
      ))}
      {lines.length > 0 && s.status !== 'ready' ? (
        <Alert color="yellow" variant="light" icon={<IconAlertTriangle size={16} aria-hidden />}>
          Several quotes were not found on the document. Treat the flagged lines with care.
        </Alert>
      ) : null}
      <Text size="xs" c="dimmed">
        {s.modelId ? `${s.modelId} · ` : ''}
        {s.promptVersion ?? 'built from verified values'}
      </Text>
    </Stack>
  );
}

function WorkingBar({ label }: { label: string }) {
  return (
    <Paper withBorder p="sm" radius="md" aria-live="polite">
      <Text size="sm" mb={6}>
        {label}
      </Text>
      <Progress value={100} animated striped aria-label={label} />
    </Paper>
  );
}
