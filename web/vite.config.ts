/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv, type Plugin } from 'vite';

// The dev server proxies the API so the app calls it same-origin. E2E points it at its own API.
const apiTarget = process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000';

function origin(url: string | undefined): string | null {
  if (!url) return null;
  try {
    return new URL(url).origin;
  } catch {
    return null;
  }
}

/**
 * Content Security Policy for the built SPA (ADR 0003): scripts only from the app's origin, and
 * network calls only to the app, the API and the OIDC provider. Mantine sets inline styles, so
 * styles allow 'unsafe-inline'. The dev server is left without a CSP because React Fast Refresh
 * injects an inline script.
 */
export function contentSecurityPolicy(env: Record<string, string | undefined>): string {
  // Same default as src/config.ts.
  const authority = env.VITE_OIDC_AUTHORITY ?? 'http://localhost:8000/mock-oidc';
  const extra = [origin(env.VITE_API_BASE_URL), origin(authority)].filter(
    (value): value is string => value !== null,
  );
  const remote = [...new Set(extra)].join(' ');
  const withRemote = (base: string) => (remote ? `${base} ${remote}` : base);
  return [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    withRemote("connect-src 'self'"),
    "worker-src 'self' blob:",
    "object-src 'none'",
    "base-uri 'self'",
    withRemote("form-action 'self'"),
  ].join('; ');
}

function cspPlugin(policy: string): Plugin {
  return {
    name: 'ledgerlens-csp',
    apply: 'build',
    transformIndexHtml() {
      return [
        {
          tag: 'meta',
          attrs: { 'http-equiv': 'Content-Security-Policy', content: policy },
          injectTo: 'head-prepend',
        },
      ];
    },
  };
}

export default defineConfig(({ mode }) => {
  const env = { ...loadEnv(mode, process.cwd(), 'VITE_'), ...process.env };
  const policy = contentSecurityPolicy(env);
  return {
    plugins: [react(), cspPlugin(policy)],
    server: {
      port: 5173,
      proxy: {
        '/api': apiTarget,
        '/health': apiTarget,
      },
    },
    preview: {
      headers: { 'Content-Security-Policy': policy },
    },
    build: {
      rollupOptions: {
        output: {
          manualChunks: {
            react: ['react', 'react-dom', 'react-router-dom'],
            mantine: [
              '@mantine/core',
              '@mantine/hooks',
              '@mantine/notifications',
              '@mantine/modals',
            ],
            query: ['@tanstack/react-query', 'openapi-fetch', 'oidc-client-ts'],
          },
        },
      },
    },
    test: {
      globals: true,
      environment: 'jsdom',
      setupFiles: ['./src/test/setup.ts'],
      include: ['src/**/*.test.{ts,tsx}'],
      css: false,
      // Node's Request (used by the generated client in jsdom) needs absolute URLs.
      env: { VITE_API_BASE_URL: 'http://localhost:3000' },
    },
  };
});
