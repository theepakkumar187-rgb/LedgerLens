import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useEffect, type ReactNode } from 'react';

import { routes } from '../../app/routes';
import {
  at,
  CONTRACT_ID,
  makeContract,
  makeReviewItem,
  sampleFields,
} from '../../test/contractData';
import { makeMe } from '../../test/fixtures';
import { json, mockApi, problem, route } from '../../test/mockApi';
import { renderRoutes } from '../../test/render';

// pdf.js needs a real canvas and worker; the viewer logic around it is what is tested here.
vi.mock('react-pdf', () => ({
  pdfjs: { GlobalWorkerOptions: {} },
  Document: ({
    children,
    onLoadSuccess,
  }: {
    children: ReactNode;
    onLoadSuccess?: (pdf: { numPages: number }) => void;
  }) => {
    useEffect(() => onLoadSuccess?.({ numPages: 4 }), [onLoadSuccess]);
    return <div data-testid="pdf-document">{children}</div>;
  },
  Page: ({ pageNumber }: { pageNumber: number }) => (
    <div data-testid="pdf-page">Rendered page {pageNumber}</div>
  ),
}));

const PDF = new Uint8Array([37, 80, 68, 70]);

function detailRoutes(fields = sampleFields()) {
  return [
    route('GET', /^\/api\/v1\/contracts\/[^/]+$/, () => json(makeContract())),
    route('GET', /\/fields$/, () => json({ items: fields })),
    route('GET', /\/clauses$/, () =>
      json({
        items: [
          {
            id: 'cl1',
            clauseType: 'liability',
            title: 'Limitation of Liability',
            summary: 'Liability is capped at twelve months of fees.',
            page: 3,
            quote: 'Each party total aggregate liability is limited.',
            bbox: null,
            verified: true,
            modelId: 'm',
            promptVersion: 'extract_contract.v1',
          },
        ],
      }),
    ),
    route('GET', /\/versions$/, () => json({ items: [makeContract()] })),
    route('GET', /\/history$/, () =>
      json({
        items: [
          {
            id: 'h1',
            occurredAt: '2026-12-28T11:00:00Z',
            action: 'contract.field_updated',
            actorId: 'u1',
            actorName: 'Avery Admin',
            before: { field: 'notice_period_days', value: 90 },
            after: { field: 'notice_period_days', value: 75, reason: 'Checked page 2' },
            requestId: 'r1',
          },
        ],
      }),
    ),
    route('GET', /\/documents\/[^/]+\/file$/, () => new Response(PDF, { status: 200 })),
  ];
}

describe('contracts list', () => {
  it('lists contracts with renewal state and sends filters to the API', async () => {
    const calls = mockApi([
      route('GET', /^\/api\/v1\/contracts$/, () =>
        json({ items: [makeContract()], nextCursor: null }),
      ),
    ]);
    renderRoutes(routes, { path: '/contracts', me: makeMe('Owner') });
    const table = await screen.findByRole('table', { name: 'Contracts' });
    expect(await within(table).findByText('Cloud CRM Subscription Agreement')).toBeInTheDocument();
    expect(within(table).getByText('Brightwave Software Ltd')).toBeInTheDocument();
    expect(within(table).getByText('1 to review')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Upload documents' })).toHaveAttribute(
      'href',
      '/contracts/upload',
    );

    await userEvent.click(screen.getByRole('textbox', { name: 'Filter by renewal window' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Renews in 90 days' }));
    await waitFor(() =>
      expect(calls.some((c) => new URL(c.url).searchParams.get('renewalWithinDays') === '90')).toBe(
        true,
      ),
    );
    const first = new URL(String(calls[0]?.url));
    expect(first.searchParams.get('sort')).toBe('renewalDate');
  });

  it('hides the upload action from viewers', async () => {
    mockApi([route('GET', /^\/api\/v1\/contracts$/, () => json({ items: [], nextCursor: null }))]);
    renderRoutes(routes, { path: '/contracts', me: makeMe('Viewer') });
    expect(await screen.findByText('No contracts yet')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Upload documents' })).not.toBeInTheDocument();
  });
});

describe('contract detail', () => {
  it('shows fields with source, highlights the quote and lists review reasons', async () => {
    mockApi(detailRoutes());
    renderRoutes(routes, { path: `/contracts/${CONTRACT_ID}`, me: makeMe('Owner') });
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Cloud CRM Subscription Agreement' }),
    ).toBeInTheDocument();
    const vendor = await screen.findByTestId('field-vendor_name');
    expect(within(vendor).getByText('Brightwave Software Ltd')).toBeInTheDocument();
    expect(within(vendor).getByText('AI')).toBeInTheDocument();
    const law = screen.getByTestId('field-governing_law');
    expect(within(law).getByText('Source quote not found on the document')).toBeInTheDocument();
    expect(within(law).getByText('Not stated in this document')).toBeInTheDocument();
    await userEvent.click(within(law).getByRole('button', { name: /what the model proposed/ }));
    expect(within(law).getByText(/governed by German law/)).toBeInTheDocument();

    await screen.findByTestId('pdf-document');
    await userEvent.click(screen.getByRole('button', { name: 'Show source of End date' }));
    expect(await screen.findByText('Rendered page 2')).toBeInTheDocument();
    expect(screen.getByTestId('pdf-page-indicator')).toHaveTextContent('Page 2 of 4');
    expect(screen.getAllByTestId('pdf-highlight')).toHaveLength(1);
    expect(screen.getByText('Source of End date highlighted on page 2')).toBeInTheDocument();
  });

  it('saves an edit with If-Match and shows a conflict when the value changed', async () => {
    let status = 200;
    const patches: Request[] = [];
    const fields = sampleFields();
    const notice = at(fields, 2);
    mockApi([
      ...detailRoutes(fields),
      route('PATCH', /\/fields\/notice_period_days$/, async (request) => {
        patches.push(request.clone());
        if (status === 412) return problem(412, 'precondition_failed', 'Changed');
        const body = (await request.json()) as { value: number };
        return json(
          { ...notice, value: body.value, status: 'edited', source: 'manual' },
          { headers: { ETag: '"x.2"' } },
        );
      }),
    ]);
    renderRoutes(routes, { path: `/contracts/${CONTRACT_ID}`, me: makeMe('Owner') });
    const row = await screen.findByTestId('field-notice_period_days');
    await userEvent.click(within(row).getByRole('button', { name: 'Edit Notice period (days)' }));
    const input = within(row).getByRole('textbox', { name: 'Notice period (days)' });
    await userEvent.clear(input);
    await userEvent.type(input, '75');
    await userEvent.type(within(row).getByRole('textbox', { name: /Reason/ }), 'Checked page 2');
    await userEvent.click(within(row).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]?.headers.get('If-Match')).toBe(notice.etag);
    expect(await patches[0]?.json()).toEqual({ value: 75, reason: 'Checked page 2' });
    await waitFor(() =>
      expect(within(row).queryByRole('button', { name: 'Save' })).not.toBeInTheDocument(),
    );

    status = 412;
    await userEvent.click(within(row).getByRole('button', { name: 'Edit Notice period (days)' }));
    await userEvent.click(within(row).getByRole('button', { name: 'Save' }));
    expect(await within(row).findByText('Changed by someone else')).toBeInTheDocument();
    expect(within(row).getByRole('button', { name: 'Reload latest' })).toBeInTheDocument();
  });

  it('shows clauses and the audit history', async () => {
    mockApi(detailRoutes());
    renderRoutes(routes, {
      path: `/contracts/${CONTRACT_ID}?tab=history`,
      me: makeMe('Viewer'),
    });
    const entry = await screen.findByTestId('history-entry');
    expect(within(entry).getByText('Value corrected: Notice period (days)')).toBeInTheDocument();
    expect(within(entry).getByText('Avery Admin')).toBeInTheDocument();
    expect(within(entry).getByText(/Checked page 2/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'Clauses' }));
    expect(await screen.findByText('Limitation of Liability')).toBeInTheDocument();
    // Viewers cannot edit.
    await userEvent.click(screen.getByRole('tab', { name: 'Key terms' }));
    await screen.findByTestId('field-vendor_name');
    expect(screen.queryByRole('button', { name: /^Edit / })).not.toBeInTheDocument();
  });
});

describe('review queue', () => {
  it('lists values for review and confirms one with If-Match', async () => {
    const field = at(sampleFields(), 1);
    const confirmations: Request[] = [];
    mockApi([
      route('GET', /^\/api\/v1\/review-queue$/, () =>
        json({ items: [makeReviewItem(field)], nextCursor: null, total: 1 }),
      ),
      route('POST', /\/fields\/end_date\/confirmations$/, (request) => {
        confirmations.push(request);
        return json({ ...field, status: 'confirmed' });
      }),
    ]);
    renderRoutes(routes, { path: '/review', me: makeMe('Finance') });
    const table = await screen.findByRole('table', { name: 'Review queue' });
    expect(await within(table).findByText('End date')).toBeInTheDocument();
    expect(within(table).getByText('The quote does not state this value')).toBeInTheDocument();
    expect(
      within(table).getByRole('link', {
        name: 'Review End date of Cloud CRM Subscription Agreement',
      }),
    ).toHaveAttribute('href', `/contracts/${CONTRACT_ID}?field=end_date`);
    await userEvent.click(
      within(table).getByRole('button', {
        name: 'Confirm End date of Cloud CRM Subscription Agreement',
      }),
    );
    await waitFor(() => expect(confirmations).toHaveLength(1));
    expect(confirmations[0]?.headers.get('If-Match')).toBe(field.etag);
    expect(screen.getByTestId('review-total')).toHaveTextContent('1 open');
  });
});
