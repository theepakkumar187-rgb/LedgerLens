import {
  Alert,
  Anchor,
  Badge,
  Button,
  Drawer,
  FileInput,
  Group,
  Modal,
  Select,
  Stack,
  Table,
  Tabs,
  TagsInput,
  Text,
  TextInput,
  Title,
} from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import {
  IconBuildingStore,
  IconCheck,
  IconFileImport,
  IconGitMerge,
  IconPlus,
  IconSearch,
  IconX,
} from '@tabler/icons-react';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';

import { describeProblem } from '../../api/problem';
import { useSession } from '../../app/auth/sessionContext';
import {
  DataTable,
  DateText,
  EmptyState,
  MoneyText,
  PageHeader,
  ProblemAlert,
  StatusBadge,
  useCursorPagination,
  type DataTableColumn,
} from '../../components';
import { useContracts } from '../contracts/api';
import { useInvoices } from '../invoices/api';
import {
  useAcceptProposal,
  useCreateVendor,
  useImportVendors,
  useMergeVendor,
  useProposals,
  useRejectProposal,
  useVendor,
  useVendors,
  type Proposal,
  type Vendor,
} from './api';

const SOURCE_LABELS: Record<string, string> = {
  import: 'Vendor master',
  manual: 'Added by hand',
  invoice: 'From an invoice',
  budget: 'From the budget',
  contract: 'From a contract',
};

function ImportModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const mutation = useImportVendors();
  const result = mutation.data;
  return (
    <Modal
      opened={opened}
      onClose={() => {
        mutation.reset();
        setFile(null);
        onClose();
      }}
      title="Import vendor master"
      styles={{ title: { fontWeight: 600 } }}
    >
      <Stack gap="md">
        <Text size="sm">
          A CSV or XLSX file with a vendor name column, and optionally aliases (separated by ;),
          country and VAT number. Existing vendors are kept; new names and aliases are added.
        </Text>
        <FileInput
          label="File"
          placeholder="Choose a CSV or XLSX file"
          accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          value={file}
          onChange={setFile}
          clearable
        />
        {mutation.error ? <ProblemAlert error={mutation.error} /> : null}
        {result ? (
          <Alert color={result.errors.length ? 'yellow' : 'teal'} variant="light" role="status">
            {result.created} vendors created, {result.existing} already known, {result.aliasesAdded}{' '}
            aliases added.
            {result.errors.length ? (
              <Stack gap={2} mt={4}>
                {result.errors.slice(0, 10).map((e) => (
                  <Text size="xs" key={`${String(e.row)}-${String(e.detail)}`}>
                    Row {String(e.row)}: {String(e.detail)}
                  </Text>
                ))}
              </Stack>
            ) : null}
          </Alert>
        ) : null}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Close
          </Button>
          <Button
            disabled={!file}
            loading={mutation.isPending}
            onClick={() => file && mutation.mutate(file)}
            leftSection={<IconFileImport size={16} aria-hidden />}
          >
            Import
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function CreateModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const [name, setName] = useState('');
  const [country, setCountry] = useState('');
  const [aliases, setAliases] = useState<string[]>([]);
  const mutation = useCreateVendor();
  const problem = mutation.error ? describeProblem(mutation.error) : null;
  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title="Add vendor"
      styles={{ title: { fontWeight: 600 } }}
    >
      <Stack gap="sm">
        <TextInput
          label="Legal name"
          required
          value={name}
          onChange={(e) => setName(e.currentTarget.value)}
          error={problem?.message}
          data-autofocus
        />
        <TextInput
          label="Country"
          description="Two-letter code, for example GB"
          maxLength={2}
          value={country}
          onChange={(e) => setCountry(e.currentTarget.value.toUpperCase())}
        />
        <TagsInput
          label="Aliases"
          description="Other spellings seen on invoices. Press Enter after each."
          value={aliases}
          onChange={setAliases}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={!name.trim()}
            loading={mutation.isPending}
            onClick={() =>
              mutation.mutate(
                { name: name.trim(), country: country || null, aliases },
                {
                  onSuccess: () => {
                    setName('');
                    setCountry('');
                    setAliases([]);
                    onClose();
                  },
                },
              )
            }
          >
            Add vendor
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function VendorDrawer({ id, onClose }: { id: string | null; onClose: () => void }) {
  const { can } = useSession();
  const query = useVendor(id);
  const vendor = query.data;
  const [mergeSearch, setMergeSearch] = useState('');
  const [debounced] = useDebouncedValue(mergeSearch, 250);
  const [source, setSource] = useState<string | null>(null);
  const candidates = useVendors({ q: debounced || undefined, limit: 20 });
  const merge = useMergeVendor();
  const contracts = useContracts({ vendor: vendor?.name ?? '-', limit: 10 });
  const invoices = useInvoices(
    { vendorId: vendor?.id, limit: 10 },
    Boolean(vendor) && can('invoices:read'),
  );

  return (
    <Drawer
      opened={Boolean(id)}
      onClose={onClose}
      position="right"
      size="lg"
      title={
        <Title order={2} fz="lg">
          {vendor?.name ?? 'Vendor'}
        </Title>
      }
    >
      {query.error ? <ProblemAlert error={query.error} /> : null}
      {vendor ? (
        <Stack gap="md">
          <Group gap="xs">
            <StatusBadge status={vendor.status} />
            <Badge variant="light" color="gray" radius="sm">
              {SOURCE_LABELS[vendor.source] ?? vendor.source}
            </Badge>
            {vendor.country ? (
              <Badge variant="light" color="gray" radius="sm">
                {vendor.country}
              </Badge>
            ) : null}
          </Group>
          {vendor.taxId ? <Text size="sm">VAT number: {vendor.taxId}</Text> : null}
          <Stack gap={4}>
            <Text size="sm" fw={600}>
              Aliases
            </Text>
            {vendor.aliases.length === 0 ? (
              <Text size="sm" c="dimmed">
                No aliases. Names close to this vendor appear as match proposals.
              </Text>
            ) : (
              <Group gap={6}>
                {vendor.aliases.map((a) => (
                  <Badge key={a.id} variant="light" radius="sm" color="gray" tt="none">
                    {a.alias}
                  </Badge>
                ))}
              </Group>
            )}
          </Stack>

          <Stack gap={4}>
            <Text size="sm" fw={600}>
              Contracts
            </Text>
            {(contracts.data?.items ?? []).length === 0 ? (
              <Text size="sm" c="dimmed">
                No contracts with this vendor name.
              </Text>
            ) : (
              (contracts.data?.items ?? []).map((c) => (
                <Group key={c.id} justify="space-between">
                  <Anchor component={Link} to={`/contracts/${c.id}`} size="sm">
                    {c.title ?? c.filename}
                  </Anchor>
                  <MoneyText value={c.annualValue} size="sm" />
                </Group>
              ))
            )}
          </Stack>

          {can('invoices:read') ? (
            <Stack gap={4}>
              <Text size="sm" fw={600}>
                Recent invoices
              </Text>
              {(invoices.data?.items ?? []).length === 0 ? (
                <Text size="sm" c="dimmed">
                  No invoices matched to this vendor.
                </Text>
              ) : (
                <Table fz="sm" verticalSpacing={4}>
                  <Table.Tbody>
                    {(invoices.data?.items ?? []).map((i) => (
                      <Table.Tr key={i.id}>
                        <Table.Td>
                          <Anchor component={Link} to={`/invoices/${i.id}`} size="sm">
                            {i.invoiceNumber}
                          </Anchor>
                        </Table.Td>
                        <Table.Td>
                          <DateText value={i.invoiceDate} size="sm" />
                        </Table.Td>
                        <Table.Td ta="right">
                          <MoneyText value={i.netAmount} size="sm" />
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              )}
            </Stack>
          ) : null}

          {can('vendors:manage') && vendor.status === 'active' ? (
            <Stack gap="xs">
              <Text size="sm" fw={600}>
                Merge a duplicate into this vendor
              </Text>
              <Text size="xs" c="dimmed">
                The other vendor&apos;s aliases move here and its name becomes an alias. It is kept
                as merged, never deleted.
              </Text>
              <Group align="flex-end" gap="xs">
                <Select
                  label="Duplicate vendor"
                  searchable
                  searchValue={mergeSearch}
                  onSearchChange={setMergeSearch}
                  data={(candidates.data?.items ?? [])
                    .filter((v) => v.id !== vendor.id)
                    .map((v) => ({ value: v.id, label: v.name }))}
                  value={source}
                  onChange={setSource}
                  style={{ flex: 1 }}
                  nothingFoundMessage="No vendors found"
                />
                <Button
                  leftSection={<IconGitMerge size={16} aria-hidden />}
                  disabled={!source}
                  loading={merge.isPending}
                  onClick={() =>
                    source &&
                    merge.mutate(
                      { target: vendor, sourceVendorId: source },
                      {
                        onSuccess: () => setSource(null),
                        onError: (err) => {
                          const problem = describeProblem(err);
                          notifications.show({
                            color: 'red',
                            title: problem.title,
                            message: problem.message,
                          });
                        },
                      },
                    )
                  }
                >
                  Merge
                </Button>
              </Group>
            </Stack>
          ) : null}
        </Stack>
      ) : null}
    </Drawer>
  );
}

function ProposalsPanel() {
  const { can } = useSession();
  const [status, setStatus] = useState<'pending' | 'accepted' | 'rejected'>('pending');
  const query = useProposals(status);
  const accept = useAcceptProposal();
  const reject = useRejectProposal();
  const manage = can('vendors:manage');
  const columns: DataTableColumn<Proposal>[] = [
    {
      id: 'alias',
      header: 'Name as printed',
      alwaysVisible: true,
      cell: (p) => (
        <Stack gap={0}>
          <Text size="sm" fw={600}>
            {p.alias}
          </Text>
          <Text size="xs" c="dimmed">
            Seen {p.occurrences} time{p.occurrences === 1 ? '' : 's'} on{' '}
            {p.sourceType === 'invoice' ? 'invoices' : p.sourceType}
          </Text>
        </Stack>
      ),
    },
    {
      id: 'vendor',
      header: 'Proposed match',
      cell: (p) =>
        p.vendorName ?? (
          <Text size="sm" c="dimmed">
            New vendor
          </Text>
        ),
    },
    { id: 'score', header: 'Similarity', align: 'right', cell: (p) => `${Math.round(p.score)}%` },
    {
      id: 'created',
      header: 'First seen',
      cell: (p) => <DateText value={p.createdAt} size="sm" />,
    },
    {
      id: 'status',
      header: 'Status',
      cell: (p) => (
        <StatusBadge status={p.status === 'accepted' ? 'confirmed' : p.status} size="sm" />
      ),
    },
    {
      id: 'actions',
      header: 'Actions',
      align: 'right',
      alwaysVisible: true,
      cell: (p) =>
        manage && p.status === 'pending' ? (
          <Group gap={6} justify="flex-end" wrap="nowrap">
            <Button
              size="compact-sm"
              variant="default"
              leftSection={<IconX size={14} aria-hidden />}
              loading={reject.isPending && reject.variables?.id === p.id}
              onClick={() => reject.mutate(p)}
              aria-label={`Reject match for ${p.alias}`}
            >
              Reject
            </Button>
            <Button
              size="compact-sm"
              leftSection={<IconCheck size={14} aria-hidden />}
              loading={accept.isPending && accept.variables?.proposal.id === p.id}
              onClick={() => accept.mutate({ proposal: p })}
              aria-label={
                p.vendorName ? `Accept ${p.alias} as ${p.vendorName}` : `Create vendor ${p.alias}`
              }
            >
              {p.vendorName ? 'Accept' : 'Create vendor'}
            </Button>
          </Group>
        ) : null,
    },
  ];
  return (
    <DataTable<Proposal>
      caption="Vendor match proposals"
      columns={columns}
      data={query.data?.items}
      loading={query.isPending}
      error={query.error}
      onRetry={() => void query.refetch()}
      getRowId={(p) => p.id}
      storageKey="vendor-proposals"
      empty={{
        icon: IconCheck,
        title: status === 'pending' ? 'No names waiting' : 'Nothing here yet',
        description:
          'Vendor names on invoices and budgets that are close to, but not exactly, a known vendor appear here for a person to confirm.',
      }}
      toolbar={
        <Select
          size="xs"
          w={170}
          aria-label="Proposal status"
          data={[
            { value: 'pending', label: 'Waiting' },
            { value: 'accepted', label: 'Accepted' },
            { value: 'rejected', label: 'Rejected' },
          ]}
          value={status}
          onChange={(v) => setStatus((v as typeof status) ?? 'pending')}
          allowDeselect={false}
        />
      }
    />
  );
}

function VendorList({ onOpen }: { onOpen: (id: string) => void }) {
  const [q, setQ] = useState('');
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [status, setStatus] = useState<'active' | 'merged'>('active');
  const pages = useCursorPagination(25);
  const query = useVendors({
    q: debouncedQ.trim() || undefined,
    status,
    limit: pages.pageSize,
    cursor: pages.cursor ?? undefined,
  });
  const columns: DataTableColumn<Vendor>[] = [
    {
      id: 'name',
      header: 'Vendor',
      alwaysVisible: true,
      cell: (v) => (
        <Text size="sm" fw={600}>
          {v.name}
        </Text>
      ),
    },
    { id: 'country', header: 'Country', cell: (v) => v.country ?? '' },
    { id: 'aliases', header: 'Aliases', align: 'right', cell: (v) => v.aliasCount },
    {
      id: 'pending',
      header: 'Open proposals',
      align: 'right',
      cell: (v) =>
        v.pendingProposals ? (
          <Badge color="yellow" variant="light" radius="sm">
            {v.pendingProposals}
          </Badge>
        ) : (
          0
        ),
    },
    { id: 'source', header: 'Source', cell: (v) => SOURCE_LABELS[v.source] ?? v.source },
    { id: 'tax', header: 'VAT number', defaultHidden: true, cell: (v) => v.taxId ?? '' },
    {
      id: 'updated',
      header: 'Updated',
      defaultHidden: true,
      cell: (v) => <DateText value={v.updatedAt} mode="relative" size="sm" />,
    },
  ];
  return (
    <DataTable<Vendor>
      caption="Vendors"
      columns={columns}
      data={query.data?.items}
      loading={query.isPending}
      fetching={query.isFetching}
      error={query.error}
      onRetry={() => void query.refetch()}
      getRowId={(v) => v.id}
      storageKey="vendors"
      onRowClick={(v) => onOpen(v.id)}
      empty={{
        icon: IconBuildingStore,
        title: q ? 'No vendors match' : 'No vendors yet',
        description: q
          ? 'Try another spelling; aliases are searched too.'
          : 'Import your vendor master, or vendors are proposed from invoices as they arrive.',
      }}
      toolbar={
        <Group gap="xs">
          <TextInput
            size="xs"
            w={260}
            placeholder="Search names and aliases"
            aria-label="Search vendors"
            leftSection={<IconSearch size={14} aria-hidden />}
            value={q}
            onChange={(e) => {
              setQ(e.currentTarget.value);
              pages.reset();
            }}
          />
          <Select
            size="xs"
            w={140}
            aria-label="Vendor status"
            data={[
              { value: 'active', label: 'Active' },
              { value: 'merged', label: 'Merged' },
            ]}
            value={status}
            onChange={(v) => {
              setStatus((v as 'active' | 'merged') ?? 'active');
              pages.reset();
            }}
            allowDeselect={false}
          />
        </Group>
      }
      pagination={{
        pageIndex: pages.pageIndex,
        pageSize: pages.pageSize,
        hasPreviousPage: pages.hasPrevious,
        hasNextPage: Boolean(query.data?.nextCursor),
        onPreviousPage: pages.previous,
        onNextPage: () => pages.next(query.data?.nextCursor),
        onPageSizeChange: pages.setPageSize,
      }}
    />
  );
}

export function VendorsPage() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const tab = params.get('tab') === 'proposals' ? 'proposals' : 'vendors';
  const [openId, setOpenId] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const [creating, setCreating] = useState(false);
  const pending = useProposals('pending');
  const pendingCount = pending.data?.pending ?? 0;

  return (
    <>
      <PageHeader
        title="Vendors"
        description="The vendor master used to match invoices, budgets and contracts. Close but unconfirmed names wait as proposals; nothing is merged without a person."
        actions={
          can('vendors:manage') ? (
            <>
              <Button
                variant="default"
                leftSection={<IconPlus size={16} aria-hidden />}
                onClick={() => setCreating(true)}
              >
                Add vendor
              </Button>
              <Button
                leftSection={<IconFileImport size={16} aria-hidden />}
                onClick={() => setImporting(true)}
              >
                Import vendor master
              </Button>
            </>
          ) : null
        }
      />
      <Tabs
        value={tab}
        onChange={(value) => setParams(value === 'proposals' ? { tab: 'proposals' } : {})}
        keepMounted={false}
      >
        <Tabs.List mb="md">
          <Tabs.Tab value="vendors">Vendors</Tabs.Tab>
          <Tabs.Tab
            value="proposals"
            rightSection={
              pendingCount ? (
                <Badge
                  size="xs"
                  color="yellow"
                  variant="filled"
                  circle
                  aria-label={`${pendingCount} waiting`}
                >
                  {pendingCount}
                </Badge>
              ) : null
            }
          >
            Match proposals
          </Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="vendors">
          <VendorList onOpen={setOpenId} />
        </Tabs.Panel>
        <Tabs.Panel value="proposals">
          {pending.error ? (
            <EmptyState icon={IconX} title="Proposals unavailable" description="Try again later." />
          ) : (
            <ProposalsPanel />
          )}
        </Tabs.Panel>
      </Tabs>
      <VendorDrawer id={openId} onClose={() => setOpenId(null)} />
      <ImportModal opened={importing} onClose={() => setImporting(false)} />
      <CreateModal opened={creating} onClose={() => setCreating(false)} />
    </>
  );
}
