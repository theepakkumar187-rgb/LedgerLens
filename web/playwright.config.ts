import { defineConfig, devices } from '@playwright/test';

// E2E runs its own Vite server on a dedicated port so it never attaches to another app that
// happens to be using the default dev port 5173.
const E2E_PORT = Number(process.env.E2E_PORT ?? 5180);
const localBaseURL = `http://127.0.0.1:${E2E_PORT}`;

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? localBaseURL,
    trace: 'retain-on-failure',
    // Restricted sandboxes (for example an AI agent sandbox on macOS) block the Mach port
    // lookups Chromium child processes need; single-process mode avoids them.
    launchOptions:
      process.env.PW_CHROMIUM_SINGLE_PROCESS === '1'
        ? { args: ['--single-process', '--no-zygote', '--no-sandbox'] }
        : {},
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: process.env.E2E_BASE_URL
    ? undefined
    : {
        command: `pnpm exec vite --host 127.0.0.1 --port ${E2E_PORT} --strictPort`,
        url: localBaseURL,
        reuseExistingServer: false,
      },
});
