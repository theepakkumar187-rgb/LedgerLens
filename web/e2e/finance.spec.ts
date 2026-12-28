import { fileURLToPath } from 'node:url';

import { expect, expectNoSeriousA11yViolations, signIn, test } from './support';

// The e2e reset (backend/ledgerlens/devtools/e2e_reset.py) loads the sample vendor master, a
// fresh FY2027 budget and three IT invoices: INV-20260001 (posts automatically), INV-20260013
// (vendor alias, not confirmed) and INV-20260017 (no project code). The worker processes them
// in recorded mode while the browser starts.
const BUDGET = fileURLToPath(
  new URL('../../samples/out/budget/budget-fy2027.xlsx', import.meta.url),
);
const PROCESSING_TIMEOUT = 90_000;

test.describe('finance', () => {
  test('Finance confirms an exception in one click and the invoice shows as posted', async ({
    page,
  }) => {
    test.setTimeout(180_000);
    await signIn(page, 'finance', '/exceptions');
    await expect(page.getByRole('heading', { level: 1, name: 'Exceptions' })).toBeVisible();
    const table = page.getByRole('table', { name: 'Allocation exceptions' });
    const confirm = table.getByRole('button', { name: 'Confirm INV-20260017' });
    await expect(async () => {
      await page.reload();
      await expect(confirm).toBeVisible({ timeout: 3_000 });
    }).toPass({ timeout: PROCESSING_TIMEOUT });
    const row = table.getByRole('row').filter({ hasText: 'INV-20260017' });
    await expect(row).toContainText('No project code');
    await expect(row).toContainText('CC-IT-100 / PRJ-CRM-01');
    await expectNoSeriousA11yViolations(page);

    await row.getByRole('button', { name: 'Review INV-20260017' }).click();
    const drawer = page.getByRole('dialog', { name: 'Allocate invoice INV-20260017' });
    await expect(drawer.getByText('Vendor matches')).toBeVisible();
    await expect(drawer.getByRole('radio', { name: /CC-IT-100 PRJ-CRM-01/ })).toBeChecked();
    // Let the slide-in transition finish before measuring contrast.
    await page.waitForTimeout(500);
    await expectNoSeriousA11yViolations(page, '[role="dialog"]');
    await drawer.getByRole('button', { name: 'Cancel' }).click();

    await confirm.click();
    await expect(page.getByText('Allocation confirmed')).toBeVisible();
    await expect(table.getByText('INV-20260017')).toHaveCount(0);

    await page
      .getByRole('navigation', { name: 'Main' })
      .getByRole('link', { name: 'Invoices' })
      .click();
    await expect(page.getByRole('heading', { level: 1, name: 'Invoices' })).toBeVisible();
    const invoices = page.getByRole('table', { name: 'Invoices' });
    const posted = invoices.getByRole('row').filter({ hasText: 'INV-20260017' });
    await expect(posted).toContainText('Posted');
    await expect(posted).toContainText('CC-IT-100 / PRJ-CRM-01');
    await expect(invoices.getByRole('row').filter({ hasText: 'INV-20260001' })).toContainText(
      'Posted automatically',
    );
    await expectNoSeriousA11yViolations(page);

    await posted.click();
    await expect(
      page.getByRole('heading', { level: 1, name: 'Invoice INV-20260017' }),
    ).toBeVisible();
    await expect(page.getByText('Quantity x unit price: passed')).toBeVisible();
    await page.getByRole('button', { name: /Show the source of Invoice number/ }).click();
    await expect(page.getByTestId('pdf-highlight').first()).toBeVisible();
    await expectNoSeriousA11yViolations(page);
  });

  test('Finance imports a budget through the wizard and sees the new version', async ({ page }) => {
    test.setTimeout(120_000);
    await signIn(page, 'finance', '/budget');
    await expect(page.getByRole('heading', { level: 1, name: 'Budget' })).toBeVisible();
    await page.getByRole('link', { name: 'Import budget' }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'Import budget' })).toBeVisible();
    await expectNoSeriousA11yViolations(page);

    await page.locator('input[type="file"]').setInputFiles(BUDGET);
    await expect(page.getByText('Merged cells: A1:H1')).toBeVisible();
    await expect(page.getByText('1 hidden row')).toBeVisible();
    await expect(page.getByText('2 sheets; only the chosen one is imported')).toBeVisible();
    await page.getByRole('button', { name: 'Next: map columns' }).click();
    await expect(page.getByRole('textbox', { name: 'Budget amount' })).toHaveValue('Budget');
    await expectNoSeriousA11yViolations(page);
    await page.getByRole('button', { name: 'Next: preview' }).click();

    await expect(page.getByText('1 duplicate line(s) found.')).toBeVisible();
    await expect(page.getByText('1 hidden row(s) skipped.')).toBeVisible();
    await expect(page.getByText(/Duplicate of row \d+/)).toBeVisible();
    await expectNoSeriousA11yViolations(page);
    await page.getByRole('button', { name: 'Commit 30 lines as a new version' }).click();

    await expect(page.getByRole('heading', { name: 'Budget imported' })).toBeVisible();
    await page.getByRole('button', { name: 'See versions and changes' }).click();
    await expect(page.getByRole('heading', { name: /Changes in FY2027 v\d+/ })).toBeVisible();
    await expect(page.getByText('0 changed')).toBeVisible();
    await expectNoSeriousA11yViolations(page);

    await page.getByRole('tab', { name: 'Budget and spend' }).click();
    const lines = page.getByRole('table', { name: 'Budget, spent and remaining per line' });
    await expect(lines.getByRole('row').filter({ hasText: 'PRJ-CRM-01' })).toBeVisible();
    await expectNoSeriousA11yViolations(page);
  });

  test('finance pages pass accessibility checks', async ({ page }) => {
    test.setTimeout(120_000);
    await signIn(page, 'finance', '/');
    await expect(page.getByText('Renewals due')).toBeVisible();
    await expect(page.getByText('Budget burn by department')).toBeVisible();
    await expectNoSeriousA11yViolations(page);
    for (const [path, heading] of [
      ['/vendors', 'Vendors'],
      ['/vendors?tab=proposals', 'Vendors'],
      ['/alerts', 'Alerts'],
      ['/alerts/rules', 'Notification rules'],
    ] as const) {
      await page.goto(path);
      await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
      await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
      await expectNoSeriousA11yViolations(page);
    }
    await expect(
      page.getByRole('heading', { name: 'Renewals and notice deadlines' }),
    ).toBeVisible();
  });
});
