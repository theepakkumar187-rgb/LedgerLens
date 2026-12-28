import {
  Alert,
  Anchor,
  Button,
  Card,
  Code,
  Grid,
  Group,
  List,
  Progress,
  Select,
  Stack,
  Text,
  ThemeIcon,
  Title,
} from '@mantine/core';
import { Dropzone, type FileRejection } from '@mantine/dropzone';
import {
  IconCloudUpload,
  IconFileText,
  IconFileTypePdf,
  IconInfoCircle,
  IconShieldCheck,
  IconUpload,
  IconX,
} from '@tabler/icons-react';
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { api, unwrap } from '../../api/client';
import { ApiError, describeProblem } from '../../api/problem';
import { useSession } from '../../app/auth/sessionContext';
import { PageHeader, StatusBadge } from '../../components';
import {
  ACCEPTED_TYPES,
  getDocument,
  MAX_UPLOAD_BYTES,
  STATUS_REASON_LABELS,
  STEP_LABELS,
  uploadDocument,
  watchJob,
  type DocumentDetail,
  type Job,
} from './api';

type ItemStatus =
  | 'uploading'
  | 'queued'
  | 'processing'
  | 'done'
  | 'review'
  | 'awaiting'
  | 'rejected'
  | 'failed'
  | 'duplicate';

interface UploadItem {
  key: string;
  name: string;
  size: number;
  status: ItemStatus;
  progress: number;
  message: string;
  contractId?: string | null;
}

const STATUS_VIEW: Record<ItemStatus, { status: string; label: string }> = {
  uploading: { status: 'running', label: 'Uploading' },
  queued: { status: 'queued', label: 'Queued' },
  processing: { status: 'processing', label: 'Processing' },
  done: { status: 'succeeded', label: 'Done' },
  review: { status: 'pending_review', label: 'Needs review' },
  awaiting: { status: 'on_hold', label: 'Awaiting approval' },
  rejected: { status: 'rejected', label: 'Rejected' },
  failed: { status: 'failed', label: 'Failed' },
  duplicate: { status: 'on_hold', label: 'Already uploaded' },
};

function sizeLabel(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function outcome(document: DocumentDetail): Pick<UploadItem, 'status' | 'message' | 'contractId'> {
  const reason = document.statusReason ?? '';
  const message = STATUS_REASON_LABELS[reason] ?? reason.replace(/_/g, ' ');
  switch (document.status) {
    case 'processed':
      return {
        status: 'done',
        contractId: document.contractId,
        message: document.contractId
          ? 'Contract extracted. Every value was checked against its source page.'
          : message,
      };
    case 'needs_review':
      return { status: 'review', message, contractId: document.contractId };
    case 'awaiting_approval': {
      const estimate = document.costEstimate;
      return {
        status: 'awaiting',
        message: estimate
          ? `A long document (${estimate.pages} pages, ${estimate.parts} parts). An Admin must approve the estimated model cost of USD ${Number(estimate.costUsd).toFixed(2)} before it is read.`
          : 'An Admin must approve the processing cost first.',
      };
    }
    case 'rejected':
      return { status: 'rejected', message };
    case 'failed':
      return { status: 'failed', message: message || 'Processing failed.' };
    default:
      return { status: 'processing', message: 'Processing' };
  }
}

const TERMINAL_JOB = new Set(['succeeded', 'dead', 'cancelled']);
// Live progress streams per tab. Browsers allow six HTTP/1.1 connections per origin, so more
// streams would queue every other API call; further files are followed by polling instead.
const MAX_JOB_STREAMS = 3;
const POLL_MS = 1500;

export function UploadPage() {
  const { me } = useSession();
  const uploadIds = me.departmentsByPermission['documents:upload'] ?? [];
  const departments = me.departments.filter((d) => uploadIds.includes(d.id));
  const [departmentId, setDepartmentId] = useState<string | null>(departments[0]?.id ?? null);
  const [items, setItems] = useState<UploadItem[]>([]);
  const [rejections, setRejections] = useState<string[]>([]);
  const controllers = useRef(new Set<AbortController>());
  const streams = useRef(0);
  const openRef = useRef<() => void>(null);
  const recorded = me.aiProvider !== 'anthropic';

  useEffect(() => {
    const active = controllers.current;
    return () => active.forEach((c) => c.abort());
  }, []);

  function patch(key: string, values: Partial<UploadItem>) {
    setItems((list) => list.map((item) => (item.key === key ? { ...item, ...values } : item)));
  }

  async function finish(key: string, documentId: string, signal: AbortSignal) {
    const document = await getDocument(documentId, signal);
    patch(key, { ...outcome(document), progress: 100 });
  }

  async function follow(key: string, jobId: string, documentId: string) {
    const controller = new AbortController();
    controllers.current.add(controller);
    const onJob = (job: Job) => {
      const total = job.progress.total || 10;
      const step = STEP_LABELS[job.progress.message] ?? (job.progress.message || 'Processing');
      if (job.status === 'running' || (job.status === 'queued' && job.attempts > 0)) {
        patch(key, {
          status: 'processing',
          progress: Math.round((job.progress.current / total) * 100),
          message: job.status === 'queued' ? 'Retrying shortly' : step,
        });
      }
    };
    try {
      let streamed = false;
      if (streams.current < MAX_JOB_STREAMS) {
        streams.current += 1;
        try {
          await watchJob(jobId, onJob, controller.signal);
          streamed = true;
        } catch {
          if (controller.signal.aborted) return;
          // Stream interrupted: fall back to polling the job.
        } finally {
          streams.current -= 1;
        }
      }
      if (!streamed) {
        for (;;) {
          const job = await unwrap(
            api.GET('/api/v1/jobs/{job_id}', {
              params: { path: { job_id: jobId } },
              signal: controller.signal,
            }),
          );
          onJob(job);
          if (TERMINAL_JOB.has(job.status)) break;
          await new Promise((resolve) => setTimeout(resolve, POLL_MS));
        }
      }
      await finish(key, documentId, controller.signal);
    } catch {
      if (!controller.signal.aborted) {
        patch(key, { status: 'failed', message: 'Lost contact with the server. Reload to check.' });
      }
    } finally {
      controllers.current.delete(controller);
    }
  }

  async function start(file: File) {
    if (!departmentId) return;
    const key = `${file.name}-${file.size}-${crypto.randomUUID()}`;
    setItems((list) => [
      { key, name: file.name, size: file.size, status: 'uploading', progress: 0, message: '' },
      ...list,
    ]);
    try {
      const accepted = await uploadDocument(file, departmentId);
      patch(key, { status: 'queued', message: 'Waiting for a worker', progress: 5 });
      void follow(key, accepted.jobId, accepted.document.id);
    } catch (error) {
      if (error instanceof ApiError && error.code === 'document.duplicate') {
        const existing = error.problem.existingDocumentId;
        let contractId: string | null = null;
        if (typeof existing === 'string') {
          contractId = await getDocument(existing)
            .then((d) => d.contractId ?? null)
            .catch(() => null);
        }
        patch(key, {
          status: 'duplicate',
          progress: 100,
          contractId,
          message: error.problem.detail ?? 'The same file is already in this department.',
        });
        return;
      }
      const problem = describeProblem(error);
      patch(key, {
        status: error instanceof ApiError && error.status < 500 ? 'rejected' : 'failed',
        progress: 100,
        message:
          error instanceof ApiError && error.problem.detail
            ? error.problem.detail
            : problem.message,
      });
    }
  }

  function onDrop(files: File[]) {
    setRejections([]);
    files.forEach((file) => void start(file));
  }

  function onReject(rejected: FileRejection[]) {
    setRejections(
      rejected.map(
        (r) =>
          `${r.file.name}: ${
            r.errors[0]?.code === 'file-too-large'
              ? 'larger than 50 MB'
              : r.errors[0]?.code === 'file-invalid-type'
                ? 'file type not supported'
                : (r.errors[0]?.message ?? 'not accepted')
          }`,
      ),
    );
  }

  return (
    <>
      <PageHeader
        title="Upload documents"
        description="Contracts are read, classified and extracted automatically. Every value keeps its page and exact quote, and anything that cannot be verified goes to the review queue."
      />
      <Grid gutter="md">
        <Grid.Col span={{ base: 12, lg: 8 }}>
          <Card withBorder radius="md" padding="lg">
            <Stack gap="md">
              {recorded ? (
                <Alert
                  color="yellow"
                  variant="light"
                  icon={<IconInfoCircle size={18} aria-hidden />}
                  title="Recorded mode: only the bundled sample documents can be read"
                  data-testid="recorded-mode-notice"
                >
                  The server has no AI model configured, so it replays recorded responses for the
                  sample contracts and invoices. Your own files will upload but stop with
                  &quot;Failed&quot;. To read them, set <Code>MODEL_PROVIDER=auto</Code> and{' '}
                  <Code>ANTHROPIC_API_KEY</Code> in <Code>.env</Code>, then restart{' '}
                  <Code>make dev</Code>. Adding the key alone is not enough while <Code>.env</Code>{' '}
                  says <Code>MODEL_PROVIDER=recorded</Code>.
                </Alert>
              ) : null}
              {departments.length > 1 ? (
                <Select
                  label="Department"
                  description="Who can see the documents. Only people in this department, Finance and administrators can open them."
                  data={departments.map((d) => ({ value: d.id, label: d.name }))}
                  value={departmentId}
                  onChange={setDepartmentId}
                  allowDeselect={false}
                  required
                  maw={360}
                />
              ) : (
                <Text size="sm">
                  Documents are added to{' '}
                  <strong>{departments[0]?.name ?? 'your department'}</strong>.
                </Text>
              )}
              <Dropzone
                onDrop={onDrop}
                onReject={onReject}
                maxSize={MAX_UPLOAD_BYTES}
                accept={ACCEPTED_TYPES}
                openRef={openRef}
                activateOnClick={false}
                disabled={!departmentId}
                radius="md"
                aria-label="Drop files to upload"
                inputProps={{ 'aria-label': 'Choose files to upload' }}
              >
                <Stack align="center" gap="xs" py="xl" style={{ pointerEvents: 'none' }}>
                  <Dropzone.Accept>
                    <IconUpload size={40} stroke={1.5} aria-hidden />
                  </Dropzone.Accept>
                  <Dropzone.Reject>
                    <IconX size={40} stroke={1.5} aria-hidden />
                  </Dropzone.Reject>
                  <Dropzone.Idle>
                    <IconCloudUpload size={40} stroke={1.5} aria-hidden />
                  </Dropzone.Idle>
                  <Text fw={600}>Drag files here</Text>
                  <Text size="sm" c="dimmed" ta="center">
                    PDF, PNG, JPEG, TIFF, DOCX or XLSX, up to 50 MB each. Several files at once are
                    fine.
                  </Text>
                </Stack>
              </Dropzone>
              <Group justify="center">
                <Button
                  variant="default"
                  leftSection={<IconFileText size={16} aria-hidden />}
                  onClick={() => openRef.current?.()}
                  disabled={!departmentId}
                >
                  Choose files
                </Button>
              </Group>
              {rejections.length > 0 ? (
                <Text size="sm" c="red.8" role="alert">
                  Not uploaded: {rejections.join('; ')}
                </Text>
              ) : null}
            </Stack>
          </Card>

          <Stack gap="xs" mt="md" aria-live="polite">
            {items.length > 0 ? (
              <Title order={2} fz="md">
                Uploads
              </Title>
            ) : null}
            {items.map((item) => {
              const view = STATUS_VIEW[item.status];
              const active = ['uploading', 'queued', 'processing'].includes(item.status);
              return (
                <Card key={item.key} withBorder radius="md" padding="sm" data-testid="upload-item">
                  <Group justify="space-between" wrap="nowrap" gap="sm">
                    <Group gap="sm" wrap="nowrap" style={{ minWidth: 0 }}>
                      <ThemeIcon variant="light" color="brand" radius="md" aria-hidden>
                        <IconFileTypePdf size={18} />
                      </ThemeIcon>
                      <Stack gap={0} style={{ minWidth: 0 }}>
                        <Text size="sm" fw={600} truncate="end">
                          {item.name}
                        </Text>
                        <Text size="xs" c="dimmed" data-testid="upload-message">
                          {sizeLabel(item.size)}
                          {item.message ? ` · ${item.message}` : ''}
                        </Text>
                      </Stack>
                    </Group>
                    <Group gap="sm" wrap="nowrap">
                      <StatusBadge
                        status={view.status}
                        label={view.label}
                        data-testid="upload-status"
                      />
                      {item.contractId ? (
                        <Button
                          component={Link}
                          to={`/contracts/${item.contractId}`}
                          size="xs"
                          variant={item.status === 'duplicate' ? 'default' : 'filled'}
                        >
                          {item.status === 'duplicate' ? 'Open existing' : 'Open contract'}
                        </Button>
                      ) : null}
                    </Group>
                  </Group>
                  {active ? (
                    <Progress
                      value={item.status === 'uploading' ? 100 : Math.max(item.progress, 5)}
                      animated={item.status !== 'processing'}
                      striped={item.status === 'uploading'}
                      size="sm"
                      mt="xs"
                      aria-label={`${item.name}: ${item.message || view.label}`}
                    />
                  ) : null}
                </Card>
              );
            })}
          </Stack>
        </Grid.Col>

        <Grid.Col span={{ base: 12, lg: 4 }}>
          <Card withBorder radius="md" padding="lg">
            <Group gap="xs" mb="sm">
              <ThemeIcon variant="light" color="teal" radius="md" aria-hidden>
                <IconShieldCheck size={18} />
              </ThemeIcon>
              <Title order={2} fz="md">
                What happens next
              </Title>
            </Group>
            <List size="sm" spacing={6} type="ordered">
              <List.Item>The file type is checked and the file is scanned.</List.Item>
              <List.Item>Text is read with its position on every page.</List.Item>
              <List.Item>Duplicates and near-duplicates are flagged.</List.Item>
              <List.Item>The document is classified and its key terms extracted.</List.Item>
              <List.Item>
                Every value is checked against an exact quote on its page. Values that cannot be
                verified are left empty and sent to review.
              </List.Item>
              <List.Item>Amendments and renewals join their contract family.</List.Item>
            </List>
            <Text size="sm" c="dimmed" mt="md">
              Track all contracts on the{' '}
              <Anchor component={Link} to="/contracts" size="sm" underline="always">
                Contracts
              </Anchor>{' '}
              page.
            </Text>
          </Card>
        </Grid.Col>
      </Grid>
    </>
  );
}
