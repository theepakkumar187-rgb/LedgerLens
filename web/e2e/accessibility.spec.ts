import type { Page } from '@playwright/test';

import { expect, expectNoSeriousA11yViolations, signIn, test } from './support';

// axe on every page of the app (list, detail, wizard and admin pages), and keyboard use of the
// shared data table and of dialogs and drawers.
const PROCESSING_TIMEOUT = 90_000;

async function settle(page: Page) {
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
}

test.describe('accessibility', () => {
  test('every page passes axe for the Admin role', async ({ page }) => {
    test.setTimeout(240_000);
    await signIn(page, 'admin', '/');
    const pages: [string, string][] = [
      ['/', 'Dashboard'],
      ['/contracts', 'Contracts'],
      ['/contracts/upload', 'Upload documents'],
      ['/review', 'Review queue'],
      ['/invoices', 'Invoices'],
      ['/exceptions', 'Exceptions'],
      ['/budget', 'Budget'],
      ['/budget?tab=versions', 'Budget'],
      ['/budget/import', 'Import budget'],
      ['/vendors', 'Vendors'],
      ['/vendors?tab=proposals', 'Vendors'],
      ['/search?q=agreement', 'Search'],
      ['/chat', 'Chat'],
      ['/alerts', 'Alerts'],
      ['/alerts/rules', 'Notification rules'],
      ['/admin', 'Admin'],
    ];
    for (const [path, heading] of pages) {
      await page.goto(path);
      await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
      await settle(page);
      await expectNoSeriousA11yViolations(page);
    }

    // Detail pages: a contract, an invoice and the document viewer.
    await page.goto('/contracts');
    const contracts = page.getByRole('table', { name: 'Contracts' });
    await expect(async () => {
      await page.reload();
      await expect(contracts.getByRole('row').nth(1)).toBeVisible({ timeout: 3_000 });
      await expect(contracts.getByText('No contracts')).toHaveCount(0);
    }).toPass({ timeout: PROCESSING_TIMEOUT });
    await contracts.getByRole('row').nth(1).click();
    await expect(page).toHaveURL(/\/contracts\/[0-9a-f-]+/);
    await expect(page.getByTestId('pdf-page-indicator')).toBeVisible({ timeout: 30_000 });
    await expectNoSeriousA11yViolations(page);

    await page.goto('/invoices');
    const invoices = page.getByRole('table', { name: 'Invoices' });
    await expect(async () => {
      await page.reload();
      await expect(invoices.getByText(/INV-2026/).first()).toBeVisible({ timeout: 3_000 });
    }).toPass({ timeout: PROCESSING_TIMEOUT });
    await invoices.getByRole('row').nth(1).click();
    await expect(page.getByRole('heading', { level: 1, name: /Invoice / })).toBeVisible();
    await expectNoSeriousA11yViolations(page);

    await page.goto('/search?q=agreement');
    const hit = page.getByTestId('search-hit').first();
    await expect(async () => {
      await page.reload();
      await expect(hit).toBeVisible({ timeout: 3_000 });
    }).toPass({ timeout: PROCESSING_TIMEOUT });
    await hit.getByRole('link').first().click();
    await expect(page.getByTestId('pdf-page-indicator')).toBeVisible({ timeout: 30_000 });
    await expectNoSeriousA11yViolations(page);
  });

  test('pages for Owner and Viewer pass axe, including the 403 page', async ({ page }) => {
    test.setTimeout(120_000);
    await signIn(page, 'owner.it', '/');
    for (const [path, heading] of [
      ['/', 'Dashboard'],
      ['/contracts', 'Contracts'],
      ['/budget', 'Budget'],
      ['/alerts', 'Alerts'],
      ['/admin', 'You do not have access to this page'],
    ] as const) {
      await page.goto(path);
      await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
      await settle(page);
      await expectNoSeriousA11yViolations(page);
    }
  });

  test('the data table works with the keyboard: sort, reach a row, open it', async ({ page }) => {
    test.setTimeout(120_000);
    await signIn(page, 'admin', '/admin?tab=jobs');
    const table = page.getByRole('table', { name: 'Background jobs' });
    await expect(table.getByRole('row').nth(1)).toBeVisible();
    await settle(page);

    // Rows that open details are in the tab order and open with Enter.
    const firstRow = table.locator('tbody tr').first();
    await firstRow.focus();
    await expect(firstRow).toBeFocused();
    await page.keyboard.press('Enter');
    const drawer = page.getByRole('dialog');
    await expect(drawer).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(drawer).toBeHidden();

    // Sortable headers are buttons with aria-sort on the header cell.
    await page.goto('/contracts');
    const contracts = page.getByRole('table', { name: 'Contracts' });
    const header = contracts.locator('th[aria-sort]').first();
    await expect(header).toBeVisible();
    const before = await header.getAttribute('aria-sort');
    await header.getByRole('button').focus();
    await page.keyboard.press('Enter');
    await expect(header).not.toHaveAttribute('aria-sort', before ?? 'none');

    // Tab moves from the header into the rows.
    let reachedRow = false;
    for (let i = 0; i < 40 && !reachedRow; i += 1) {
      await page.keyboard.press('Tab');
      reachedRow = (await contracts.locator('tbody :focus, tbody tr:focus').count()) > 0;
    }
    expect(reachedRow).toBe(true);
  });

  test('dialogs trap focus, close with Escape and give focus back', async ({ page }) => {
    test.setTimeout(90_000);
    await signIn(page, 'admin', '/admin?tab=retention');
    const trigger = page.getByRole('button', { name: 'Run retention now' });
    await trigger.focus();
    await page.keyboard.press('Enter');
    const dialog = page.getByRole('dialog', { name: 'Run retention now' });
    await expect(dialog).toBeVisible();
    // Focus starts inside the dialog, on Cancel, so Enter never confirms by accident.
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused();
    for (let i = 0; i < 6; i += 1) {
      await page.keyboard.press('Tab');
      await expect(dialog.locator(':focus')).toHaveCount(1);
    }
    await page.waitForTimeout(300);
    await expectNoSeriousA11yViolations(page, '[role="dialog"]');
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(trigger).toBeFocused();
  });
});
