import {
  expect,
  expectNoSeriousA11yViolations,
  menuItems,
  signIn,
  test,
  user,
  USERS,
} from './support';

test.describe('sign-in page', () => {
  test('sends signed-out users to sign in and passes accessibility checks', async ({ page }) => {
    await page.goto('/');
    await expect(page).toHaveURL(/\/login\?returnTo=%2F/);
    await expect(page.getByRole('heading', { level: 1, name: 'Sign in' })).toBeVisible();
    await expectNoSeriousA11yViolations(page);
  });
});

for (const u of USERS) {
  test(`${u.username} signs in through mock OIDC and sees only the ${u.role} menu`, async ({
    page,
  }) => {
    await signIn(page, u.username);

    await expect(page.getByRole('heading', { level: 1, name: 'Dashboard' })).toBeVisible();
    expect(await menuItems(page)).toEqual(u.menu);

    await page.getByTestId('user-menu').click();
    await expect(page.getByTestId('user-menu')).toHaveAccessibleName(
      `${u.displayName} ${u.role} · ${u.departments} Account menu`,
    );
    await expect(page.getByTestId('user-role')).toHaveText([u.role]);
    await expect(page.getByTestId('user-departments')).toHaveText(u.departments);
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: 'Account' })).toBeHidden();

    await expectNoSeriousA11yViolations(page);

    if (u.forbidden) {
      await page.goto(u.forbidden);
      await expect(
        page.getByRole('heading', { name: 'You do not have access to this page' }),
      ).toBeVisible();
      await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible();
    }
  });
}

test('admin pages pass accessibility checks in light and dark themes', async ({ page }) => {
  await signIn(page, 'admin');
  const pages: [string, string][] = [
    ['/contracts', 'Contracts'],
    ['/review', 'Review queue'],
    ['/invoices', 'Invoices'],
    ['/budget', 'Budget'],
    ['/search?q=renewal', 'Search'],
    ['/chat', 'Chat'],
    ['/admin', 'Admin'],
    ['/no-such-page', 'Page not found'],
  ];
  for (const [path, heading] of pages) {
    await page.goto(path);
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
    await expectNoSeriousA11yViolations(page);
  }

  await page.getByRole('button', { name: 'Switch to dark theme' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-mantine-color-scheme', 'dark');
  for (const path of ['/', '/contracts', '/exceptions']) {
    await page.goto(path);
    await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible();
    await expectNoSeriousA11yViolations(page);
  }
});

test('a deep link survives sign-in, and sign-out ends the session', async ({ page }) => {
  await signIn(page, 'viewer.ops', '/vendors');
  await expect(page).toHaveURL(/\/vendors$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Vendors' })).toBeVisible();
  await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toContainText('Vendors');

  await page.getByTestId('user-menu').click();
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByRole('heading', { name: 'You have signed out' })).toBeVisible();

  await page.goto('/contracts');
  await expect(page).toHaveURL(/\/login/);
});

test('the sidebar collapses to icons and keeps accessible names', async ({ page }) => {
  await signIn(page, 'finance');
  await page.getByRole('button', { name: 'Collapse sidebar' }).click();
  const nav = page.getByRole('navigation', { name: 'Main' });
  await expect(nav.getByRole('link', { name: 'Invoices' })).toBeVisible();
  await nav.getByRole('link', { name: 'Invoices' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Invoices' })).toBeVisible();
  await page.getByRole('button', { name: 'Expand sidebar' }).click();
  expect(await menuItems(page)).toEqual(user('finance').menu);
});
