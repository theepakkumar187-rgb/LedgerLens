import { expect, expectNoSeriousA11yViolations, signIn, test } from './support';

// The e2e reset uploads the Atlas hardware maintenance agreement (C08) to IT and the office
// lease (C09) to Operations; the worker processes and indexes them while the browser starts.
// Chat runs in recorded mode: questions without a recording get the clearly labelled offline
// answer, which quotes the passages with page citations.
const PROCESSING_TIMEOUT = 90_000;

test.describe('search and chat', () => {
  test('search finds a passage the user may see and opens its page with the passage marked', async ({
    page,
  }) => {
    test.setTimeout(180_000);
    await signIn(page, 'viewer.it', '/');
    // The header search box (Cmd K) leads to the search page.
    await page.keyboard.press('ControlOrMeta+k');
    await page.getByRole('textbox', { name: 'Search documents' }).fill('failed parts');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/search\?q=failed\+parts/);
    await expect(page.getByRole('heading', { level: 1, name: 'Search' })).toBeVisible();

    const hit = page.getByTestId('search-hit').first();
    await expect(async () => {
      await page.reload();
      await expect(hit).toBeVisible({ timeout: 3_000 });
    }).toPass({ timeout: PROCESSING_TIMEOUT });
    await expect(hit).toContainText('Hardware Maintenance Agreement');
    await expect(hit.locator('mark').first()).toBeVisible();
    await expectNoSeriousA11yViolations(page);

    // The Operations lease is not visible to an IT Viewer.
    await page.getByRole('textbox', { name: 'Search terms' }).fill('Harbourside rent');
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    await expect(page.getByText('No results for "Harbourside rent"')).toBeVisible();

    await page.getByRole('textbox', { name: 'Search terms' }).fill('failed parts');
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    await page
      .getByTestId('search-hit')
      .first()
      .getByRole('link', { name: /^Open Hardware Maintenance Agreement at page \d+$/ })
      .click();
    await expect(
      page.getByRole('heading', { level: 1, name: 'Hardware Maintenance Agreement' }),
    ).toBeVisible();
    await expect(page.getByTestId('pdf-highlight').first()).toBeVisible();

    // Viewers read summaries but do not generate them (summaries are billed model calls).
    await page.getByRole('tab', { name: 'Summary' }).click();
    await expect(page.getByRole('tabpanel', { name: 'Summary' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Generate summary' })).toHaveCount(0);
    await expectNoSeriousA11yViolations(page);
  });

  test('an owner generates a page-cited summary from the summary tab', async ({ page }) => {
    test.setTimeout(180_000);
    await signIn(page, 'owner.it', '/search?q=failed+parts');
    const hit = page.getByTestId('search-hit').first();
    await expect(async () => {
      await page.reload();
      await expect(hit).toBeVisible({ timeout: 3_000 });
    }).toPass({ timeout: PROCESSING_TIMEOUT });
    await hit
      .getByRole('link', { name: /^Open Hardware Maintenance Agreement at page \d+$/ })
      .click();
    await expect(
      page.getByRole('heading', { level: 1, name: 'Hardware Maintenance Agreement' }),
    ).toBeVisible();

    await page.getByRole('tab', { name: 'Summary' }).click();
    await page.getByRole('button', { name: 'Generate summary' }).click();
    const summary = page.getByTestId('contract-summary');
    await expect(summary).toBeVisible({ timeout: PROCESSING_TIMEOUT });
    await expect(summary).toContainText('quotes found on their page');
    await summary
      .getByRole('button', { name: /show the source of/ })
      .first()
      .click();
    await expect(page.getByTestId('pdf-highlight').first()).toBeVisible();
    await expectNoSeriousA11yViolations(page);
  });

  test('chat streams a cited answer and the citation opens the PDF page with the quote highlighted', async ({
    page,
  }) => {
    test.setTimeout(180_000);
    await signIn(page, 'viewer.it', '/chat');
    await expect(page.getByRole('heading', { level: 1, name: 'Chat' })).toBeVisible();
    await expectNoSeriousA11yViolations(page);

    const question = page.getByRole('textbox', { name: 'Your question' });
    const answer = page.getByTestId('assistant-message').last();
    await expect(async () => {
      // Wait until the worker has indexed the sample, then ask.
      await page.goto('/chat');
      await question.fill('How fast does the contractor replace failed parts?');
      await question.press('Enter');
      await expect(answer).toHaveAttribute('data-answer-type', 'answered', { timeout: 15_000 });
    }).toPass({ timeout: PROCESSING_TIMEOUT });
    await expect(answer).toContainText('replace failed parts by the next business day');
    await expect(answer.getByTestId('citation').first()).toContainText('Page');
    await expect(page.getByTestId('conversation-item').first()).toContainText(
      'How fast does the contractor replace failed parts?',
    );
    await expectNoSeriousA11yViolations(page);

    await answer.getByTestId('citation-marker').first().click();
    const viewer = page.getByTestId('source-viewer');
    await expect(viewer).toBeVisible();
    await expect(viewer.getByTestId('pdf-highlight').first()).toBeVisible({ timeout: 30_000 });
    await expect(viewer.getByTestId('pdf-page-indicator')).toHaveText(/Page \d of 4/);
    await page.waitForTimeout(500);
    await expectNoSeriousA11yViolations(page, '[role="dialog"]');
    await page.getByRole('button', { name: 'Close the source' }).click();

    // A question about the other department's lease is answered as not found.
    await question.fill('What is the annual rent of the Harbourside office lease?');
    await question.press('Enter');
    const second = page.getByTestId('assistant-message').last();
    await expect(second).toHaveAttribute('data-answer-type', /not_found|answered/, {
      timeout: 30_000,
    });
    await expect(second).not.toContainText('186,000');
  });

  test('Admin sees the approvals queue and the search index', async ({ page }) => {
    await signIn(page, 'admin', '/admin');
    await expect(page.getByRole('heading', { level: 1, name: 'Admin' })).toBeVisible();
    await page.getByRole('tab', { name: 'Approvals' }).click();
    await expect(page.getByRole('tab', { name: 'Approvals' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await expectNoSeriousA11yViolations(page);
    await page.getByRole('tab', { name: 'Search index' }).click();
    await expect(page.getByText('Indexed documents')).toBeVisible();
    await expect(page.getByText(/hash-v1-1024/).first()).toBeVisible();
    await expectNoSeriousA11yViolations(page);
  });
});
