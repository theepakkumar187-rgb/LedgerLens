import { defineConfig, devices } from '@playwright/test';

// E2E runs its own API and Vite servers on dedicated ports so it never attaches to another app
// that happens to use the default dev ports (5173, 8000). Postgres must be running (`make up`).
const E2E_PORT = Number(process.env.E2E_PORT ?? 5180);
const E2E_API_PORT = Number(process.env.E2E_API_PORT ?? 8013);
const localBaseURL = `http://127.0.0.1:${E2E_PORT}`;
const apiURL = `http://127.0.0.1:${E2E_API_PORT}`;
const singleProcess = process.env.PW_CHROMIUM_SINGLE_PROCESS === '1';
const E2E_DATABASE_URL =
  process.env.E2E_DATABASE_URL ??
  'postgresql+psycopg://ledgerlens:ledgerlens@127.0.0.1:5432/ledgerlens_test';

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  // Single-process Chromium (restricted sandboxes) is heavier per browser; keep concurrency low.
  workers: singleProcess ? 2 : undefined,
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? localBaseURL,
    trace: 'retain-on-failure',
    // Restricted sandboxes (for example an AI agent sandbox on macOS) block the Mach port
    // lookups Chromium child processes need; single-process mode avoids them.
    launchOptions: singleProcess
      ? { args: ['--single-process', '--no-zygote', '--no-sandbox'] }
      : {},
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } },
    },
  ],
  webServer: process.env.E2E_BASE_URL
    ? undefined
    : [
        {
          // API with the mock OIDC provider and a worker, against the test database (archived
          // before each run by e2e_reset, so samples can be uploaded again). The issuer must be
          // the URL the browser uses. Model calls replay recordings, so no API key is needed.
          command:
            `cd ../backend && uv run alembic upgrade head` +
            ` && uv run python -m ledgerlens.devtools.e2e_reset` +
            ` && (uv run python -m ledgerlens.worker & uv run uvicorn ledgerlens.api.app:app --host 127.0.0.1 --port ${E2E_API_PORT})`,
          url: `${apiURL}/health/ready`,
          reuseExistingServer: false,
          timeout: 120_000,
          env: {
            APP_ENV: 'local',
            DATABASE_URL: E2E_DATABASE_URL,
            OIDC_PROVIDER: 'mock',
            OIDC_ISSUER: `${apiURL}/mock-oidc`,
            LOG_LEVEL: 'WARNING',
            API_RATE_LIMIT_PER_MIN: '5000',
            MODEL_PROVIDER: 'recorded',
            EMBEDDINGS_PROVIDER: 'hash',
            RERANK_PROVIDER: 'none',
            RECORD_MODE: '0',
            OBJECT_STORE_BACKEND: 'local',
            OBJECT_STORE_LOCAL_PATH: '.local/tmp/e2e-objects',
            WORKER_POLL_INTERVAL_SECONDS: '0.3',
          },
        },
        {
          command: `pnpm exec vite --host 127.0.0.1 --port ${E2E_PORT} --strictPort`,
          url: localBaseURL,
          reuseExistingServer: false,
          env: {
            API_PROXY_TARGET: apiURL,
            VITE_OIDC_AUTHORITY: `${apiURL}/mock-oidc`,
            VITE_APP_ENV: 'e2e',
          },
        },
      ],
});
