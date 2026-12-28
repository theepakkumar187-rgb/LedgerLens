import AxeBuilder from '@axe-core/playwright';
import { test as base, expect, type BrowserContext, type Page } from '@playwright/test';

export { expect };

/**
 * Single-process Chromium (restricted sandboxes, PW_CHROMIUM_SINGLE_PROCESS=1) cannot open a
 * second browser context after the first one closes, so each test gets its own browser there.
 * Everywhere else the standard worker-scoped browser is used.
 */
export const test =
  process.env.PW_CHROMIUM_SINGLE_PROCESS === '1'
    ? base.extend<{ context: BrowserContext }>({
        context: async ({ playwright, launchOptions, baseURL, viewport, userAgent }, provide) => {
          const browser = await playwright.chromium.launch(launchOptions);
          const context = await browser.newContext({ baseURL, viewport, userAgent });
          await provide(context);
          await context.close();
          await browser.close();
        },
      })
    : base;

export interface MockUser {
  username: string;
  displayName: string;
  role: string;
  departments: string;
  menu: string[];
  /** A page the role must not open. */
  forbidden?: string;
}

// Seeded users of the mock OIDC provider (backend/ledgerlens/devtools/mock_users.py).
export const USERS: MockUser[] = [
  {
    username: 'admin',
    displayName: 'Avery Admin',
    role: 'Admin',
    departments: 'All departments',
    menu: [
      'Dashboard',
      'Contracts',
      'Review queue',
      'Invoices',
      'Exceptions',
      'Budget',
      'Vendors',
      'Search',
      'Chat',
      'Alerts',
      'Admin',
    ],
  },
  {
    username: 'owner.it',
    displayName: 'Olivia Owner',
    role: 'Owner',
    departments: 'IT',
    menu: [
      'Dashboard',
      'Contracts',
      'Review queue',
      'Invoices',
      'Budget',
      'Vendors',
      'Search',
      'Chat',
      'Alerts',
    ],
    forbidden: '/exceptions',
  },
  {
    username: 'finance',
    displayName: 'Felix Finance',
    role: 'Finance',
    departments: 'All departments',
    menu: [
      'Dashboard',
      'Contracts',
      'Review queue',
      'Invoices',
      'Exceptions',
      'Budget',
      'Vendors',
      'Search',
      'Chat',
      'Alerts',
    ],
    forbidden: '/admin',
  },
  {
    username: 'viewer.it',
    displayName: 'Vera Viewer',
    role: 'Viewer',
    departments: 'IT',
    menu: ['Dashboard', 'Contracts', 'Vendors', 'Search', 'Chat'],
    forbidden: '/invoices',
  },
  {
    username: 'viewer.ops',
    displayName: 'Omar Ops',
    role: 'Viewer',
    departments: 'Operations',
    menu: ['Dashboard', 'Contracts', 'Vendors', 'Search', 'Chat'],
    forbidden: '/budget',
  },
];

export function user(username: string): MockUser {
  const found = USERS.find((u) => u.username === username);
  if (!found) throw new Error(`unknown mock user ${username}`);
  return found;
}

/** Full authorization code + PKCE flow through the mock provider's sign-in page. */
export async function signIn(page: Page, username: string, startPath = '/') {
  await page.goto(startPath);
  await expect(page).toHaveURL(/\/login/);
  await page.getByRole('button', { name: 'Sign in with single sign-on' }).click();
  await expect(page).toHaveURL(/\/mock-oidc\/authorize/);
  await page.locator(`button[name="username"][value="${username}"]`).click();
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible();
}

export async function menuItems(page: Page): Promise<string[]> {
  const links = page.getByRole('navigation', { name: 'Main' }).getByRole('link');
  return (await links.allTextContents()).map((t) => t.trim());
}

/** Fails on any serious or critical WCAG 2.1 A/AA violation. */
export async function expectNoSeriousA11yViolations(page: Page, include?: string) {
  let builder = new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']);
  // A modal dialog dims the page behind it on purpose; check the dialog itself.
  if (include) builder = builder.include(include);
  const results = await builder.analyze();
  const blocking = results.violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => ({
      id: v.id,
      impact: v.impact,
      help: v.help,
      targets: v.nodes.map((n) => `${n.target.join(' ')}: ${n.failureSummary ?? ''}`),
    }));
  expect(blocking).toEqual([]);
}
