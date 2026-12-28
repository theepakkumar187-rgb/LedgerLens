import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { routes } from '../app/routes';
import { makeMe } from '../test/fixtures';
import { json, mockApi, route } from '../test/mockApi';
import { renderRoutes } from '../test/render';

const NOW = '2026-12-30T10:00:00Z';

const viewer = {
  id: 'u2',
  subject: 'mock|viewer.it',
  email: 'viewer.it@ledgerlens.example',
  displayName: 'Vera Viewer',
  lastLoginAt: NOW,
  createdAt: NOW,
  grants: [
    {
      id: 'g1',
      role: 'Viewer',
      departmentId: 'd-it',
      departmentCode: 'IT',
      departmentName: 'IT',
      source: 'idp',
      grantedAt: NOW,
    },
  ],
};

const mappings = {
  allDepartmentRoles: ['Admin', 'Finance'],
  items: [{ group: 'LL-Viewers-IT', role: 'Viewer', departmentCode: 'IT' }],
  departments: [
    { id: 'd-it', code: 'IT', name: 'IT' },
    { id: 'd-ops', code: 'OPS', name: 'Operations' },
  ],
};

function connector(overrides: Record<string, unknown> = {}) {
  return {
    id: 'c1',
    name: 'SharePoint: IT Contracts library',
    kind: 'sharepoint',
    description: 'Graph delta sync (fixture mock).',
    departmentId: 'd-it',
    departmentName: 'IT',
    enabled: true,
    syncIntervalMinutes: 60,
    status: 'ok',
    lastSyncStartedAt: NOW,
    lastSyncFinishedAt: NOW,
    lastSuccessAt: NOW,
    nextSyncAt: NOW,
    lastErrorCode: null,
    lastError: null,
    consecutiveFailures: 0,
    hasCursor: true,
    fullResyncs: 1,
    tokenRefreshes: 2,
    lastFullResyncAt: NOW,
    importedItems: 2,
    seenItems: 4,
    etag: '"c1.3"',
    ...overrides,
  };
}

describe('admin', () => {
  it('adds an audited local role override with a reason', async () => {
    const calls = mockApi([
      route('GET', /^\/api\/v1\/users$/, () => json({ items: [viewer] })),
      route('GET', /^\/api\/v1\/users\/u2$/, () => json({ ...viewer, history: viewer.grants })),
      route('GET', /^\/api\/v1\/group-mappings$/, () => json(mappings)),
      route('POST', /^\/api\/v1\/users\/u2\/role-grants$/, () =>
        json({ id: 'g2' }, { status: 201 }),
      ),
    ]);
    renderRoutes(routes, { path: '/admin?tab=users', me: makeMe('Admin') });
    // The first test also pays for loading the lazy Admin page.
    const table = await screen.findByRole('table', { name: 'Users' }, { timeout: 5000 });
    await userEvent.click(await within(table).findByText('Vera Viewer'));
    const drawer = await screen.findByRole('dialog', { name: 'Vera Viewer' });
    expect(within(drawer).getByText('Managed in the IdP')).toBeInTheDocument();
    await userEvent.click(within(drawer).getByRole('textbox', { name: 'Role' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Viewer' }));
    await userEvent.click(within(drawer).getByRole('textbox', { name: 'Department' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Operations' }));
    await userEvent.type(within(drawer).getByRole('textbox', { name: /Reason/ }), 'Cover');
    await userEvent.click(within(drawer).getByRole('button', { name: 'Add role' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true));
    const post = calls.find((c) => c.method === 'POST');
    expect(await post?.clone().json()).toEqual({
      role: 'Viewer',
      departmentId: 'd-ops',
      reason: 'Cover',
    });
  });

  it('shows connector health and starts a manual sync', async () => {
    const calls = mockApi([
      route('GET', /^\/api\/v1\/connectors$/, () =>
        json({
          items: [
            connector(),
            connector({
              id: 'c2',
              name: 'Mailbox: invoices',
              kind: 'mailbox',
              status: 'throttled',
              lastError: 'Throttled by the source; retrying after 120 seconds.',
            }),
          ],
        }),
      ),
      route('GET', /^\/api\/v1\/external-projects$/, () => json({ items: [] })),
      route('POST', /^\/api\/v1\/connectors\/c1\/syncs$/, () =>
        json({ jobId: 'j1' }, { status: 202 }),
      ),
    ]);
    renderRoutes(routes, { path: '/admin?tab=connectors', me: makeMe('Admin') });
    expect(await screen.findByText('SharePoint: IT Contracts library')).toBeInTheDocument();
    expect(screen.getByText('Healthy')).toBeInTheDocument();
    expect(screen.getByText('Throttled')).toBeInTheDocument();
    expect(
      screen.getByText('Throttled by the source; retrying after 120 seconds.'),
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole('button', { name: 'Sync now: SharePoint: IT Contracts library' }),
    );
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/connectors/c1/syncs'))).toBe(
        true,
      ),
    );
  });

  it('retries a dead-lettered job after confirmation', async () => {
    const calls = mockApi([
      route('GET', /^\/api\/v1\/jobs$/, () =>
        json({
          items: [
            {
              id: 'j9',
              jobType: 'connectors.sync',
              status: 'dead',
              priority: 0,
              attempts: 6,
              maxAttempts: 6,
              nextRunAt: NOW,
              progressMessage: '',
              lastError: 'SourceUnavailable: 503',
              deadLetterReason: 'max_attempts_exhausted: SourceUnavailable: 503',
              requestedBy: null,
              requestedByName: null,
              createdAt: NOW,
              updatedAt: NOW,
              startedAt: NOW,
              finishedAt: NOW,
            },
          ],
          nextCursor: null,
          counts: { dead: 1, succeeded: 4 },
          jobTypes: ['connectors.sync'],
        }),
      ),
      route('POST', /^\/api\/v1\/jobs\/j9\/retries$/, () => json({}, { status: 202 })),
    ]);
    renderRoutes(routes, { path: '/admin?tab=jobs', me: makeMe('Admin') });
    const table = await screen.findByRole('table', { name: 'Background jobs' });
    expect(
      await within(table).findByText('max_attempts_exhausted: SourceUnavailable: 503'),
    ).toBeVisible();
    await userEvent.click(within(table).getByRole('button', { name: 'Retry connectors.sync job' }));
    const dialog = await screen.findByRole('dialog', { name: 'Retry the job' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true));
  });

  it('explains that retention archives and never deletes', async () => {
    mockApi([
      route('GET', /^\/api\/v1\/retention-rules$/, () =>
        json({
          items: [
            {
              id: 'r1',
              documentType: 'invoice',
              retainDays: 2555,
              enabled: true,
              description: 'Statutory period',
              eligibleNow: 3,
              createdAt: NOW,
              updatedAt: NOW,
              etag: '"r1.1"',
            },
          ],
          maxRules: 10,
          documentTypes: ['contract', 'invoice', 'purchase_order', 'other'],
        }),
      ),
    ]);
    renderRoutes(routes, { path: '/admin?tab=retention', me: makeMe('Admin') });
    const rules = await screen.findByRole('table', { name: 'Retention rules' });
    expect(within(rules).getByText('Invoices')).toBeInTheDocument();
    expect(within(rules).getByText('7 years after upload')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Run retention now' }));
    const dialog = await screen.findByRole('dialog', { name: 'Run retention now' });
    expect(within(dialog).getByText(/3 documents past an enabled rule/)).toBeInTheDocument();
    expect(within(dialog).getByText(/they are not deleted/)).toBeInTheDocument();
  });
});
