import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useEffect, type ReactNode } from 'react';

import { routes } from '../app/routes';
import { CONTRACT_ID, makeContract, sampleFields } from '../test/contractData';
import { makeMe } from '../test/fixtures';
import { json, mockApi, problem, route } from '../test/mockApi';
import { renderRoutes } from '../test/render';
import { highlightParam, parseHighlight } from './search/api';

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
const DOCUMENT_ID = '01890000-0000-7000-8000-0000000000d1';

function hit(overrides: Record<string, unknown> = {}) {
  return {
    chunkId: '01890000-0000-7000-8000-0000000000c1',
    documentId: DOCUMENT_ID,
    departmentId: '01890000-0000-7000-8000-0000000000aa',
    departmentName: 'IT',
    documentType: 'contract',
    title: 'Hardware Maintenance Agreement',
    filename: 'C08-atlas-hardware-maintenance.pdf',
    vendorName: 'Atlas Data Systems Ltd',
    contractType: 'maintenance',
    documentDate: '2024-02-15',
    contractId: CONTRACT_ID,
    invoiceId: null,
    kind: 'text',
    sectionTitle: '5. Service Levels',
    sectionKind: 'body',
    page: 2,
    pageEnd: 2,
    snippet: [
      { text: 'The Contractor shall replace failed ', match: false },
      { text: 'parts', match: true },
      { text: ' by the next business day.', match: false },
    ],
    highlight: {
      page: 2,
      x0: 56.7,
      top: 100,
      x1: 538.6,
      bottom: 160,
      pageWidth: 595,
      pageHeight: 842,
    },
    score: 0.5,
    ...overrides,
  };
}

function searchResults(items = [hit()], nextCursor: string | null = null) {
  return {
    items,
    nextCursor,
    facets: {
      total: items.length,
      totalCapped: false,
      documentTypes: { contract: items.length },
      departments: [{ id: '01890000-0000-7000-8000-0000000000aa', name: 'IT', count: 1 }],
    },
    filtersApplied: 0,
  };
}

describe('search', () => {
  it('shows hits with marked matches and links to the page of the match', async () => {
    const calls = mockApi([route('GET', /^\/api\/v1\/search$/, () => json(searchResults()))]);
    renderRoutes(routes, { path: '/search?q=parts', me: makeMe('Viewer') });
    const card = await screen.findByTestId('search-hit');
    expect(within(card).getByText('parts').tagName).toBe('MARK');
    const open = within(card).getByRole('link', {
      name: 'Open Hardware Maintenance Agreement at page 2',
    });
    expect(open.getAttribute('href')).toBe(
      `/contracts/${CONTRACT_ID}?page=2&hl=${encodeURIComponent('56.7,100,538.6,160,595,842')}`,
    );
    expect(new URL(String(calls[0]?.url)).searchParams.get('q')).toBe('parts');

    await userEvent.click(screen.getByRole('textbox', { name: 'Document type' }));
    await userEvent.click(await screen.findByRole('option', { name: /Invoices/ }));
    await waitFor(() =>
      expect(calls.some((c) => new URL(c.url).searchParams.get('documentType') === 'invoice')).toBe(
        true,
      ),
    );
    expect(screen.getByLabelText('1 filters applied')).toBeInTheDocument();
  });

  it('explains when nothing matches and offers to clear filters', async () => {
    mockApi([route('GET', /^\/api\/v1\/search$/, () => json(searchResults([])))]);
    renderRoutes(routes, {
      path: '/search?q=penalty&documentType=invoice',
      me: makeMe('Viewer'),
    });
    expect(await screen.findByText('No results for "penalty"')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    await waitFor(() => expect(screen.queryByLabelText(/filters applied/)).not.toBeInTheDocument());
  });

  it('round-trips highlight boxes through the deep link', () => {
    const box = { x0: 1.25, top: 2, x1: 30, bottom: 40, pageWidth: 595, pageHeight: 842 };
    expect(parseHighlight(highlightParam(box))).toMatchObject({ x0: 1.3, x1: 30, pageWidth: 595 });
    expect(parseHighlight('1,2')).toBeNull();
    expect(parseHighlight('5,5,1,1')).toBeNull();
  });
});

// --------------------------------------------------------------------------- chat

function message(overrides: Record<string, unknown>) {
  return {
    id: 'm1',
    conversationId: 'conv1',
    role: 'assistant',
    content: '',
    status: 'complete',
    answerType: 'answered',
    route: 'retrieval',
    standaloneQuestion: null,
    tool: null,
    citations: [],
    sources: [],
    offline: false,
    modelId: null,
    promptVersion: null,
    errorCode: null,
    latencyMs: 10,
    createdAt: '2026-12-28T10:00:00Z',
    ...overrides,
  };
}

const CITATION = {
  ref: 'S1',
  documentId: DOCUMENT_ID,
  contractId: CONTRACT_ID,
  invoiceId: null,
  documentType: 'contract',
  title: 'Hardware Maintenance Agreement',
  filename: 'C08-atlas-hardware-maintenance.pdf',
  sectionTitle: '5. Service Levels',
  page: 2,
  quote: 'The Contractor shall replace failed parts by the next business day.',
  bbox: { x0: 56, top: 100, x1: 400, bottom: 112, lines: [], pageWidth: 595, pageHeight: 842 },
};

const ANSWER = message({
  id: 'm2',
  content: 'Failed parts are replaced by the next business day. [S1]',
  citations: [CITATION],
  sources: [
    {
      ref: 'S1',
      chunkId: 'c1',
      documentId: DOCUMENT_ID,
      contractId: CONTRACT_ID,
      invoiceId: null,
      documentType: 'contract',
      title: 'Hardware Maintenance Agreement',
      filename: 'C08-atlas-hardware-maintenance.pdf',
      sectionTitle: null,
      pageStart: 1,
      pageEnd: 2,
    },
  ],
});
const QUESTION = message({
  id: 'm1',
  role: 'user',
  content: 'How fast are parts replaced?',
  answerType: null,
  route: null,
});

function sse(events: [string, unknown][]): Response {
  const body = events
    .map(([event, data], i) => `id: ${i + 1}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
    .join('');
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}

function conversation(messages: unknown[]) {
  return {
    id: 'conv1',
    title: 'How fast are parts replaced?',
    messageCount: messages.length,
    lastMessageAt: '2026-12-28T10:00:00Z',
    createdAt: '2026-12-28T10:00:00Z',
    updatedAt: '2026-12-28T10:00:00Z',
    etag: '"conv1.1"',
    messages,
  };
}

describe('chat', () => {
  it('streams an answer and opens the cited page with the quote highlighted', async () => {
    let answered = false;
    const posts: Request[] = [];
    mockApi([
      route('GET', /^\/api\/v1\/chat\/conversations$/, () =>
        json({ items: answered ? [conversation([])] : [], nextCursor: null }),
      ),
      route('POST', /^\/api\/v1\/chat\/conversations$/, () =>
        json(conversation([]), { status: 201 }),
      ),
      route('GET', /^\/api\/v1\/chat\/conversations\/conv1$/, () =>
        json(conversation(answered ? [QUESTION, ANSWER] : [])),
      ),
      route('POST', /\/messages$/, async (request) => {
        posts.push(request.clone());
        answered = true;
        return sse([
          ['message', QUESTION],
          ['status', { stage: 'retrieving' }],
          ['delta', { text: 'Failed parts are replaced ' }],
          ['delta', { text: 'by the next business day. [S1]' }],
          ['done', ANSWER],
        ]);
      }),
      route('GET', /\/documents\/[^/]+\/file$/, () => new Response(PDF, { status: 200 })),
    ]);
    renderRoutes(routes, { path: '/chat', me: makeMe('Viewer') });
    expect(await screen.findByText('Ask about your documents')).toBeInTheDocument();
    const box = screen.getByRole('textbox', { name: 'Your question' });
    await userEvent.type(box, 'How fast are parts replaced?{Enter}');

    const answer = await screen.findByTestId('assistant-message');
    expect(answer).toHaveTextContent('Failed parts are replaced by the next business day.');
    expect(within(answer).getByText('Answered from your documents')).toBeInTheDocument();
    expect(await (posts[0] as Request).json()).toEqual({ content: 'How fast are parts replaced?' });

    await userEvent.click(
      within(answer).getByRole('button', {
        name: 'Open Source 1: Hardware Maintenance Agreement, page 2',
      }),
    );
    const viewer = await screen.findByTestId('source-viewer');
    expect(await within(viewer).findByText('Rendered page 2')).toBeInTheDocument();
    expect(within(viewer).getAllByTestId('pdf-highlight')).toHaveLength(1);
    expect(within(viewer).getByRole('link', { name: 'Open the contract' })).toHaveAttribute(
      'href',
      expect.stringContaining(`/contracts/${CONTRACT_ID}?page=2`),
    );
  });

  it('labels offline answers and shows rate limits with a countdown', async () => {
    const offline = message({
      id: 'm2',
      offline: true,
      content: 'Offline answer: no AI model is configured.\n- "Quoted text." [S1]',
      citations: [CITATION],
    });
    let limited = false;
    mockApi([
      route('GET', /^\/api\/v1\/chat\/conversations$/, () =>
        json({ items: [conversation([])], nextCursor: null }),
      ),
      route('GET', /^\/api\/v1\/chat\/conversations\/conv1$/, () =>
        json(conversation([QUESTION, offline])),
      ),
      route('POST', /\/messages$/, () => {
        limited = true;
        return problem(429, 'rate_limited', 'Too many requests', {
          detail: 'Too many questions in a minute.',
        });
      }),
    ]);
    renderRoutes(routes, { path: '/chat?c=conv1', me: makeMe('Viewer') });
    expect(await screen.findByTestId('offline-badge')).toHaveTextContent('Offline mode');
    await userEvent.type(screen.getByRole('textbox', { name: 'Your question' }), 'Again?{Enter}');
    await waitFor(() => expect(limited).toBe(true));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    // The question is put back so it can be sent again.
    expect(screen.getByRole('textbox', { name: 'Your question' })).toHaveValue('Again?');
  });

  it('shows tool answers as a table with links to the contracts', async () => {
    const tool = message({
      id: 'm2',
      answerType: 'tool',
      route: 'tool',
      content: '1 contract renews or ends in the next 90 days.',
      tool: {
        name: 'renewals_in_window',
        label: 'Renewals in a window',
        args: { days: 90 },
        columns: ['Contract', 'Vendor', 'Renews or ends'],
        rows: [
          {
            contractId: CONTRACT_ID,
            Contract: 'Hardware Maintenance Agreement',
            Vendor: 'Atlas',
            'Renews or ends': '2027-02-14',
          },
        ],
      },
    });
    mockApi([
      route('GET', /^\/api\/v1\/chat\/conversations$/, () =>
        json({ items: [conversation([])], nextCursor: null }),
      ),
      route('GET', /^\/api\/v1\/chat\/conversations\/conv1$/, () =>
        json(conversation([QUESTION, tool])),
      ),
    ]);
    renderRoutes(routes, { path: '/chat?c=conv1', me: makeMe('Viewer') });
    const table = await screen.findByRole('table', { name: 'Renewals in a window' });
    expect(
      within(table).getByRole('link', { name: 'Hardware Maintenance Agreement' }),
    ).toHaveAttribute('href', `/contracts/${CONTRACT_ID}`);
  });
});

// --------------------------------------------------------------------------- summary

describe('contract summary tab', () => {
  it('lists page-cited lines and flags quotes that were not found', async () => {
    mockApi([
      route('GET', /^\/api\/v1\/contracts\/[^/]+$/, () => json(makeContract())),
      route('GET', /\/fields$/, () => json({ items: sampleFields() })),
      route('GET', /\/clauses$/, () => json({ items: [] })),
      route('GET', /\/versions$/, () => json({ items: [makeContract()] })),
      route('GET', /\/history$/, () => json({ items: [] })),
      route('GET', /\/documents\/[^/]+\/file$/, () => new Response(PDF, { status: 200 })),
      route('GET', /\/summary$/, () =>
        json({
          id: 's1',
          contractId: CONTRACT_ID,
          status: 'ready',
          source: 'model',
          sections: [
            {
              key: 'parties',
              label: 'Parties',
              lines: [
                {
                  text: 'Supplier: Brightwave Software Ltd.',
                  page: 1,
                  quote: 'Brightwave Software Ltd (the "Supplier")',
                  verified: true,
                  bbox: {
                    x0: 1,
                    top: 2,
                    x1: 30,
                    bottom: 12,
                    lines: [],
                    pageWidth: 595,
                    pageHeight: 842,
                  },
                },
              ],
            },
            {
              key: 'notable_clauses',
              label: 'Notable clauses',
              lines: [
                {
                  text: 'Governing law: Germany.',
                  page: 2,
                  quote: 'governed by German law',
                  verified: false,
                  bbox: null,
                },
              ],
            },
          ],
          faithfulness: 0.5,
          verifiedLines: 1,
          totalLines: 2,
          truncated: false,
          modelId: 'claude-sonnet-4-5-20250929',
          promptVersion: 'summarize_contract.v1',
          generatedAt: '2026-12-28T10:00:00Z',
        }),
      ),
    ]);
    renderRoutes(routes, { path: `/contracts/${CONTRACT_ID}?tab=summary`, me: makeMe('Owner') });
    const summary = await screen.findByTestId('contract-summary');
    expect(within(summary).getByText('1 of 2 quotes found on their page')).toBeInTheDocument();
    expect(within(summary).getByText('Quote not found')).toBeInTheDocument();
    await screen.findByTestId('pdf-document');
    await userEvent.click(
      within(summary).getByRole('button', {
        name: 'Page 1: show the source of "Supplier: Brightwave Software Ltd."',
      }),
    );
    expect(await screen.findByText('Rendered page 1')).toBeInTheDocument();
    expect(screen.getAllByTestId('pdf-highlight')).toHaveLength(1);
  });

  it('offers to generate a summary when there is none', async () => {
    mockApi([
      route('GET', /^\/api\/v1\/contracts\/[^/]+$/, () => json(makeContract())),
      route('GET', /\/fields$/, () => json({ items: sampleFields() })),
      route('GET', /\/summary$/, () => problem(404, 'summary.not_found', 'Not found')),
    ]);
    renderRoutes(routes, { path: `/contracts/${CONTRACT_ID}?tab=summary`, me: makeMe('Owner') });
    expect(await screen.findByText('No summary yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Generate summary' })).toBeInTheDocument();
  });

  it('does not offer Viewers to generate summaries (billed model calls)', async () => {
    mockApi([
      route('GET', /^\/api\/v1\/contracts\/[^/]+$/, () => json(makeContract())),
      route('GET', /\/fields$/, () => json({ items: sampleFields() })),
      route('GET', /\/summary$/, () => problem(404, 'summary.not_found', 'Not found')),
    ]);
    renderRoutes(routes, { path: `/contracts/${CONTRACT_ID}?tab=summary`, me: makeMe('Viewer') });
    expect(await screen.findByText('No summary yet')).toBeInTheDocument();
    expect(screen.getByText(/the contract owner, Finance or an administrator/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Generate summary' })).not.toBeInTheDocument();
  });
});
