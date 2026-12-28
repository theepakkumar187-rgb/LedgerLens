import {
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  Group,
  NumberInput,
  Select,
  SimpleGrid,
  Stack,
  Stepper,
  Table,
  Text,
  TextInput,
  Title,
} from '@mantine/core';
import { Dropzone } from '@mantine/dropzone';
import {
  IconAlertTriangle,
  IconCircleCheck,
  IconFileSpreadsheet,
  IconUpload,
} from '@tabler/icons-react';
import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { describeProblem } from '../../api/problem';
import { MoneyText, PageHeader, ProblemAlert, StatusBadge } from '../../components';
import {
  FIELD_LABELS,
  REQUIRED_FIELDS,
  useCommitImport,
  useSetMapping,
  useUploadBudget,
  type BudgetImport,
  type BudgetVersion,
  type ColumnMapping,
  type Preview,
} from './api';

const ACCEPT = {
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
  'text/csv': ['.csv'],
};
type FieldKey = keyof ColumnMapping;
const FIELDS = Object.keys(FIELD_LABELS) as FieldKey[];

export function BudgetImportPage() {
  const navigate = useNavigate();
  const [active, setActive] = useState(0);
  const [item, setItem] = useState<BudgetImport | null>(null);
  const [etag, setEtag] = useState<string | null>(null);
  const [sheetName, setSheetName] = useState<string | null>(null);
  const [headerRow, setHeaderRow] = useState<number>(1);
  const [mapping, setMapping] = useState<ColumnMapping>({});
  const [defaultFiscalYear, setDefaultFiscalYear] = useState('');
  const [defaultCurrency, setDefaultCurrency] = useState<string | null>(null);
  const [includeHidden, setIncludeHidden] = useState(false);
  const [templateName, setTemplateName] = useState('');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [skipInvalid, setSkipInvalid] = useState(true);
  const [rowFilter, setRowFilter] = useState<'problems' | 'all'>('problems');
  const [committed, setCommitted] = useState<BudgetVersion[] | null>(null);
  const upload = useUploadBudget();
  const setMappingMutation = useSetMapping();
  const commit = useCommitImport();

  const sheet = item?.sheets.find((s) => s.name === sheetName) ?? item?.sheets[0];
  const headers = useMemo(() => (sheet?.headers ?? []).filter((h) => h.trim()), [sheet]);
  const missing = REQUIRED_FIELDS.filter((f) => !mapping[f]);
  if (!mapping.fiscalYear && !defaultFiscalYear) missing.push('fiscalYear');
  if (!mapping.currency && !defaultCurrency) missing.push('currency');

  function onFile(files: File[]) {
    const file = files[0];
    if (!file) return;
    upload.mutate(file, {
      onSuccess: ({ data, etag: tag }) => {
        setItem(data);
        setEtag(tag);
        setSheetName(data.sheetName ?? data.sheets[0]?.name ?? null);
        setHeaderRow(data.headerRow ?? 1);
        setMapping(data.mapping);
        setActive(1);
      },
    });
  }

  function runPreview() {
    if (!item || !etag || !sheetName) return;
    setMappingMutation.mutate(
      {
        id: item.id,
        etag,
        body: {
          sheetName,
          headerRow,
          mapping,
          options: {
            defaultFiscalYear: defaultFiscalYear.trim() || null,
            defaultCurrency,
            includeHiddenRows: includeHidden,
          },
          templateName: templateName.trim() || null,
        },
      },
      {
        onSuccess: ({ data, etag: tag }) => {
          setPreview(data);
          setEtag(tag);
          setItem(data.import);
          setActive(3);
        },
      },
    );
  }

  function runCommit() {
    if (!item || !etag) return;
    commit.mutate(
      { id: item.id, etag, skipInvalidRows: skipInvalid },
      {
        onSuccess: (data) => {
          setCommitted(data.versions);
          setActive(4);
        },
      },
    );
  }

  const rows = (preview?.rows ?? []).filter(
    (r) => rowFilter === 'all' || r.status === 'error' || r.status === 'warning',
  );

  return (
    <>
      <PageHeader
        title="Import budget"
        description="Upload a workbook, choose the sheet and header row, map the columns, check the preview, then commit it as a new budget version."
        actions={
          <Button component={Link} to="/budget" variant="default">
            Cancel
          </Button>
        }
      />
      <Stepper
        active={active}
        onStepClick={(step) => step < active && active < 4 && setActive(step)}
        size="sm"
        mb="lg"
      >
        <Stepper.Step label="Upload" description="XLSX or CSV" />
        <Stepper.Step label="Sheet" description="Sheet and header row" />
        <Stepper.Step label="Columns" description="Map to budget fields" />
        <Stepper.Step label="Preview" description="Validate rows" />
        <Stepper.Completed>{null}</Stepper.Completed>
      </Stepper>

      {active === 0 ? (
        <Card>
          <Dropzone
            onDrop={onFile}
            accept={ACCEPT}
            maxFiles={1}
            maxSize={10 * 1024 * 1024}
            loading={upload.isPending}
            inputProps={{ 'aria-label': 'Choose a budget workbook' }}
          >
            <Group justify="center" gap="lg" mih={160} style={{ pointerEvents: 'none' }}>
              <IconFileSpreadsheet size={44} stroke={1.4} aria-hidden />
              <Stack gap={4}>
                <Text size="lg" fw={600}>
                  Drop a budget workbook here or click to choose
                </Text>
                <Text size="sm" c="dimmed">
                  XLSX or CSV, up to 10 MB. Several sheets, hidden rows and merged cells are fine.
                </Text>
              </Stack>
            </Group>
          </Dropzone>
          {upload.error ? (
            <Alert color="red" variant="light" mt="md" role="alert">
              {describeProblem(upload.error).message}
            </Alert>
          ) : null}
        </Card>
      ) : null}

      {active === 1 && item ? (
        <Card>
          <Stack gap="md">
            <Title order={2} fz="md">
              Choose the sheet and the header row
            </Title>
            <SimpleGrid cols={{ base: 1, sm: 2 }}>
              <Select
                label="Sheet"
                data={item.sheets.map((s) => ({
                  value: s.name,
                  label: `${s.name}${s.hidden ? ' (hidden)' : ''} · ${s.rowCount} rows`,
                }))}
                value={sheetName}
                onChange={(v) => {
                  setSheetName(v);
                  const next = item.sheets.find((s) => s.name === v);
                  if (next?.headerRow) setHeaderRow(next.headerRow);
                }}
                allowDeselect={false}
              />
              <NumberInput
                label="Header row"
                description="The row with the column names"
                min={1}
                max={Math.max(1, sheet?.rowCount ?? 1)}
                value={headerRow}
                onChange={(v) => setHeaderRow(Number(v) || 1)}
              />
            </SimpleGrid>
            {sheet ? (
              <Group gap="xs">
                {sheet.mergedRanges.length ? (
                  <Badge variant="light" color="gray" radius="sm">
                    Merged cells: {sheet.mergedRanges.slice(0, 4).join(', ')}
                  </Badge>
                ) : null}
                {sheet.hiddenRows.length ? (
                  <Badge variant="light" color="yellow" radius="sm">
                    {sheet.hiddenRows.length} hidden row{sheet.hiddenRows.length === 1 ? '' : 's'}
                  </Badge>
                ) : null}
                {item.sheets.length > 1 ? (
                  <Badge variant="light" color="gray" radius="sm">
                    {item.sheets.length} sheets; only the chosen one is imported
                  </Badge>
                ) : null}
              </Group>
            ) : null}
            {sheet?.headers.length ? (
              <div style={{ overflowX: 'auto' }}>
                <Table fz="xs" withTableBorder withColumnBorders>
                  <Table.Caption>First rows below the detected header</Table.Caption>
                  <Table.Thead>
                    <Table.Tr>
                      {sheet.headers.map((h, i) => (
                        <Table.Th key={`${h}-${i}`}>{h || `Column ${i + 1}`}</Table.Th>
                      ))}
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {sheet.sampleRows.slice(0, 5).map((row, r) => (
                      <Table.Tr key={r}>
                        {sheet.headers.map((_, c) => (
                          <Table.Td key={c}>{row[c] ?? ''}</Table.Td>
                        ))}
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </div>
            ) : (
              <Alert color="yellow" variant="light">
                No header row was detected on this sheet. Enter the row number of the column names.
              </Alert>
            )}
            <Group justify="flex-end">
              <Button onClick={() => setActive(2)} disabled={!sheetName}>
                Next: map columns
              </Button>
            </Group>
          </Stack>
        </Card>
      ) : null}

      {active === 2 && item ? (
        <Card>
          <Stack gap="md">
            <Title order={2} fz="md">
              Map the columns
            </Title>
            <Text size="sm" c="dimmed">
              Suggested from the column names{item.templateId ? ' and a saved template' : ''}.
              Fields marked required must be mapped; fiscal year and currency can use a default
              instead.
            </Text>
            <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }}>
              {FIELDS.map((field) => (
                <Select
                  key={field}
                  label={FIELD_LABELS[field]}
                  withAsterisk={REQUIRED_FIELDS.includes(field)}
                  placeholder="Not in this file"
                  data={headers}
                  value={mapping[field] ?? null}
                  onChange={(v) => setMapping({ ...mapping, [field]: v })}
                  clearable
                  error={
                    missing.includes(field) && REQUIRED_FIELDS.includes(field)
                      ? 'Required'
                      : undefined
                  }
                />
              ))}
            </SimpleGrid>
            <SimpleGrid cols={{ base: 1, sm: 3 }}>
              <TextInput
                label="Default fiscal year"
                description="Used when the file has no fiscal year column, for example FY2027"
                value={defaultFiscalYear}
                onChange={(e) => setDefaultFiscalYear(e.currentTarget.value)}
              />
              <Select
                label="Default currency"
                description="Used when the file has no currency column"
                data={['EUR', 'GBP', 'USD']}
                value={defaultCurrency}
                onChange={setDefaultCurrency}
                clearable
              />
              <TextInput
                label="Save mapping as template"
                description="Optional; the next upload with these columns reuses it"
                value={templateName}
                onChange={(e) => setTemplateName(e.currentTarget.value)}
              />
            </SimpleGrid>
            <Checkbox
              label="Include hidden rows"
              checked={includeHidden}
              onChange={(e) => setIncludeHidden(e.currentTarget.checked)}
            />
            {setMappingMutation.error ? <ProblemAlert error={setMappingMutation.error} /> : null}
            <Group justify="space-between">
              <Button variant="default" onClick={() => setActive(1)}>
                Back
              </Button>
              <Button
                onClick={runPreview}
                loading={setMappingMutation.isPending}
                disabled={missing.length > 0}
              >
                Next: preview
              </Button>
            </Group>
          </Stack>
        </Card>
      ) : null}

      {active === 3 && preview ? (
        <Stack gap="md">
          <SimpleGrid cols={{ base: 2, sm: 5 }}>
            {(
              [
                ['Rows', preview.counts.total, 'gray'],
                ['Valid', preview.counts.valid, 'teal'],
                ['Warnings', preview.counts.warning, 'yellow'],
                ['Errors', preview.counts.error, 'red'],
                ['Skipped', preview.counts.skipped, 'gray'],
              ] as const
            ).map(([label, count, color]) => (
              <Card key={label} padding="sm">
                <Text size="xs" c="dimmed" fw={600} tt="uppercase">
                  {label}
                </Text>
                <Text fz={22} fw={650} data-tone={color}>
                  {count}
                </Text>
              </Card>
            ))}
          </SimpleGrid>
          {preview.issues.length ? (
            <Alert
              color={preview.counts.error ? 'red' : 'yellow'}
              variant="light"
              icon={<IconAlertTriangle size={16} aria-hidden />}
              title="Found in the file"
            >
              <Stack gap={2}>
                {preview.issues.map((issue) => (
                  <Text size="sm" key={issue.code}>
                    {issue.detail}
                  </Text>
                ))}
              </Stack>
            </Alert>
          ) : (
            <Alert color="teal" variant="light" icon={<IconCircleCheck size={16} aria-hidden />}>
              Every row is valid.
            </Alert>
          )}
          {preview.totals.length ? (
            <Card>
              <Title order={2} fz="md" mb="sm">
                Totals to import
              </Title>
              <Table fz="sm">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Department</Table.Th>
                    <Table.Th>Fiscal year</Table.Th>
                    <Table.Th ta="right">Lines</Table.Th>
                    <Table.Th ta="right">Budget</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {preview.totals.map((t) => (
                    <Table.Tr key={`${t.departmentCode}-${t.fiscalYear}-${t.amount.currency}`}>
                      <Table.Td>{t.departmentCode}</Table.Td>
                      <Table.Td>{t.fiscalYear}</Table.Td>
                      <Table.Td ta="right">{t.lines}</Table.Td>
                      <Table.Td ta="right">
                        <MoneyText value={t.amount} size="sm" />
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Card>
          ) : null}
          <Card>
            <Group justify="space-between" mb="sm">
              <Title order={2} fz="md">
                Rows
              </Title>
              <Select
                size="xs"
                w={180}
                aria-label="Rows to show"
                data={[
                  { value: 'problems', label: 'Errors and warnings' },
                  { value: 'all', label: 'All rows' },
                ]}
                value={rowFilter}
                onChange={(v) => setRowFilter((v as 'problems' | 'all') ?? 'problems')}
                allowDeselect={false}
              />
            </Group>
            <div style={{ maxHeight: 420, overflow: 'auto' }}>
              <Table fz="sm" striped stickyHeader verticalSpacing={4}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Row</Table.Th>
                    <Table.Th>Status</Table.Th>
                    <Table.Th>Department</Table.Th>
                    <Table.Th>Cost centre / project</Table.Th>
                    <Table.Th>Description</Table.Th>
                    <Table.Th ta="right">Budget</Table.Th>
                    <Table.Th>Messages</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {rows.length === 0 ? (
                    <Table.Tr>
                      <Table.Td colSpan={7}>
                        <Text size="sm" c="dimmed">
                          No rows with errors or warnings.
                        </Text>
                      </Table.Td>
                    </Table.Tr>
                  ) : (
                    rows.map((r) => (
                      <Table.Tr key={r.rowNumber}>
                        <Table.Td>{r.rowNumber}</Table.Td>
                        <Table.Td>
                          <StatusBadge
                            status={
                              r.status === 'valid'
                                ? 'approved'
                                : r.status === 'error'
                                  ? 'failed'
                                  : r.status === 'warning'
                                    ? 'on_hold'
                                    : 'archived'
                            }
                            label={r.status.charAt(0).toUpperCase() + r.status.slice(1)}
                            size="sm"
                          />
                        </Table.Td>
                        <Table.Td>{r.departmentCode ?? ''}</Table.Td>
                        <Table.Td>
                          {r.costCentre ?? ''} / {r.projectCode ?? ''}
                        </Table.Td>
                        <Table.Td>{r.description ?? ''}</Table.Td>
                        <Table.Td ta="right">
                          {r.amount && r.currency ? (
                            <MoneyText
                              value={{ amount: r.amount, currency: r.currency }}
                              size="sm"
                            />
                          ) : (
                            ''
                          )}
                        </Table.Td>
                        <Table.Td>
                          <Text size="xs">{r.messages.join(' ')}</Text>
                        </Table.Td>
                      </Table.Tr>
                    ))
                  )}
                </Table.Tbody>
              </Table>
            </div>
          </Card>
          {preview.counts.error ? (
            <Checkbox
              label={`Skip the ${preview.counts.error} row${preview.counts.error === 1 ? '' : 's'} with errors and import the rest`}
              checked={skipInvalid}
              onChange={(e) => setSkipInvalid(e.currentTarget.checked)}
            />
          ) : null}
          {commit.error ? <ProblemAlert error={commit.error} /> : null}
          <Group justify="space-between">
            <Button variant="default" onClick={() => setActive(2)}>
              Back
            </Button>
            <Button
              leftSection={<IconUpload size={16} aria-hidden />}
              onClick={runCommit}
              loading={commit.isPending}
              disabled={
                preview.counts.valid + preview.counts.warning === 0 ||
                (preview.counts.error > 0 && !skipInvalid)
              }
            >
              Commit {preview.counts.valid + preview.counts.warning} lines as a new version
            </Button>
          </Group>
        </Stack>
      ) : null}

      {active === 4 && committed ? (
        <Card>
          <Stack gap="md" align="flex-start">
            <Group gap="sm">
              <IconCircleCheck size={28} color="var(--mantine-color-teal-7)" aria-hidden />
              <Title order={2} fz="lg">
                Budget imported
              </Title>
            </Group>
            {committed.map((v) => (
              <Text key={v.id} size="sm">
                {v.name} is now the active budget for {v.fiscalYear}, with {v.lineCount} lines.
                Spend recorded against earlier versions still counts.
              </Text>
            ))}
            <Group>
              <Button onClick={() => navigate('/budget?tab=versions')}>
                See versions and changes
              </Button>
              <Button variant="default" onClick={() => navigate('/budget')}>
                Back to the budget
              </Button>
            </Group>
          </Stack>
        </Card>
      ) : null}
    </>
  );
}
