import { fileURLToPath } from 'node:url';

import { expect, expectNoSeriousA11yViolations, signIn, test } from './support';

// Sample contracts from `make samples`. The API and worker for e2e run against the test database,
// archived before each run, and replay recorded model responses for these exact files.
const SAMPLES = fileURLToPath(new URL('../../samples/out/contracts/', import.meta.url));
const PROCESSING_TIMEOUT = 90_000;

test.describe('contracts', () => {
  test('upload a contract, see its fields with sources, edit one and find it in the audit history', async ({
    page,
  }) => {
    test.setTimeout(180_000);
    await signIn(page, 'admin', '/contracts');
    await expect(page.getByRole('heading', { level: 1, name: 'Contracts' })).toBeVisible();
    await page.getByRole('link', { name: 'Upload documents' }).first().click();
    await expect(page.getByRole('heading', { level: 1, name: 'Upload documents' })).toBeVisible();
    await expectNoSeriousA11yViolations(page);

    await page
      .locator('input[type="file"]')
      .setInputFiles(`${SAMPLES}C01-brightwave-crm-subscription.pdf`);
    const item = page.getByTestId('upload-item').first();
    await expect(item.getByTestId('upload-status')).toHaveText('Done', {
      timeout: PROCESSING_TIMEOUT,
    });
    await item.getByRole('link', { name: 'Open contract' }).click();

    await expect(
      page.getByRole('heading', { level: 1, name: 'Cloud CRM Subscription Agreement' }),
    ).toBeVisible();
    const vendor = page.getByTestId('field-vendor_name');
    await expect(vendor.getByTestId('field-value')).toHaveText('Brightwave Software Ltd');
    await expect(vendor).toContainText('Page 1');
    await expect(page.getByTestId('field-annual_value').getByTestId('field-value')).toContainText(
      '48,000.00',
    );
    await expect(page.getByTestId('pdf-page-indicator')).toHaveText('Page 1 of 4');

    await page.getByRole('button', { name: 'Show source of Notice period (days)' }).click();
    await expect(page.getByTestId('pdf-highlight').first()).toBeVisible();
    await expect(page.getByTestId('pdf-page-indicator')).toHaveText(/Page \d of 4/);
    await expectNoSeriousA11yViolations(page);

    const notice = page.getByTestId('field-notice_period_days');
    await notice.getByRole('button', { name: 'Edit Notice period (days)' }).click();
    const input = notice.getByRole('textbox', { name: 'Notice period (days)' });
    await input.fill('75');
    await notice.getByRole('textbox', { name: /Reason for the change/ }).fill('Checked with legal');
    await notice.getByRole('button', { name: 'Save' }).click();
    await expect(notice.getByTestId('field-value')).toHaveText('75 days');
    await expect(notice.getByText('Edited')).toBeVisible();

    await page.getByRole('tab', { name: 'History' }).click();
    const entry = page.getByTestId('history-entry').first();
    await expect(entry).toContainText('Value corrected: Notice period (days)');
    await expect(entry).toContainText('Avery Admin');
    await expect(entry).toContainText('90 days → 75 days');
    await expect(entry).toContainText('Checked with legal');
    await expect(page.getByTestId('history-entry').last()).toContainText(
      'Extracted from the document',
    );
    await expectNoSeriousA11yViolations(page);

    await page
      .getByRole('navigation', { name: 'Breadcrumb' })
      .getByRole('link', { name: 'Contracts' })
      .click();
    const table = page.getByRole('table', { name: 'Contracts' });
    await expect(table.getByText('Cloud CRM Subscription Agreement')).toBeVisible();
    await expect(table.getByText('Brightwave Software Ltd')).toBeVisible();
    await expectNoSeriousA11yViolations(page);
  });

  test('values that fail verification wait in the review queue and can be confirmed', async ({
    page,
  }) => {
    test.setTimeout(180_000);
    await signIn(page, 'finance', '/contracts/upload');
    await page.getByRole('textbox', { name: /Department/ }).click();
    await page.getByRole('option', { name: 'Operations' }).click();
    await page
      .locator('input[type="file"]')
      .setInputFiles(`${SAMPLES}C04-corelink-managed-network.pdf`);
    await expect(page.getByTestId('upload-item').first().getByTestId('upload-status')).toHaveText(
      'Done',
      { timeout: PROCESSING_TIMEOUT },
    );

    await page
      .getByRole('navigation', { name: 'Main' })
      .getByRole('link', { name: 'Review queue' })
      .click();
    await expect(page.getByRole('heading', { level: 1, name: 'Review queue' })).toBeVisible();
    const review = page.getByRole('link', {
      name: 'Review End date of Managed Network Services Agreement',
    });
    await expect(review).toBeVisible();
    await expectNoSeriousA11yViolations(page);

    await review.click();
    await expect(page).toHaveURL(/field=end_date/);
    const end = page.getByTestId('field-end_date');
    await expect(end).toContainText('The quote does not state this value');
    await expect(page.getByTestId('pdf-highlight').first()).toBeVisible();
    await end.getByRole('button', { name: 'Confirm value' }).click();
    await expect(end.getByText('Confirmed')).toBeVisible();

    await page.getByRole('button', { name: 'Switch to dark theme' }).click();
    await expectNoSeriousA11yViolations(page);
  });
});
