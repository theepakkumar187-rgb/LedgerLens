// Runtime configuration from Vite env variables (see web/.env.example). Values are public: never
// put secrets in VITE_* variables.

const env = import.meta.env;

function origin(): string {
  return typeof window === 'undefined' ? 'http://localhost:5173' : window.location.origin;
}

export const config = {
  /** API base URL. Empty means same origin (the Vite dev server proxies /api and /health). */
  apiBaseUrl: env.VITE_API_BASE_URL ?? '',
  oidc: {
    authority: env.VITE_OIDC_AUTHORITY ?? 'http://localhost:8000/mock-oidc',
    clientId: env.VITE_OIDC_CLIENT_ID ?? 'ledgerlens-web',
    scope: env.VITE_OIDC_SCOPE ?? 'openid profile email offline_access',
    redirectUri: () => `${origin()}/auth/callback`,
    postLogoutRedirectUri: () => `${origin()}/signed-out`,
  },
  /** Shown as a badge in the header so nobody mistakes a dev or staging build for production. */
  environment: env.VITE_APP_ENV ?? (env.DEV ? 'local' : 'production'),
} as const;

export const isMockIdentityProvider = config.oidc.authority.includes('/mock-oidc');
