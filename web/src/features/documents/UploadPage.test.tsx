import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { routes } from '../../app/routes';
import { makeMe } from '../../test/fixtures';
import { json, mockApi, problem, route } from '../../test/mockApi';
import { renderRoutes } from '../../test/render';

const DOCUMENT_ID = '01900000-0000-7000-8000-00000000d001';
const JOB_ID = '01900000-0000-7000-8000-00000000a001';
const CONTRACT_ID = '01900000-0000-7000-8000-00000000c001';

function sse(...events: string[]): Response {
  return new Response(events.join(''), {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

function job(status: string, current: number, message: string) {
  return {
    id: JOB_ID,
    jobType: 'documents.process',
    status,
    attempts: 1,
    maxAttempts: 4,
    progress: { current, total: 10, message },
    result: null,
    lastError: null,
    deadLetterReason: null,
    nextRunAt: '2026-12-28T10:00:00Z',
    createdAt: '2026-12-28T10:00:00Z',
    updatedAt: '2026-12-28T10:00:00Z',
    startedAt: null,
    finishedAt: null,
  };
}

function pdfFile(name = 'C01.pdf') {
  return new File(['%PDF-1.7 test'], name, { type: 'application/pdf' });
}

describe('upload page', () => {
  it('uploads to the chosen department and follows the job to the contract', async () => {
    const uploads: Request[] = [];
    const append = vi.spyOn(FormData.prototype, 'append');
    mockApi([
      route('POST', /^\/api\/v1\/documents$/, (request) => {
        uploads.push(request);
        return json(
          { document: { id: DOCUMENT_ID, status: 'received' }, jobId: JOB_ID },
          { status: 202 },
        );
      }),
      route('GET', /\/jobs\/[^/]+\/events$/, () =>
        sse(
          `event: job\ndata: ${JSON.stringify(job('running', 6, 'extract'))}\n\n`,
          `event: job\ndata: ${JSON.stringify(job('succeeded', 10, 'done'))}\n\n`,
          'event: end\ndata: {}\n\n',
        ),
      ),
      route('GET', /^\/api\/v1\/documents\/[^/]+$/, () =>
        json({
          id: DOCUMENT_ID,
          status: 'processed',
          statusReason: 'contract_extracted',
          contractId: CONTRACT_ID,
        }),
      ),
    ]);
    renderRoutes(routes, {
      path: '/contracts/upload',
      me: makeMe('Admin', {
        departments: [
          { id: 'd-it', code: 'IT', name: 'IT' },
          { id: 'd-ops', code: 'OPS', name: 'Operations' },
        ],
      }),
    });
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Upload documents' }),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('textbox', { name: /Department/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'Operations' }));
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(input, pdfFile());

    const item = await screen.findByTestId('upload-item');
    expect(await within(item).findByRole('link', { name: 'Open contract' })).toHaveAttribute(
      'href',
      `/contracts/${CONTRACT_ID}`,
    );
    expect(within(item).getByText('Done')).toBeInTheDocument();
    expect(uploads).toHaveLength(1);
    // jsdom's FormData body cannot be read back through Node's Request, so check what was added.
    expect(append).toHaveBeenCalledWith('departmentId', 'd-ops');
    expect(append).toHaveBeenCalledWith('file', expect.any(File), 'C01.pdf');
    expect(uploads[0]?.headers.get('Idempotency-Key')).toBeTruthy();
  });

  it('explains duplicates and rejected files', async () => {
    let call = 0;
    mockApi([
      route('POST', /^\/api\/v1\/documents$/, () => {
        call += 1;
        return call === 1
          ? problem(409, 'document.duplicate', 'Already uploaded', {
              detail: 'C01.pdf with the same content is already in IT.',
              existingDocumentId: DOCUMENT_ID,
            })
          : problem(422, 'document.encrypted', 'Rejected', {
              detail: 'The PDF is password protected.',
            });
      }),
      route('GET', /^\/api\/v1\/documents\/[^/]+$/, () =>
        json({ id: DOCUMENT_ID, status: 'processed', contractId: CONTRACT_ID }),
      ),
    ]);
    renderRoutes(routes, { path: '/contracts/upload', me: makeMe('Owner') });
    await screen.findByRole('heading', { level: 1, name: 'Upload documents' });
    expect(screen.getByText(/Documents are added to/)).toHaveTextContent('IT');
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(input, pdfFile('C01.pdf'));
    await waitFor(() => expect(screen.getByText('Already uploaded')).toBeInTheDocument());
    expect(await screen.findByRole('link', { name: 'Open existing' })).toHaveAttribute(
      'href',
      `/contracts/${CONTRACT_ID}`,
    );
    await userEvent.upload(input, pdfFile('locked.pdf'));
    expect(await screen.findByText('Rejected')).toBeInTheDocument();
    expect(screen.getByText(/The PDF is password protected/)).toBeInTheDocument();
  });

  it('is not available to viewers', async () => {
    renderRoutes(routes, { path: '/contracts/upload', me: makeMe('Viewer') });
    expect(
      await screen.findByRole('heading', { name: 'You do not have access to this page' }),
    ).toBeInTheDocument();
  });

  it('offers only the departments where the user may upload, and warns in recorded mode', async () => {
    const itDept = { id: 'd-it', code: 'IT', name: 'IT' };
    const ops = { id: 'd-ops', code: 'OPS', name: 'Operations' };
    // Owner in IT, Viewer in Operations.
    const me = makeMe('Owner', { departments: [itDept, ops], aiProvider: 'recorded' });
    me.departmentsByPermission = { ...me.departmentsByPermission, 'documents:upload': ['d-it'] };
    renderRoutes(routes, { path: '/contracts/upload', me });
    await screen.findByRole('heading', { level: 1, name: 'Upload documents' });
    expect(screen.queryByRole('textbox', { name: /Department/ })).not.toBeInTheDocument();
    expect(screen.getByText(/Documents are added to/)).toHaveTextContent('IT');
    const notice = screen.getByTestId('recorded-mode-notice');
    expect(notice).toHaveTextContent('only the bundled sample documents can be read');
    expect(notice).toHaveTextContent('MODEL_PROVIDER=auto');
  });

  it('streams progress for at most three files and polls the rest', async () => {
    let uploaded = 0;
    let streams = 0;
    let polls = 0;
    mockApi([
      route('POST', /^\/api\/v1\/documents$/, () => {
        uploaded += 1;
        return json(
          { document: { id: `${DOCUMENT_ID}-${uploaded}`, status: 'received' }, jobId: JOB_ID },
          { status: 202 },
        );
      }),
      route('GET', /\/jobs\/[^/]+\/events$/, () => {
        streams += 1;
        return sse(
          `event: job\ndata: ${JSON.stringify(job('succeeded', 10, 'done'))}\n\n`,
          'event: end\ndata: {}\n\n',
        );
      }),
      route('GET', /\/jobs\/[^/]+$/, () => {
        polls += 1;
        return json(job('succeeded', 10, 'done'));
      }),
      route('GET', /^\/api\/v1\/documents\/[^/]+$/, () =>
        json({ id: DOCUMENT_ID, status: 'processed', contractId: CONTRACT_ID }),
      ),
    ]);
    renderRoutes(routes, { path: '/contracts/upload', me: makeMe('Owner') });
    await screen.findByRole('heading', { level: 1, name: 'Upload documents' });
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(
      input,
      ['a', 'b', 'c', 'd', 'e', 'f'].map((n) => pdfFile(`${n}.pdf`)),
    );
    await waitFor(() => expect(screen.getAllByText('Done')).toHaveLength(6));
    expect(streams).toBeLessThanOrEqual(3);
    expect(streams + polls).toBe(6);
  });
});
