import { expect, expectNoSeriousA11yViolations, signIn, test } from './support';

// The e2e reset creates the default connectors (they never sync on their own during e2e) and a
// user without IdP roles, Nora Newstart, for the local override flow.
test.describe('admin', () => {
  test('Admin syncs the PPM connector and sees its run, items and projects', async ({ page }) => {
    test.setTimeout(120_000);
    await signIn(page, 'admin', '/admin?tab=connectors');
    await expect(page.getByRole('heading', { level: 2, name: 'Connectors' })).toBeVisible();
    const card = page.getByTestId('connector-card').filter({ hasText: 'PPM projects' });
    await expect(card).toBeVisible();
    await expectNoSeriousA11yViolations(page);

    await card.getByRole('button', { name: 'Sync now: PPM projects' }).click();
    await expect(card.getByText('Healthy')).toBeVisible({ timeout: 60_000 });
    await card.getByRole('button', { name: 'Details: PPM projects' }).click();
    const drawer = page.getByRole('dialog', { name: 'PPM projects' });
    await expect(drawer.getByRole('table', { name: 'Sync runs' })).toContainText('Succeeded');
    await drawer.getByRole('tab', { name: 'Items' }).click();
    await expect(drawer.getByRole('table', { name: /Items seen by PPM projects/ })).toContainText(
      'PRJ-CRM-01',
    );
    await page.waitForTimeout(500);
    await expectNoSeriousA11yViolations(page, '[role="dialog"]');
    await page.keyboard.press('Escape');
    await expect(drawer).toBeHidden();
    await expect(
      page.getByRole('table', { name: 'Projects synced from the PPM system' }),
    ).toContainText('CRM platform');
  });

  test('Admin adds and revokes a local role override, and both are in the audit log', async ({
    page,
  }) => {
    test.setTimeout(120_000);
    await signIn(page, 'admin', '/admin?tab=users');
    const users = page.getByRole('table', { name: 'Users' });
    await page.getByRole('textbox', { name: 'Search users' }).fill('Nora');
    await users.getByText('Nora Newstart').click();
    const drawer = page.getByRole('dialog', { name: 'Nora Newstart' });
    await expect(drawer.getByText('Add a local override')).toBeVisible();

    // A leftover grant from an interrupted run is revoked first.
    const leftover = drawer.getByRole('button', { name: /^Revoke / });
    while ((await leftover.count()) > 0) {
      await leftover.first().click();
      await page
        .getByRole('dialog', { name: 'Revoke local override' })
        .getByRole('button', {
          name: 'Revoke',
        })
        .click();
      await expect(page.getByRole('dialog', { name: 'Revoke local override' })).toBeHidden();
    }

    await drawer.getByRole('textbox', { name: 'Role' }).click();
    await page.getByRole('option', { name: 'Viewer' }).click();
    await drawer.getByRole('textbox', { name: 'Department' }).click();
    await page.getByRole('option', { name: 'Operations' }).click();
    await drawer.getByRole('textbox', { name: /Reason/ }).fill('Starts in Operations on Monday');
    await drawer.getByRole('button', { name: 'Add role' }).click();
    await expect(drawer.getByText('Viewer · Operations (local)')).toBeVisible();
    await page.waitForTimeout(500);
    await expectNoSeriousA11yViolations(page, '[role="dialog"]');

    await drawer.getByRole('button', { name: 'Revoke Viewer · Operations' }).click();
    const confirm = page.getByRole('dialog', { name: 'Revoke local override' });
    await confirm.getByRole('button', { name: 'Revoke' }).click();
    await expect(drawer.getByText('No active roles.')).toBeVisible();
    await page.keyboard.press('Escape');

    await page.getByRole('tab', { name: 'Audit log' }).click();
    await page.getByRole('textbox', { name: 'Filter by action' }).fill('user_role.');
    await page.getByRole('option', { name: 'user_role.granted' }).click();
    const audit = page.getByRole('table', { name: 'Audit log' });
    await expect(audit.getByRole('row').nth(1)).toContainText('Avery Admin');
    await audit.getByRole('row').nth(1).click();
    const entry = page.getByRole('dialog', { name: 'user_role.granted' });
    await expect(entry).toContainText('Starts in Operations on Monday');
    await page.keyboard.press('Escape');
    await expectNoSeriousA11yViolations(page);
  });

  test('every Admin area loads and passes accessibility checks', async ({ page }) => {
    test.setTimeout(150_000);
    await signIn(page, 'admin', '/admin');
    const areas = [
      ['Users and roles', 'Users'],
      ['Connectors', 'Projects from PPM'],
      ['Jobs', 'Dead-lettered'],
      ['Audit log', null],
      ['Access log', null],
      ['LLM usage', 'Recorded responses (no API key)'],
      ['Notification rules', 'New rule'],
      ['Retention', 'Run retention now'],
      ['Approvals', null],
      ['Search index', 'Indexed documents'],
    ] as const;
    for (const [tab, marker] of areas) {
      await page.getByRole('tab', { name: tab }).click();
      await expect(page.getByRole('heading', { level: 2, name: tab })).toBeVisible();
      if (marker) await expect(page.getByText(marker).first()).toBeVisible();
      await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
      await expectNoSeriousA11yViolations(page);
    }
    await page.getByRole('button', { name: 'Switch to dark theme' }).click();
    for (const tab of ['Connectors', 'Jobs', 'LLM usage', 'Retention']) {
      await page.getByRole('tab', { name: tab }).click();
      await expect(page.getByRole('heading', { level: 2, name: tab })).toBeVisible();
      await expectNoSeriousA11yViolations(page);
    }
  });

  test('Finance exports the monthly burn as CSV', async ({ page }) => {
    test.setTimeout(90_000);
    await signIn(page, 'finance', '/budget');
    await expect(page.getByRole('heading', { level: 1, name: 'Budget' })).toBeVisible();
    const download = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Export monthly burn (CSV)' }).click();
    const file = await download;
    expect(file.suggestedFilename()).toMatch(/^monthly-burn-FY\d{4}\.csv$/);
    const stream = await file.createReadStream();
    const chunks: Buffer[] = [];
    for await (const chunk of stream) chunks.push(chunk as Buffer);
    const text = Buffer.concat(chunks).toString('utf8');
    expect(text.split('\r\n')[0]).toBe(
      'month,fiscal_year,department_code,department_name,cost_centre,project_code,vendor,description,currency,budget,spent_in_month,spent_to_date,remaining,burn_percent',
    );
    await expect(page.getByText('Export ready')).toBeVisible();
  });
});
