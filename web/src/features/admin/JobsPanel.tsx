import { Button, Code, Drawer, Group, Select, SimpleGrid, Stack, Text } from '@mantine/core';
import {
  IconAlertTriangle,
  IconCircleCheck,
  IconClockPlay,
  IconListCheck,
  IconPlayerPlay,
  IconRotateClockwise,
} from '@tabler/icons-react';
import { useState } from 'react';

import {
  ConfirmDialog,
  DataTable,
  DateText,
  KpiCard,
  StatusBadge,
  useCursorPagination,
  type DataTableColumn,
} from '../../components';
import { useAdminJobs, useRetryJob, type JobSummary } from './api';

const STATUS_OPTIONS = [
  { value: 'queued', label: 'Queued' },
  { value: 'running', label: 'Running' },
  { value: 'succeeded', label: 'Succeeded' },
  { value: 'dead', label: 'Dead-lettered' },
  { value: 'cancelled', label: 'Cancelled' },
];

function duration(job: JobSummary): string {
  if (!job.startedAt || !job.finishedAt) return '';
  const ms = new Date(job.finishedAt).getTime() - new Date(job.startedAt).getTime();
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.round(ms / 60_000)} min`;
}

/** Every background job with its retries; dead-lettered jobs can be retried from here. */
export function JobsPanel() {
  const [status, setStatus] = useState<JobSummary['status'] | null>(null);
  const [jobType, setJobType] = useState<string | null>(null);
  const paging = useCursorPagination(25);
  const jobs = useAdminJobs({
    status: status ?? undefined,
    jobType: jobType ?? undefined,
    cursor: paging.cursor,
    limit: paging.pageSize,
  });
  const retry = useRetryJob();
  const [retrying, setRetrying] = useState<JobSummary | null>(null);
  const [open, setOpen] = useState<JobSummary | null>(null);
  const counts = jobs.data?.counts ?? {};

  const columns: DataTableColumn<JobSummary>[] = [
    {
      id: 'type',
      header: 'Job',
      alwaysVisible: true,
      cell: (j) => (
        <Stack gap={0}>
          <Text size="sm" fw={600} ff="monospace">
            {j.jobType}
          </Text>
          <Text size="xs" c="dimmed">
            {j.progressMessage || j.id.slice(0, 8)}
          </Text>
        </Stack>
      ),
    },
    { id: 'status', header: 'Status', cell: (j) => <StatusBadge status={j.status} size="sm" /> },
    {
      id: 'attempts',
      header: 'Attempts',
      align: 'right',
      cell: (j) => (
        <Text size="sm" style={{ fontVariantNumeric: 'tabular-nums' }}>
          {j.attempts} / {j.maxAttempts}
        </Text>
      ),
    },
    {
      id: 'reason',
      header: 'Last error or dead-letter reason',
      cell: (j) => (
        <Text
          size="xs"
          c={j.status === 'dead' ? 'var(--mantine-color-red-light-color)' : 'dimmed'}
          lineClamp={2}
          maw={360}
        >
          {j.deadLetterReason ?? j.lastError ?? ''}
        </Text>
      ),
    },
    {
      id: 'created',
      header: 'Created',
      cell: (j) => <DateText value={j.createdAt} mode="relative" size="sm" />,
    },
    { id: 'duration', header: 'Duration', defaultHidden: true, cell: (j) => duration(j) },
    {
      id: 'requestedBy',
      header: 'Requested by',
      defaultHidden: true,
      cell: (j) => j.requestedByName ?? 'System',
    },
    {
      id: 'actions',
      header: 'Actions',
      cell: (j) =>
        j.status === 'dead' ? (
          <Button
            size="compact-xs"
            variant="light"
            leftSection={<IconRotateClockwise size={14} aria-hidden />}
            onClick={(e) => {
              e.stopPropagation();
              setRetrying(j);
            }}
            aria-label={`Retry ${j.jobType} job`}
          >
            Retry
          </Button>
        ) : null,
    },
  ];

  return (
    <Stack gap="md">
      <SimpleGrid cols={{ base: 2, md: 4 }} spacing="sm">
        <KpiCard label="Queued" value={String(counts.queued ?? 0)} icon={IconClockPlay} />
        <KpiCard label="Running" value={String(counts.running ?? 0)} icon={IconPlayerPlay} />
        <KpiCard
          label="Succeeded"
          value={String(counts.succeeded ?? 0)}
          icon={IconCircleCheck}
          tone="success"
        />
        <KpiCard
          label="Dead-lettered"
          value={String(counts.dead ?? 0)}
          icon={IconAlertTriangle}
          tone={(counts.dead ?? 0) > 0 ? 'danger' : 'default'}
          hint="Retry after fixing the cause"
        />
      </SimpleGrid>
      <DataTable
        caption="Background jobs"
        storageKey="admin-jobs"
        columns={columns}
        data={jobs.data?.items}
        getRowId={(j) => j.id}
        loading={jobs.isPending}
        fetching={jobs.isFetching}
        error={jobs.error}
        onRetry={() => void jobs.refetch()}
        onRowClick={setOpen}
        toolbar={
          <>
            <Select
              aria-label="Filter by status"
              placeholder="All statuses"
              data={STATUS_OPTIONS}
              value={status}
              onChange={(v) => {
                setStatus(v as JobSummary['status'] | null);
                paging.reset();
              }}
              clearable
              w={180}
            />
            <Select
              aria-label="Filter by job type"
              placeholder="All job types"
              data={jobs.data?.jobTypes ?? []}
              value={jobType}
              onChange={(v) => {
                setJobType(v);
                paging.reset();
              }}
              searchable
              clearable
              w={240}
            />
          </>
        }
        pagination={{
          pageIndex: paging.pageIndex,
          pageSize: paging.pageSize,
          hasPreviousPage: paging.hasPrevious,
          hasNextPage: Boolean(jobs.data?.nextCursor),
          onPreviousPage: paging.previous,
          onNextPage: () => paging.next(jobs.data?.nextCursor),
          onPageSizeChange: paging.setPageSize,
        }}
        empty={{
          icon: IconListCheck,
          title: 'No jobs match',
          description: 'Uploads, syncs, alert runs and retention runs appear here.',
        }}
      />
      <Drawer
        opened={open !== null}
        onClose={() => setOpen(null)}
        position="right"
        size="lg"
        title={open ? open.jobType : 'Job'}
      >
        {open ? (
          <Stack gap="sm">
            <Group gap="xs">
              <StatusBadge status={open.status} />
              <Text size="sm">
                Attempt {open.attempts} of {open.maxAttempts}
              </Text>
            </Group>
            <SimpleGrid cols={2} spacing="xs">
              <Text size="sm" c="dimmed">
                Created
              </Text>
              <DateText value={open.createdAt} mode="datetime" size="sm" />
              <Text size="sm" c="dimmed">
                Started
              </Text>
              <DateText value={open.startedAt} mode="datetime" size="sm" fallback="Not yet" />
              <Text size="sm" c="dimmed">
                Finished
              </Text>
              <DateText value={open.finishedAt} mode="datetime" size="sm" fallback="Not yet" />
              <Text size="sm" c="dimmed">
                Next run
              </Text>
              <DateText value={open.nextRunAt} mode="datetime" size="sm" />
              <Text size="sm" c="dimmed">
                Job id
              </Text>
              <Text size="sm" ff="monospace">
                {open.id}
              </Text>
            </SimpleGrid>
            {open.deadLetterReason || open.lastError ? (
              <>
                <Text size="sm" fw={600}>
                  {open.deadLetterReason ? 'Dead-letter reason' : 'Last error'}
                </Text>
                <Code block>{open.deadLetterReason ?? open.lastError}</Code>
              </>
            ) : null}
            {open.status === 'dead' ? (
              <Group>
                <Button
                  leftSection={<IconRotateClockwise size={16} aria-hidden />}
                  onClick={() => setRetrying(open)}
                >
                  Retry job
                </Button>
              </Group>
            ) : null}
          </Stack>
        ) : null}
      </Drawer>
      <ConfirmDialog
        opened={retrying !== null}
        title="Retry the job"
        message={
          retrying
            ? `${retrying.jobType} runs again with a fresh set of ${retrying.maxAttempts} attempts. The retry is audited.`
            : ''
        }
        confirmLabel="Retry"
        loading={retry.isPending}
        onCancel={() => setRetrying(null)}
        onConfirm={() => {
          if (!retrying) return;
          retry.mutate(retrying.id, {
            onSettled: () => {
              setRetrying(null);
              setOpen(null);
            },
          });
        }}
      />
    </Stack>
  );
}
