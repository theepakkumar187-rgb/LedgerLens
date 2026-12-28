import { Alert, Button, Grid, Group, Paper, SimpleGrid, Stack, Tabs, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import {
  IconAlertTriangle,
  IconChecklist,
  IconFileDescription,
  IconFileText,
  IconHistory,
  IconListDetails,
  IconVersions,
} from '@tabler/icons-react';
import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';

import { ApiError } from '../../api/problem';
import { useSession } from '../../app/auth/sessionContext';
import {
  DateText,
  MoneyText,
  PageHeader,
  PageSkeleton,
  ProblemAlert,
  StatusBadge,
} from '../../components';
import {
  useClauses,
  useConfirmField,
  useContract,
  useContractFields,
  useDocumentPdf,
  useHistory,
  useUpdateField,
  useVersions,
  type Clause,
  type ContractField,
  type SourceBox,
} from './api';
import { parseHighlight } from '../search/api';
import { ClausesPanel, HistoryPanel, VersionTimeline } from './components/ContractTabs';
import { FieldsPanel } from './components/FieldsPanel';
import { PdfViewer, type PdfHighlight } from './components/PdfViewer';
import { RenewalBadge } from './components/RenewalBadge';
import { SummaryPanel } from './components/SummaryPanel';
import { CONTRACT_TYPE_LABELS, DOCUMENT_KIND_LABELS } from './format';

const TABS = ['fields', 'summary', 'clauses', 'versions', 'history'] as const;
type TabKey = (typeof TABS)[number];

function Stat({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <Paper withBorder p="sm" radius="md">
      <Text size="xs" c="dimmed" fw={500} mb={4}>
        {label}
      </Text>
      {children}
    </Paper>
  );
}

export function ContractDetailPage() {
  const { contractId = '' } = useParams();
  const navigate = useNavigate();
  const [search, setSearch] = useSearchParams();
  const { can } = useSession();
  const canEdit = can('contracts:edit');

  const contract = useContract(contractId);
  const fields = useContractFields(contractId);
  const clauses = useClauses(contractId);
  const versions = useVersions(contractId);
  const history = useHistory(contractId);
  const pdf = useDocumentPdf(contract.data?.documentId);
  const update = useUpdateField();
  const confirm = useConfirmField();

  const tabParam = search.get('tab');
  const tab: TabKey = TABS.includes(tabParam as TabKey) ? (tabParam as TabKey) : 'fields';
  const selectedField = search.get('field');
  const [editing, setEditing] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [highlight, setHighlight] = useState<PdfHighlight | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  const fieldList = useMemo(() => fields.data?.items ?? [], [fields.data]);

  useEffect(() => {
    setPage(1);
    setHighlight(null);
    setEditing(null);
  }, [contractId]);

  // Deep link from search and chat: ?page=<n>&hl=<box> opens the page with the passage marked.
  const pageParam = search.get('page');
  const hlParam = search.get('hl');
  useEffect(() => {
    const requested = Number(pageParam);
    if (!pageParam || !Number.isFinite(requested) || requested < 1) return;
    setPage(requested);
    const box = parseHighlight(hlParam);
    setHighlight(box ? { page: requested, bbox: box, label: 'the passage' } : null);
  }, [pageParam, hlParam, contractId]);

  function showQuote(page: number, bbox: SourceBox | null, label: string) {
    setPage(page);
    setHighlight(bbox ? { page, bbox, label } : null);
  }

  // Deep link from the review queue: ?field=<name> selects the field and shows its source.
  useEffect(() => {
    if (!selectedField) return;
    const field = fieldList.find((f) => f.name === selectedField);
    if (!field) return;
    if (field.page && field.bbox) {
      setPage(field.page);
      setHighlight({ page: field.page, bbox: field.bbox, label: field.label });
    } else if (field.proposedPage) {
      setPage(field.proposedPage);
    }
    document.getElementById(`field-${field.name}`)?.scrollIntoView({ block: 'nearest' });
  }, [selectedField, fieldList]);

  function setParam(key: string, value: string | null) {
    const next = new URLSearchParams(search);
    if (value) next.set(key, value);
    else next.delete(key);
    setSearch(next, { replace: true });
  }

  function showFieldSource(field: ContractField) {
    if (!field.page || !field.bbox) return;
    setParam('field', field.name);
    setPage(field.page);
    setHighlight({ page: field.page, bbox: field.bbox, label: field.label });
  }

  function showClauseSource(clause: Clause) {
    if (!clause.page || !clause.bbox) return;
    setPage(clause.page);
    setHighlight({ page: clause.page, bbox: clause.bbox, label: clause.title });
  }

  if (contract.isPending) return <PageSkeleton />;
  if (contract.error) {
    return (
      <>
        <PageHeader title="Contract" />
        <ProblemAlert error={contract.error} onRetry={() => void contract.refetch()} />
      </>
    );
  }
  const c = contract.data;
  const typeLabel = c.contractType
    ? (CONTRACT_TYPE_LABELS[c.contractType] ?? c.contractType)
    : null;

  return (
    <>
      <PageHeader
        title={c.title ?? c.filename}
        badge={
          c.status === 'in_review' ? (
            <StatusBadge status="pending_review" label={`${c.reviewCount} to review`} />
          ) : c.status === 'superseded' ? (
            <StatusBadge status="archived" label="Superseded version" />
          ) : (
            <StatusBadge status="approved" label="Ready" />
          )
        }
        description={
          <Group gap={6} component="span" wrap="wrap">
            <span>{c.vendorName ?? 'Unknown vendor'}</span>
            {typeLabel ? <span aria-hidden>·</span> : null}
            {typeLabel ? <span>{typeLabel}</span> : null}
            <span aria-hidden>·</span>
            <span>{c.departmentName}</span>
            <span aria-hidden>·</span>
            <span>
              {DOCUMENT_KIND_LABELS[c.documentKind ?? ''] ?? 'Document'} {c.versionNo} of{' '}
              {c.versionCount}
            </span>
            {c.contractNumber ? (
              <StatusBadge status="reference" tone="neutral" label={c.contractNumber} size="sm" />
            ) : null}
          </Group>
        }
        actions={
          c.reviewCount > 0 && can('review:read') ? (
            <Button
              component={Link}
              to="/review"
              variant="default"
              leftSection={<IconChecklist size={16} aria-hidden />}
            >
              Review queue
            </Button>
          ) : null
        }
      />

      {!c.isHead ? (
        <Alert
          color="blue"
          variant="light"
          mb="md"
          icon={<IconVersions size={16} aria-hidden />}
          title="You are viewing an earlier version"
        >
          <Group gap="sm">
            <Text size="sm">Later documents in this family change some of these terms.</Text>
            {versions.data?.items.find((v) => v.isHead) ? (
              <Button
                size="compact-sm"
                variant="light"
                onClick={() => {
                  const head = versions.data?.items.find((v) => v.isHead);
                  if (head) navigate(`/contracts/${head.id}`);
                }}
              >
                Open the latest version
              </Button>
            ) : null}
          </Group>
        </Alert>
      ) : null}

      <SimpleGrid cols={{ base: 2, md: 4 }} spacing="sm" mb="md">
        <Stat label="Annual value (effective)">
          <MoneyText value={c.annualValue} fw={600} />
        </Stat>
        <Stat label="Renewal">
          <RenewalBadge
            renewalDate={c.renewalDate}
            termStatus={c.termStatus}
            autoRenew={c.autoRenew}
          />
        </Stat>
        <Stat label="Notice deadline">
          {c.noticeDeadline ? (
            <Stack gap={0}>
              <DateText value={c.noticeDeadline} fw={600} />
              <Text size="xs" c="dimmed">
                {c.noticePeriodDays} days before {c.autoRenew ? 'renewal' : 'the end of term'}
              </Text>
            </Stack>
          ) : (
            <Text size="sm" c="dimmed">
              Not stated
            </Text>
          )}
        </Stat>
        <Stat label="Lowest confidence">
          <Text fw={600}>
            {c.minConfidence !== null && c.minConfidence !== undefined
              ? `${Math.round(c.minConfidence * 100)}%`
              : 'Not available'}
          </Text>
        </Stat>
      </SimpleGrid>

      <Grid gutter="md">
        <Grid.Col span={{ base: 12, lg: 7 }}>
          {pdf.data ? (
            <PdfViewer
              data={pdf.data}
              page={page}
              onPageChange={(p) => {
                setPage(p);
              }}
              highlight={highlight}
              title={c.filename}
            />
          ) : pdf.error ? (
            <ProblemAlert error={pdf.error} onRetry={() => void pdf.refetch()} />
          ) : (
            <Paper withBorder h={560} radius="md" aria-busy aria-label="Loading document" />
          )}
        </Grid.Col>
        <Grid.Col span={{ base: 12, lg: 5 }}>
          <Tabs
            value={tab}
            onChange={(value) => setParam('tab', value === 'fields' ? null : value)}
            keepMounted={false}
          >
            <Tabs.List mb="sm">
              <Tabs.Tab value="fields" leftSection={<IconListDetails size={14} aria-hidden />}>
                Key terms
              </Tabs.Tab>
              <Tabs.Tab value="summary" leftSection={<IconFileDescription size={14} aria-hidden />}>
                Summary
              </Tabs.Tab>
              <Tabs.Tab value="clauses" leftSection={<IconFileText size={14} aria-hidden />}>
                Clauses
              </Tabs.Tab>
              <Tabs.Tab value="versions" leftSection={<IconVersions size={14} aria-hidden />}>
                Versions ({c.versionCount})
              </Tabs.Tab>
              <Tabs.Tab value="history" leftSection={<IconHistory size={14} aria-hidden />}>
                History
              </Tabs.Tab>
            </Tabs.List>
            <Tabs.Panel value="fields">
              {fields.isPending ? (
                <PageSkeleton />
              ) : fields.error ? (
                <ProblemAlert error={fields.error} onRetry={() => void fields.refetch()} />
              ) : (
                <FieldsPanel
                  fields={fieldList}
                  selected={selectedField}
                  canEdit={canEdit}
                  editing={editing}
                  onEdit={(name) => {
                    update.reset();
                    setEditing(name);
                  }}
                  onShowSource={showFieldSource}
                  saving={update.isPending}
                  saveError={update.error}
                  confirming={confirming}
                  onReload={() => {
                    update.reset();
                    void fields.refetch();
                  }}
                  onOpenVersion={(id) => navigate(`/contracts/${id}`)}
                  onShowQuote={showQuote}
                  onSave={(field, value, reason) =>
                    update.mutate(
                      { contractId, field, value, reason },
                      {
                        onSuccess: (saved) => {
                          setEditing(null);
                          notifications.show({
                            color: 'green',
                            message: `${saved.label} saved. The change is in the history.`,
                          });
                        },
                      },
                    )
                  }
                  onConfirm={(field) => {
                    setConfirming(field.name);
                    confirm.mutate(
                      { contractId, field },
                      {
                        onSettled: () => setConfirming(null),
                        onSuccess: () =>
                          notifications.show({
                            color: 'green',
                            message: `${field.label} confirmed.`,
                          }),
                        onError: (error) =>
                          notifications.show({
                            color:
                              error instanceof ApiError && error.kind === 'conflict'
                                ? 'yellow'
                                : 'red',
                            icon: <IconAlertTriangle size={16} aria-hidden />,
                            title: 'Not confirmed',
                            message:
                              error instanceof ApiError && error.kind === 'conflict'
                                ? 'The value changed after you opened it. The latest value is now shown.'
                                : 'The value could not be confirmed. Try again.',
                          }),
                      },
                    );
                  }}
                />
              )}
            </Tabs.Panel>
            <Tabs.Panel value="summary">
              <SummaryPanel
                contractId={contractId}
                canGenerate={can('contracts:summarize')}
                onShowSource={showQuote}
              />
            </Tabs.Panel>
            <Tabs.Panel value="clauses">
              <ClausesPanel
                clauses={clauses.data?.items}
                loading={clauses.isPending}
                error={clauses.error}
                onRetry={() => void clauses.refetch()}
                onShowSource={showClauseSource}
              />
            </Tabs.Panel>
            <Tabs.Panel value="versions">
              <VersionTimeline
                versions={versions.data?.items}
                currentId={contractId}
                loading={versions.isPending}
                error={versions.error}
                onRetry={() => void versions.refetch()}
                onOpen={(id) => navigate(`/contracts/${id}?tab=versions`)}
              />
            </Tabs.Panel>
            <Tabs.Panel value="history">
              <HistoryPanel
                entries={history.data?.items}
                fields={fieldList}
                loading={history.isPending}
                error={history.error}
                onRetry={() => void history.refetch()}
              />
            </Tabs.Panel>
          </Tabs>
        </Grid.Col>
      </Grid>
    </>
  );
}
