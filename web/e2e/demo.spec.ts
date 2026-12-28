import { fileURLToPath } from 'node:url';

import type { Page } from '@playwright/test';

import { expect, expectNoSeriousA11yViolations, signIn, test } from './support';

// The demo script (docs/demo-script.md) end to end, as one user session: upload, fields with
// quotes, edit, trigger the alert check, import the budget, allocate an invoice by resolving its
// exception, search, chat and the audit log. Uses samples no other spec uploads (C07, I15).
const SAMPLES = fileURLToPath(new URL('../../samples/out/', import.meta.url));
const PROCESSING_TIMEOUT = 120_000;

async function upload(page: Page, relative: string) {
  await page.goto('/contracts/upload');
  await expect(page.getByRole('heading', { level: 1, name: 'Upload documents' })).toBeVisible();
  await page.locator('input[type="file"]').setInputFiles(`${SAMPLES}${relative}`);
  const item = page.getByTestId('upload-item').first();
  await expect(item.getByTestId('upload-status')).toHaveText('Done', {
    timeout: PROCESSING_TIMEOUT,
  });
  return item;
}

test.describe.configure({ mode: 'serial' });

test('demo run: from upload to the audit log', async ({ page }) => {
  test.setTimeout(600_000);
  await signIn(page, 'admin', '/');
  await expect(page.getByRole('heading', { level: 1, name: 'Dashboard' })).toBeVisible();

  // 1. Upload a contract and open it.
  const item = await upload(page, 'contracts/C07-quantix-analytics-licence.pdf');
  await item.getByRole('link', { name: 'Open contract' }).click();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Software Licence Agreement' }),
  ).toBeVisible();

  // 2. Fields come with their page and quote; the source is highlighted on the PDF.
  const vendor = page.getByTestId('field-vendor_name');
  await expect(vendor.getByTestId('field-value')).toHaveText('Quantix Analytics GmbH');
  await page.getByRole('button', { name: 'Show source of Notice period (days)' }).click();
  await expect(page.getByTestId('pdf-highlight').first()).toBeVisible();

  // 3. Correct a value; the change is kept in the history.
  const notice = page.getByTestId('field-notice_period_days');
  await notice.getByRole('button', { name: 'Edit Notice period (days)' }).click();
  await notice.getByRole('textbox', { name: 'Notice period (days)' }).fill('60');
  await notice.getByRole('textbox', { name: /Reason for the change/ }).fill('Agreed in review');
  await notice.getByRole('button', { name: 'Save' }).click();
  await expect(notice.getByTestId('field-value')).toHaveText('60 days');
  await page.getByRole('tab', { name: 'History' }).click();
  await expect(page.getByTestId('history-entry').first()).toContainText('90 days → 60 days');

  // 4. Trigger the alert check (it also runs every day).
  await page.goto('/alerts');
  await expect(page.getByRole('heading', { level: 1, name: 'Alerts' })).toBeVisible();
  await page.getByRole('button', { name: 'Run check now' }).click();
  await expect(page.getByText('Alert check queued')).toBeVisible();

  // 5. Import the budget through the wizard.
  await page.goto('/budget/import');
  await page.locator('input[type="file"]').setInputFiles(`${SAMPLES}budget/budget-fy2027.xlsx`);
  await page.getByRole('button', { name: 'Next: map columns' }).click();
  await page.getByRole('button', { name: 'Next: preview' }).click();
  await page.getByRole('button', { name: 'Commit 30 lines as a new version' }).click();
  await expect(page.getByRole('heading', { name: 'Budget imported' })).toBeVisible();

  // 6. Upload an invoice without a project code and resolve its exception.
  await upload(page, 'invoices/I15-sentinel-missing-project-code.pdf');
  await page.goto('/exceptions');
  const exceptions = page.getByRole('table', { name: 'Allocation exceptions' });
  const confirm = exceptions.getByRole('button', { name: 'Confirm INV-20260015' });
  await expect(async () => {
    await page.reload();
    await expect(confirm).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: PROCESSING_TIMEOUT });
  await expect(exceptions.getByRole('row').filter({ hasText: 'INV-20260015' })).toContainText(
    'No project code',
  );
  await confirm.click();
  const overBudget = page.getByRole('dialog', { name: 'Over budget' });
  if (await overBudget.isVisible().catch(() => false)) {
    await overBudget.getByRole('textbox', { name: /Reason/ }).fill('Approved by the CFO');
    await overBudget.getByRole('button', { name: 'Confirm and post' }).click();
  }
  await expect(page.getByText('Allocation confirmed')).toBeVisible();
  await expect(exceptions.getByText('INV-20260015')).toHaveCount(0);

  // 7. Search across documents.
  await page.goto('/search?q=Quantix');
  const hit = page.getByTestId('search-hit').first();
  await expect(async () => {
    await page.reload();
    await expect(hit).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: PROCESSING_TIMEOUT });
  await expect(page.getByTestId('search-hit').filter({ hasText: 'Quantix' }).first()).toBeVisible();

  // 8. Ask a question; the answer cites the page.
  const question = page.getByRole('textbox', { name: 'Your question' });
  const answer = page.getByTestId('assistant-message').last();
  await expect(async () => {
    await page.goto('/chat');
    await question.fill('How fast does the contractor replace failed parts?');
    await question.press('Enter');
    await expect(answer).toHaveAttribute('data-answer-type', 'answered', { timeout: 20_000 });
  }).toPass({ timeout: PROCESSING_TIMEOUT });
  await expect(answer.getByTestId('citation').first()).toContainText('Page');

  // 9. The audit log shows who changed what.
  await page.goto('/admin?tab=audit');
  await page.getByRole('textbox', { name: 'Filter by action' }).fill('contract.field');
  await page.getByRole('option', { name: 'contract.field_updated' }).click();
  const audit = page.getByRole('table', { name: 'Audit log' });
  await expect(audit.getByRole('row').nth(1)).toContainText('Avery Admin');
  await expectNoSeriousA11yViolations(page);
});
