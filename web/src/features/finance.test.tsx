import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { routes } from '../app/routes';
import { makeMe } from '../test/fixtures';
import { json, mockApi, problem, route } from '../test/mockApi';
import { renderRoutes } from '../test/render';

const money = (amount: string, currency = 'EUR') => ({ amount, currency });

function makeAllocation(overrides: Record<string, unknown> = {}) {
  return {
    id: 'a1',
    invoiceId: 'i1',
    departmentId: 'd1',
    departmentName: 'IT',
    status: 'open',
    amount: money('3200.0000'),
    fiscalYear: 'FY2027',
    vendorId: 'v1',
    invoice: {
      invoiceNumber: 'INV-20260017',
      vendorName: 'Brightwave Software Ltd',
      printedVendorName: 'Brightwave Software Ltd',
      invoiceDate: '2026-11-22',
      projectCode: null,
      documentKind: 'invoice',
      documentId: 'doc1',
      vendorMatch: 'confirmed',
      lines: ['CRM training workshop'],
    },
    proposedLineId: 'line1',
    candidates: [
      {
        ref: 'L1',
        budgetLineId: 'line1',
        lineKey: 'd1|FY2027|CC-IT-100|PRJ-CRM-01|EUR',
        costCentre: 'CC-IT-100',
        projectCode: 'PRJ-CRM-01',
        vendorName: 'Brightwave Software Ltd',
        description: 'Software subscriptions',
        budget: money('60000.0000'),
        spent: money('40950.0000'),
        remaining: money('19050.0000'),
        score: 0.8,
        projectMatch: false,
        vendorMatch: true,
        reason: "The vendor's budget line; the invoice prints no project code.",
        active: true,
      },
    ],
    confidence: 0.54,
    confidenceFactors: { method: 'model' },
    method: 'model',
    exceptionReasons: ['missing_project_code', 'low_confidence'],
    modelId: 'claude-haiku-4-5-20251001',
    promptVersion: 'match_allocation.v1',
    decision: null,
    decidedBy: null,
    decidedByName: null,
    decidedAt: null,
    reason: null,
    postings: [],
    createdAt: '2026-12-28T00:00:00Z',
    updatedAt: '2026-12-28T00:00:00Z',
    etag: '"a1.1"',
    ...overrides,
  };
}

describe('exceptions', () => {
  it('confirms the suggested line in one click with If-Match and Idempotency-Key', async () => {
    let open = true;
    const calls = mockApi([
      route('GET', /^\/api\/v1\/allocation-exceptions$/, () =>
        json({
          items: open ? [makeAllocation()] : [],
          nextCursor: null,
          reasons: open ? { missing_project_code: 1, low_confidence: 1 } : {},
        }),
      ),
      route('POST', /\/allocations\/a1\/confirmations$/, () => {
        open = false;
        return json(makeAllocation({ status: 'confirmed', etag: '"a1.2"' }), {
          headers: { ETag: '"a1.2"' },
        });
      }),
    ]);
    renderRoutes(routes, { path: '/exceptions', me: makeMe('Finance') });
    const table = await screen.findByRole('table', { name: 'Allocation exceptions' });
    expect(await within(table).findByText('INV-20260017')).toBeInTheDocument();
    expect(within(table).getByText('No project code')).toBeInTheDocument();
    expect(within(table).getByText('CC-IT-100 / PRJ-CRM-01')).toBeInTheDocument();
    await userEvent.click(within(table).getByRole('button', { name: 'Confirm INV-20260017' }));
    const post = calls.find((c) => c.method === 'POST');
    expect(post?.headers.get('If-Match')).toBe('"a1.1"');
    expect(post?.headers.get('Idempotency-Key')).toBeTruthy();
    expect(await screen.findByText('No open exceptions')).toBeInTheDocument();
  });

  it('asks for a reason when the line goes over budget', async () => {
    const calls = mockApi([
      route('GET', /^\/api\/v1\/allocation-exceptions$/, () =>
        json({
          items: [makeAllocation({ exceptionReasons: ['over_budget'] })],
          nextCursor: null,
          reasons: { over_budget: 1 },
        }),
      ),
      route('POST', /\/confirmations$/, async (request) => {
        const body = (await request.json()) as { reason: string | null };
        return body.reason
          ? json(makeAllocation({ status: 'confirmed' }))
          : problem(422, 'allocation.over_budget_reason_required', 'Give a reason');
      }),
    ]);
    renderRoutes(routes, { path: '/exceptions', me: makeMe('Finance') });
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm INV-20260017' }));
    const dialog = await screen.findByRole('dialog', { name: 'Over budget' });
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Reason/ }), 'CFO approved');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm and post' }));
    await waitFor(() => expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1));
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Over budget' })).not.toBeInTheDocument(),
    );
  });

  it('shows ranked candidates with remaining budget in the review drawer', async () => {
    mockApi([
      route('GET', /^\/api\/v1\/allocation-exceptions$/, () =>
        json({ items: [makeAllocation()], nextCursor: null, reasons: {} }),
      ),
      route('GET', /^\/api\/v1\/allocations\/a1$/, () => json(makeAllocation())),
      route('GET', /\/candidate-lines$/, () => json({ items: [], nextCursor: null })),
    ]);
    renderRoutes(routes, { path: '/exceptions', me: makeMe('Finance') });
    await userEvent.click(await screen.findByRole('button', { name: 'Review INV-20260017' }));
    const drawer = await screen.findByRole('dialog', { name: 'Allocate invoice INV-20260017' });
    expect(await within(drawer).findByText('Vendor matches')).toBeInTheDocument();
    expect(within(drawer).getByText('80%')).toBeInTheDocument();
    expect(within(drawer).getByRole('radio', { name: /CC-IT-100 PRJ-CRM-01/ })).toBeChecked();
    expect(within(drawer).getByRole('button', { name: 'Confirm and post' })).toBeEnabled();
  });

  it('is read-only for roles without the confirm permission', async () => {
    mockApi([
      route('GET', /^\/api\/v1\/allocation-exceptions$/, () =>
        json({ items: [makeAllocation()], nextCursor: null, reasons: {} }),
      ),
    ]);
    const me = makeMe('Finance', {
      permissions: makeMe('Finance').permissions.filter((p) => p !== 'allocations:confirm'),
    });
    renderRoutes(routes, { path: '/exceptions', me });
    expect(await screen.findByText('INV-20260017')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Confirm INV-20260017' })).not.toBeInTheDocument();
  });
});

function makeImport(overrides: Record<string, unknown> = {}) {
  return {
    id: 'imp1',
    filename: 'budget.xlsx',
    status: 'uploaded',
    sheets: [
      {
        name: 'Budget FY2027',
        hidden: false,
        rowCount: 34,
        columnCount: 8,
        hiddenRows: [34],
        mergedRanges: ['A1:H1'],
        headerRow: 3,
        headers: [
          'Department',
          'Cost Centre',
          'Project Code',
          'Vendor',
          'Description',
          'Fiscal Year',
          'Budget',
          'Currency',
        ],
        sampleRows: [['IT', 'CC-IT-100', 'PRJ-CRM-01', null, 'Software', 'FY2027', '60000', 'EUR']],
      },
      {
        name: 'Notes',
        hidden: false,
        rowCount: 1,
        columnCount: 1,
        hiddenRows: [],
        mergedRanges: [],
        headerRow: null,
        headers: [],
        sampleRows: [],
      },
    ],
    sheetName: 'Budget FY2027',
    headerRow: 3,
    mapping: {
      department: 'Department',
      costCentre: 'Cost Centre',
      projectCode: 'Project Code',
      vendor: 'Vendor',
      description: 'Description',
      fiscalYear: 'Fiscal Year',
      amount: 'Budget',
      currency: 'Currency',
    },
    options: { defaultFiscalYear: null, defaultCurrency: null, includeHiddenRows: false },
    templateId: null,
    versionIds: [],
    committedAt: null,
    createdAt: '2026-12-28T00:00:00Z',
    etag: '"imp1.1"',
    ...overrides,
  };
}

describe('budget import wizard', () => {
  it('walks upload, sheet, mapping and preview, then commits a version', async () => {
    const calls = mockApi([
      route('POST', /^\/api\/v1\/budget-imports$/, () =>
        json(makeImport(), { status: 201, headers: { ETag: '"imp1.1"' } }),
      ),
      route('PUT', /\/budget-imports\/imp1\/mapping$/, () =>
        json(
          {
            import: makeImport({ status: 'mapped', etag: '"imp1.2"' }),
            counts: { total: 32, valid: 30, warning: 0, error: 1, skipped: 1 },
            totals: [
              {
                departmentCode: 'IT',
                fiscalYear: 'FY2027',
                amount: money('905000.0000'),
                lines: 30,
              },
            ],
            issues: [
              { code: 'rows.duplicate', detail: '1 duplicate line(s) found.' },
              { code: 'rows.hidden_skipped', detail: '1 hidden row(s) skipped.' },
            ],
            rows: [
              {
                rowNumber: 33,
                status: 'error',
                messages: ['Duplicate of row 4 (same cost centre and project).'],
                departmentCode: 'IT',
                costCentre: 'CC-IT-100',
                projectCode: 'PRJ-CRM-01',
                vendor: null,
                description: 'Again',
                fiscalYear: 'FY2027',
                amount: '1.0000',
                currency: 'EUR',
              },
            ],
            rowsTruncated: false,
          },
          { headers: { ETag: '"imp1.2"' } },
        ),
      ),
      route('POST', /\/budget-imports\/imp1\/commits$/, () =>
        json(
          {
            versions: [
              {
                id: 'v2',
                fiscalYear: 'FY2027',
                versionNo: 2,
                name: 'FY2027 v2',
                status: 'active',
                importId: 'imp1',
                lineCount: 30,
                totals: [],
                committedBy: null,
                committedAt: '2026-12-28T00:00:00Z',
              },
            ],
          },
          { status: 201 },
        ),
      ),
    ]);
    renderRoutes(routes, { path: '/budget/import', me: makeMe('Finance') });
    const input = await screen.findByLabelText('Choose a budget workbook');
    await userEvent.upload(
      input,
      new File(['xlsx'], 'budget.xlsx', {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      }),
    );
    expect(await screen.findByText('Merged cells: A1:H1')).toBeInTheDocument();
    expect(screen.getByText('1 hidden row')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Next: map columns' }));
    expect(await screen.findByRole('textbox', { name: 'Budget amount' })).toHaveValue('Budget');
    await userEvent.click(screen.getByRole('button', { name: 'Next: preview' }));
    expect(await screen.findByText('1 duplicate line(s) found.')).toBeInTheDocument();
    expect(screen.getByText(/Duplicate of row 4/)).toBeInTheDocument();
    const put = calls.find((c) => c.method === 'PUT');
    expect(put?.headers.get('If-Match')).toBe('"imp1.1"');
    await userEvent.click(screen.getByRole('button', { name: 'Commit 30 lines as a new version' }));
    expect(await screen.findByText('Budget imported')).toBeInTheDocument();
    expect(screen.getByText(/FY2027 v2 is now the active budget/)).toBeInTheDocument();
    const commit = calls.find((c) => c.url.endsWith('/commits'));
    expect(commit?.headers.get('If-Match')).toBe('"imp1.2"');
    expect(commit?.headers.get('Idempotency-Key')).toBeTruthy();
  });
});

describe('dashboard', () => {
  it('shows KPI cards, accessible charts and hides budget for viewers', async () => {
    const dashboard = {
      asOf: '2026-12-28',
      fiscalYear: null,
      contractCount: 6,
      contractsInReview: 2,
      contractsByVendor: [{ vendorName: 'Corelink Networks Inc.', count: 2, annualValue: [] }],
      renewals: [
        { withinDays: 30, count: 0, annualValue: [] },
        { withinDays: 60, count: 2, annualValue: [money('150000.0000', 'USD')] },
        { withinDays: 90, count: 3, annualValue: [money('150000.0000', 'USD')] },
      ],
      valueAtRisk: { windowDays: 90, count: 1, amounts: [money('48000.0000')], items: [] },
      upcoming: [],
      budgetBurn: null,
      work: { reviewQueue: null, openExceptions: null, openAlerts: null, vendorProposals: 2 },
    };
    mockApi([route('GET', /^\/api\/v1\/dashboard$/, () => json(dashboard))]);
    renderRoutes(routes, { path: '/', me: makeMe('Viewer') });
    expect(await screen.findByText('Renewals in 90 days')).toBeInTheDocument();
    const kpi = (await screen.findByText('Renewals in 90 days')).closest('.mantine-Card-root');
    expect(within(kpi as HTMLElement).getByText('3')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: /Within 60 days: 2 contracts/ })).toBeInTheDocument();
    expect(screen.queryByText('Budget burn by department')).not.toBeInTheDocument();
    await userEvent.click(screen.getAllByRole('radio', { name: 'Table' })[0] as HTMLElement);
    expect(await screen.findByRole('columnheader', { name: 'Window' })).toBeInTheDocument();
  });
});
