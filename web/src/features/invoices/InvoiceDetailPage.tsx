import {
  Alert,
  Anchor,
  Button,
  Card,
  Grid,
  Group,
  Stack,
  Table,
  Text,
  ThemeIcon,
  Title,
  Tooltip,
  UnstyledButton,
} from '@mantine/core';
import { IconAlertTriangle, IconCheck, IconFileSearch, IconX } from '@tabler/icons-react';
import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';

import { useSession } from '../../app/auth/sessionContext';
import {
  ConfidenceBadge,
  DateText,
  MoneyText,
  PageHeader,
  PageSkeleton,
  ProblemAlert,
  StatusBadge,
} from '../../components';
import { reasonLabel } from '../allocations/api';
import { useDocumentPdf } from '../contracts/api';
import { PdfViewer, type PdfHighlight } from '../contracts/components/PdfViewer';
import { ExceptionDrawer } from '../exceptions/ExceptionDrawer';
import { CHECK_LABELS, INVOICE_STATUS, KIND_LABELS, useInvoice, type InvoiceDetail } from './api';

const SOURCE_LABELS: Record<string, string> = {
  vendor_name: 'Vendor',
  invoice_number: 'Invoice number',
  invoice_date: 'Invoice date',
  total: 'Total',
  project_code: 'Project code',
  document_kind: 'Document kind',
};

function SourceButton({
  invoice,
  field,
  onShow,
}: {
  invoice: InvoiceDetail;
  field: string;
  onShow: (highlight: PdfHighlight) => void;
}) {
  const source = invoice.sources[field];
  if (!source) return null;
  if (!source.verified || !source.bbox || !source.page) {
    return (
      <Tooltip label="The quote was not found on the page">
        <ThemeIcon
          size={18}
          radius="xl"
          color="yellow"
          variant="light"
          aria-label="Source not verified"
        >
          <IconAlertTriangle size={12} aria-hidden />
        </ThemeIcon>
      </Tooltip>
    );
  }
  const page = source.page;
  const bbox = source.bbox;
  return (
    <Tooltip label={`Show source on page ${page}`}>
      <UnstyledButton
        aria-label={`Show the source of ${SOURCE_LABELS[field] ?? field} on page ${page}`}
        onClick={() => onShow({ page, bbox, label: SOURCE_LABELS[field] ?? field })}
      >
        <ThemeIcon size={18} radius="xl" color="teal" variant="light" aria-hidden>
          <IconFileSearch size={12} />
        </ThemeIcon>
      </UnstyledButton>
    </Tooltip>
  );
}

function Field({
  label,
  children,
  source,
}: {
  label: string;
  children: React.ReactNode;
  source?: React.ReactNode;
}) {
  return (
    <Group justify="space-between" wrap="nowrap" gap="sm" align="flex-start">
      <Text size="sm" c="dimmed" w={130}>
        {label}
      </Text>
      <Group gap={6} wrap="nowrap" style={{ flex: 1 }} justify="flex-end">
        <Text size="sm" ta="right" component="div">
          {children}
        </Text>
        {source}
      </Group>
    </Group>
  );
}

export function InvoiceDetailPage() {
  const { invoiceId = '' } = useParams();
  const { can } = useSession();
  const query = useInvoice(invoiceId);
  const invoice = query.data;
  const pdf = useDocumentPdf(invoice?.documentId);
  const [page, setPage] = useState(1);
  const [highlight, setHighlight] = useState<PdfHighlight | null>(null);
  const [reviewing, setReviewing] = useState(false);

  if (query.isPending) return <PageSkeleton />;
  if (query.error || !invoice) {
    return <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />;
  }
  const status = INVOICE_STATUS[invoice.status] ?? {
    label: invoice.status,
    status: invoice.status,
  };
  const show = (h: PdfHighlight) => {
    setHighlight(h);
    setPage(h.page);
  };
  const allocation = invoice.allocation;

  return (
    <>
      <PageHeader
        title={`${KIND_LABELS[invoice.documentKind] ?? 'Invoice'} ${invoice.invoiceNumber ?? ''}`.trim()}
        badge={<StatusBadge status={status.status} label={status.label} />}
        description={`${invoice.vendorMasterName ?? invoice.vendorName ?? 'Unknown vendor'} · ${invoice.departmentName} · ${invoice.filename}`}
        actions={
          <Button component={Link} to="/invoices" variant="default">
            Back to invoices
          </Button>
        }
      />
      {invoice.status === 'duplicate' && invoice.duplicateOf ? (
        <Alert color="yellow" variant="light" mb="md" title="Duplicate">
          The same vendor already sent invoice {invoice.invoiceNumber}.{' '}
          <Anchor component={Link} to={`/invoices/${invoice.duplicateOf}`}>
            Open the original
          </Anchor>
          . This copy is not allocated.
        </Alert>
      ) : null}
      {invoice.status === 'excluded' ? (
        <Alert color="gray" variant="light" mb="md" title="Not a payable invoice">
          This document is a {KIND_LABELS[invoice.documentKind]?.toLowerCase()}. It is kept for
          reference and not allocated to the budget.
        </Alert>
      ) : null}
      <Grid gutter="md">
        <Grid.Col span={{ base: 12, lg: 7 }}>
          {pdf.data ? (
            <PdfViewer
              data={pdf.data}
              page={page}
              onPageChange={setPage}
              highlight={highlight}
              title={invoice.filename}
            />
          ) : pdf.error ? (
            <ProblemAlert error={pdf.error} onRetry={() => void pdf.refetch()} />
          ) : (
            <PageSkeleton />
          )}
        </Grid.Col>
        <Grid.Col span={{ base: 12, lg: 5 }}>
          <Stack gap="md">
            <Card component="section" aria-labelledby="invoice-fields">
              <Title order={2} fz="md" id="invoice-fields" mb="sm">
                Invoice
              </Title>
              <Stack gap={8}>
                <Field
                  label="Vendor"
                  source={<SourceButton invoice={invoice} field="vendor_name" onShow={show} />}
                >
                  {invoice.vendorName ?? 'Not printed'}
                  {invoice.vendorMatch !== 'confirmed' ? (
                    <Text size="xs" c="dimmed">
                      {invoice.vendorMatch === 'proposed'
                        ? `Close to ${invoice.vendorMasterName ?? 'a vendor'}, not confirmed`
                        : 'Not in the vendor master'}
                    </Text>
                  ) : null}
                </Field>
                <Field
                  label="Number"
                  source={<SourceButton invoice={invoice} field="invoice_number" onShow={show} />}
                >
                  {invoice.invoiceNumber ?? 'Not printed'}
                </Field>
                <Field
                  label="Invoice date"
                  source={<SourceButton invoice={invoice} field="invoice_date" onShow={show} />}
                >
                  <DateText value={invoice.invoiceDate} size="sm" />
                </Field>
                <Field label="Due date">
                  <DateText value={invoice.dueDate} size="sm" />
                </Field>
                <Field label="Fiscal year">{invoice.fiscalYear ?? 'Unknown'}</Field>
                <Field
                  label="Project code"
                  source={<SourceButton invoice={invoice} field="project_code" onShow={show} />}
                >
                  {invoice.projectCode ?? 'Not printed'}
                </Field>
                <Field label="Contract">
                  {invoice.contractId ? (
                    <Anchor component={Link} to={`/contracts/${invoice.contractId}`} size="sm">
                      {invoice.contractReference}
                    </Anchor>
                  ) : (
                    (invoice.contractReference ?? 'Not printed')
                  )}
                </Field>
                <Field label="Subtotal">
                  <MoneyText value={invoice.subtotal} size="sm" />
                </Field>
                <Field label="Tax">
                  <MoneyText value={invoice.tax} size="sm" fallback="None" />
                </Field>
                <Field
                  label="Total"
                  source={<SourceButton invoice={invoice} field="total" onShow={show} />}
                >
                  <MoneyText value={invoice.total} size="sm" fw={700} />
                </Field>
                <Field label="Net to budget">
                  <MoneyText value={invoice.netAmount} size="sm" fw={600} />
                </Field>
              </Stack>
            </Card>

            <Card component="section" aria-labelledby="invoice-allocation">
              <Group justify="space-between" mb="sm">
                <Title order={2} fz="md" id="invoice-allocation">
                  Allocation
                </Title>
                {allocation ? <ConfidenceBadge value={allocation.confidence} /> : null}
              </Group>
              {!allocation ? (
                <Text size="sm" c="dimmed">
                  This document is not allocated.
                </Text>
              ) : (
                <Stack gap="xs">
                  <Group gap="xs">
                    <StatusBadge
                      status={allocation.status === 'open' ? 'exception' : allocation.status}
                      label={
                        allocation.status === 'open'
                          ? 'Needs a decision'
                          : allocation.status === 'confirmed'
                            ? allocation.decision === 'auto'
                              ? 'Posted automatically'
                              : 'Posted'
                            : 'Rejected'
                      }
                    />
                    {allocation.lineLabel ? <Text size="sm">{allocation.lineLabel}</Text> : null}
                  </Group>
                  {allocation.exceptionReasons.length ? (
                    <Text size="xs" c="dimmed">
                      {allocation.exceptionReasons.map(reasonLabel).join(', ')}
                    </Text>
                  ) : null}
                  {can('invoices:read') ? (
                    <Button size="xs" variant="light" onClick={() => setReviewing(true)}>
                      {allocation.status === 'open' && can('allocations:confirm')
                        ? 'Review and allocate'
                        : 'Show allocation details'}
                    </Button>
                  ) : null}
                </Stack>
              )}
            </Card>

            <Card component="section" aria-labelledby="invoice-checks">
              <Title order={2} fz="md" id="invoice-checks" mb="sm">
                Checks
              </Title>
              <Stack gap={6}>
                {invoice.checks.map((check) => (
                  <Group key={check.name} gap="xs" wrap="nowrap" align="flex-start">
                    <ThemeIcon
                      size={20}
                      radius="xl"
                      variant="light"
                      color={check.ok ? 'teal' : 'red'}
                      aria-hidden
                    >
                      {check.ok ? <IconCheck size={12} /> : <IconX size={12} />}
                    </ThemeIcon>
                    <Stack gap={0}>
                      <Text size="sm">
                        {CHECK_LABELS[check.name] ?? check.name}: {check.ok ? 'passed' : 'failed'}
                      </Text>
                      {!check.ok ? (
                        <Text size="xs" c="dimmed">
                          {check.detail}
                        </Text>
                      ) : null}
                    </Stack>
                  </Group>
                ))}
                {invoice.flags.length ? (
                  <Text size="xs" c="dimmed">
                    Flags: {invoice.flags.join(', ').replace(/_/g, ' ')}
                  </Text>
                ) : null}
              </Stack>
              <Text size="xs" c="dimmed" mt="sm">
                Extracted with {invoice.promptVersion ?? 'unknown prompt'} (
                {invoice.modelId ?? 'model'}).
              </Text>
            </Card>
          </Stack>
        </Grid.Col>
        <Grid.Col span={12}>
          <Card component="section" aria-labelledby="invoice-lines">
            <Title order={2} fz="md" id="invoice-lines" mb="sm">
              Lines
            </Title>
            <Table striped verticalSpacing={6}>
              <Table.Caption>Line items with the quantity x unit price check</Table.Caption>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>#</Table.Th>
                  <Table.Th>Description</Table.Th>
                  <Table.Th ta="right">Quantity</Table.Th>
                  <Table.Th ta="right">Unit price</Table.Th>
                  <Table.Th ta="right">Amount</Table.Th>
                  <Table.Th>Check</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {invoice.lines.map((line) => (
                  <Table.Tr key={line.id}>
                    <Table.Td>{line.lineNo}</Table.Td>
                    <Table.Td>{line.description}</Table.Td>
                    <Table.Td ta="right">{line.quantity ?? ''}</Table.Td>
                    <Table.Td ta="right">
                      <MoneyText value={line.unitPrice} size="sm" fallback="" />
                    </Table.Td>
                    <Table.Td ta="right">
                      <MoneyText value={line.amount} size="sm" fallback="" />
                    </Table.Td>
                    <Table.Td>
                      <StatusBadge
                        status={line.checkOk ? 'approved' : 'failed'}
                        label={line.checkOk ? 'OK' : 'Does not add up'}
                        size="sm"
                      />
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Card>
        </Grid.Col>
      </Grid>
      {allocation ? (
        <ExceptionDrawer
          allocationId={reviewing ? allocation.id : null}
          canDecide={can('allocations:confirm') && allocation.status === 'open'}
          onClose={() => setReviewing(false)}
        />
      ) : null}
    </>
  );
}
