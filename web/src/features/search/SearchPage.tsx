import {
  Anchor,
  Badge,
  Button,
  Card,
  Group,
  Kbd,
  List,
  Paper,
  SegmentedControl,
  Select,
  SimpleGrid,
  Skeleton,
  Stack,
  Text,
  TextInput,
  Title,
  Tooltip,
} from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import {
  IconAdjustmentsHorizontal,
  IconFileText,
  IconFilterOff,
  IconSearch,
  IconTable,
} from '@tabler/icons-react';
import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';

import { useSession } from '../../app/auth/sessionContext';
import { DateText, EmptyState, PageHeader, ProblemAlert, StatusBadge } from '../../components';
import { CONTRACT_TYPE_LABELS } from '../contracts/format';
import {
  DOCUMENT_TYPE_LABELS,
  SECTION_KIND_LABELS,
  documentLink,
  useSearch,
  type SearchHit,
  type SearchParams,
} from './api';
import classes from './Search.module.css';
import { SnippetText } from './SnippetText';

const FILTER_KEYS = [
  'departmentId',
  'documentType',
  'contractType',
  'vendor',
  'dateFrom',
  'dateTo',
  'uploadedFrom',
  'uploadedTo',
  'sectionKind',
  'chunkKind',
] as const;
type FilterKey = (typeof FILTER_KEYS)[number];

function toOptions(labels: Record<string, string>) {
  return Object.entries(labels).map(([value, label]) => ({ value, label }));
}

function HitCard({ hit }: { hit: SearchHit }) {
  const link = documentLink(hit, hit.page, hit.highlight);
  const title = hit.title ?? hit.filename;
  return (
    <Paper withBorder p="md" radius="md" className={classes.hit} data-testid="search-hit">
      <Stack gap={6}>
        <Group justify="space-between" wrap="nowrap" align="flex-start">
          <Stack gap={2} style={{ minWidth: 0 }}>
            <Anchor component={Link} to={link} className={classes.title} fw={600} size="md">
              {title}
            </Anchor>
            <Group gap={6} wrap="wrap">
              <StatusBadge
                status={hit.documentType}
                tone="info"
                label={(DOCUMENT_TYPE_LABELS[hit.documentType] ?? 'Documents').replace(/s$/, '')}
                size="sm"
              />
              {hit.kind === 'table' ? (
                <StatusBadge status="table" tone="neutral" label="Table" size="sm" />
              ) : null}
              <Text size="xs" c="dimmed">
                {hit.vendorName ?? 'Unknown vendor'}
              </Text>
              <Text size="xs" c="dimmed" aria-hidden>
                ·
              </Text>
              <Text size="xs" c="dimmed">
                {hit.departmentName}
              </Text>
              {hit.documentDate ? (
                <>
                  <Text size="xs" c="dimmed" aria-hidden>
                    ·
                  </Text>
                  <DateText value={hit.documentDate} size="xs" c="dimmed" />
                </>
              ) : null}
            </Group>
          </Stack>
          <Button
            component={Link}
            to={link}
            size="compact-sm"
            variant="light"
            leftSection={<IconFileText size={14} aria-hidden />}
            aria-label={`Open ${title} at page ${hit.page}`}
          >
            Page {hit.page}
          </Button>
        </Group>
        {hit.sectionTitle ? (
          <Text size="xs" fw={500} c="dimmed" lineClamp={1}>
            {hit.sectionTitle}
          </Text>
        ) : null}
        <SnippetText segments={hit.snippet} />
        <Text size="xs" c="dimmed">
          {hit.filename}
        </Text>
      </Stack>
    </Paper>
  );
}

function SearchTips() {
  return (
    <Card>
      <EmptyState
        icon={IconSearch}
        title="Search your documents"
        description={
          <Stack gap={6} align="center">
            <span>
              Results only include documents your role and departments can see. Press{' '}
              <Kbd size="xs">⌘K</Kbd> anywhere to jump here.
            </span>
            <List size="sm" spacing={2} ta="left">
              <List.Item>
                <code>&quot;notice of non-renewal&quot;</code> finds the exact phrase
              </List.Item>
              <List.Item>
                <code>liability OR indemnity</code> finds either word
              </List.Item>
              <List.Item>
                <code>fee -amendment</code> leaves out passages with a word
              </List.Item>
            </List>
          </Stack>
        }
      />
    </Card>
  );
}

export function SearchPage() {
  const [params, setParams] = useSearchParams();
  const { me } = useSession();
  const q = params.get('q') ?? '';
  const mode = params.get('mode') === 'hybrid' ? 'hybrid' : 'keyword';
  const [value, setValue] = useState(q);
  const [vendor, setVendor] = useState(params.get('vendor') ?? '');
  const [debouncedVendor] = useDebouncedValue(vendor, 350);
  useEffect(() => setValue(q), [q]);

  function setParam(key: string, next: string | null) {
    const copy = new URLSearchParams(params);
    if (next) copy.set(key, next);
    else copy.delete(key);
    setParams(copy, { replace: key !== 'q' });
  }

  useEffect(() => {
    if ((params.get('vendor') ?? '') !== debouncedVendor.trim()) {
      setParam('vendor', debouncedVendor.trim() || null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedVendor]);

  const query = useMemo(() => {
    const out: Record<string, string | number> = { q, mode, limit: 20 };
    for (const key of FILTER_KEYS) {
      const v = params.get(key);
      if (v) out[key] = v;
    }
    return out as unknown as Omit<SearchParams, 'cursor'>;
  }, [params, q, mode]);

  const search = useSearch(query);
  const pages = search.data?.pages ?? [];
  const hits = pages.flatMap((p) => p.items);
  const facets = pages[0]?.facets;
  const active = FILTER_KEYS.filter((k) => params.get(k)).length;

  const departmentOptions = useMemo(() => {
    const seen = new Map<string, string>();
    for (const d of me.departments) seen.set(d.id, d.name);
    for (const d of facets?.departments ?? []) seen.set(d.id, d.name);
    return [...seen.entries()].map(([id, name]) => {
      const count = facets?.departments.find((f) => f.id === id)?.count;
      return { value: id, label: count !== undefined ? `${name} (${count})` : name };
    });
  }, [me.departments, facets]);

  const typeOptions = toOptions(DOCUMENT_TYPE_LABELS).map((o) => {
    const count = facets?.documentTypes[o.value];
    return { ...o, label: count ? `${o.label} (${count})` : o.label };
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setParam('q', value.trim() || null);
  };

  function clearFilters() {
    const copy = new URLSearchParams();
    if (q) copy.set('q', q);
    if (mode === 'hybrid') copy.set('mode', mode);
    setVendor('');
    setParams(copy, { replace: true });
  }

  const dateInput = (key: FilterKey, label: string) => (
    <TextInput
      type="date"
      label={label}
      size="xs"
      value={params.get(key) ?? ''}
      onChange={(e) => setParam(key, e.currentTarget.value || null)}
    />
  );

  return (
    <>
      <PageHeader
        title="Search"
        description="Find words and passages across every contract and invoice you are allowed to see. Each result opens the page it was found on."
      />
      <Card mb="md" padding="md">
        <form role="search" onSubmit={submit} aria-label="Search documents">
          <Group gap="xs" wrap="wrap" align="flex-end">
            <TextInput
              style={{ flex: '1 1 360px' }}
              value={value}
              onChange={(e) => setValue(e.currentTarget.value)}
              placeholder='For example: "notice of non-renewal" or liability cap'
              aria-label="Search terms"
              leftSection={<IconSearch size={16} aria-hidden />}
              data-autofocus
            />
            <Tooltip label="Also show passages with a similar meaning that do not contain the words">
              <SegmentedControl
                aria-label="Search mode"
                value={mode}
                onChange={(next) => setParam('mode', next === 'hybrid' ? 'hybrid' : null)}
                data={[
                  { value: 'keyword', label: 'Exact words' },
                  { value: 'hybrid', label: 'Words and meaning' },
                ]}
              />
            </Tooltip>
            <Button type="submit" leftSection={<IconSearch size={16} aria-hidden />}>
              Search
            </Button>
          </Group>
        </form>
      </Card>

      <div className={classes.layout}>
        <Card className={classes.filters} padding="md" component="aside" aria-label="Filters">
          <Group justify="space-between" mb="sm">
            <Group gap={6}>
              <IconAdjustmentsHorizontal size={16} aria-hidden />
              <Title order={2} size="h5">
                Filters
              </Title>
              {active ? (
                <Badge size="sm" variant="filled" aria-label={`${active} filters applied`}>
                  {active}
                </Badge>
              ) : null}
            </Group>
            {active ? (
              <Button
                size="compact-xs"
                variant="subtle"
                leftSection={<IconFilterOff size={14} aria-hidden />}
                onClick={clearFilters}
              >
                Clear
              </Button>
            ) : null}
          </Group>
          <Stack gap="sm">
            <Select
              label="Department"
              size="xs"
              clearable
              placeholder="All your departments"
              data={departmentOptions}
              value={params.get('departmentId')}
              onChange={(v) => setParam('departmentId', v)}
            />
            <Select
              label="Document type"
              size="xs"
              clearable
              placeholder="Any type"
              data={typeOptions}
              value={params.get('documentType')}
              onChange={(v) => setParam('documentType', v)}
            />
            <Select
              label="Contract type"
              size="xs"
              clearable
              placeholder="Any contract type"
              data={toOptions(CONTRACT_TYPE_LABELS)}
              value={params.get('contractType')}
              onChange={(v) => setParam('contractType', v)}
            />
            <TextInput
              label="Vendor"
              size="xs"
              placeholder="Part of a vendor name"
              value={vendor}
              onChange={(e) => setVendor(e.currentTarget.value)}
            />
            <SimpleGrid cols={2} spacing="xs">
              {dateInput('dateFrom', 'Dated from')}
              {dateInput('dateTo', 'Dated to')}
              {dateInput('uploadedFrom', 'Uploaded from')}
              {dateInput('uploadedTo', 'Uploaded to')}
            </SimpleGrid>
            <Select
              label="Part of the document"
              size="xs"
              clearable
              placeholder="Anywhere"
              data={toOptions(SECTION_KIND_LABELS)}
              value={params.get('sectionKind')}
              onChange={(v) => setParam('sectionKind', v)}
            />
            <div>
              <Text size="xs" fw={500} mb={4} id="chunk-kind-label">
                Content
              </Text>
              <SegmentedControl
                fullWidth
                size="xs"
                aria-labelledby="chunk-kind-label"
                value={params.get('chunkKind') ?? 'any'}
                onChange={(v) => setParam('chunkKind', v === 'any' ? null : v)}
                data={[
                  { value: 'any', label: 'All' },
                  { value: 'text', label: 'Text' },
                  {
                    value: 'table',
                    label: (
                      <Group gap={4} justify="center" wrap="nowrap">
                        <IconTable size={12} aria-hidden />
                        <span>Tables</span>
                      </Group>
                    ),
                  },
                ]}
              />
            </div>
          </Stack>
        </Card>

        <section aria-label="Search results" aria-busy={search.isFetching}>
          {!q ? (
            <SearchTips />
          ) : search.error ? (
            <ProblemAlert error={search.error} onRetry={() => void search.refetch()} />
          ) : search.isPending ? (
            <Stack gap="sm">
              {[0, 1, 2].map((i) => (
                <Skeleton key={i} height={120} radius="md" />
              ))}
            </Stack>
          ) : hits.length === 0 ? (
            <Card>
              <EmptyState
                icon={IconSearch}
                title={`No results for "${q}"`}
                description={
                  active
                    ? 'Nothing matches with these filters. Clear some filters or try other words.'
                    : 'Try other words, fewer words, or "Words and meaning" to include passages that say the same thing differently.'
                }
                action={
                  active ? (
                    <Button variant="light" onClick={clearFilters}>
                      Clear filters
                    </Button>
                  ) : undefined
                }
              />
            </Card>
          ) : (
            <Stack gap="sm">
              <Text size="sm" c="dimmed" aria-live="polite" data-testid="search-summary">
                {facets?.totalCapped ? 'More than ' : ''}
                {facets?.total ?? hits.length} matching passages
                {params.get('mode') === 'hybrid' ? ', plus related passages' : ''}
              </Text>
              {hits.map((hit) => (
                <HitCard key={hit.chunkId} hit={hit} />
              ))}
              {search.hasNextPage ? (
                <Group justify="center">
                  <Button
                    variant="default"
                    loading={search.isFetchingNextPage}
                    onClick={() => void search.fetchNextPage()}
                  >
                    Show more results
                  </Button>
                </Group>
              ) : null}
            </Stack>
          )}
        </section>
      </div>
    </>
  );
}
