# ADR 0003: Authentication with OIDC (Entra ID), groups mapped to roles and departments

- Status: Accepted, amended 2026-12-28 (token storage, see "Amendment"). IdP to be confirmed as Entra ID, see open questions in the v2 plan.
- Date: 2026-12-28

## Context

The client is expected to use Microsoft Entra ID. The original plan used a dev login locally and Cognito federated to Entra in production. Access depends on role (Admin, Owner, Finance, Viewer) and department, and must be enforced in search, chat and exports. Real Entra tenant access is not available during the local build.

## Decision

- The SPA is an OIDC public client using the authorization code flow with PKCE (S256) and sends the access token to the API as a bearer token. The API validates the token (issuer, audience, signature, expiry). See "Amendment" for where the SPA keeps tokens.
- Locally, a mock OIDC provider runs inside the API process in `local` and `test` environments only (`OIDC_PROVIDER=mock`). It issues signed tokens for seeded synthetic users with group claims. It is disabled and unreachable in any other environment.
- Production uses Microsoft Entra ID directly (`OIDC_PROVIDER=entra`). Cognito is not required.
- IdP group claims map to roles and departments through a configured mapping file (`OIDC_GROUP_MAPPING_FILE`). A user's effective roles and departments are recomputed at each login and stored with the session.
- Authorization is enforced in the service layer and in SQL filters. Postgres row-level security by department is the backstop: the app sets `app.user_id`, `app.roles` and `app.departments` with `SET LOCAL` per transaction.

## Consequences

- The same code path runs locally and in production; only the issuer changes.
- Entra group overage (more than 200 groups) needs a Graph lookup; handled in the AWS and Entra phase.
- RLS adds a small per-transaction cost and requires every department-scoped table to carry `department_id`.
- Tests can log in as any role without network access.

## Amendment: token storage in the SPA (2026-12-28)

The first version of this ADR said the API would hold the session in an HttpOnly cookie and that tokens would not be stored in browser storage. The local build instead uses `oidc-client-ts` in the browser and keeps the tokens in `sessionStorage`, with refresh-token renewal. This was a deliberate trade-off for the local phase:

- It keeps the API stateless (bearer tokens only, no session store, no CSRF handling) and works the same with the mock provider and with Entra ID.
- `sessionStorage` is per tab and is cleared when the tab closes. Access tokens live `OIDC_TOKEN_TTL_SECONDS` (1 hour by default).
- The risk is that any script running on the app origin (an XSS bug or a malicious dependency) can read the access and refresh tokens. Mitigations: React escaping and no `dangerouslySetInnerHTML`; a Content Security Policy on the built SPA (`script-src 'self'`, `connect-src` limited to the app, the API and the IdP, `object-src 'none'`; see `web/vite.config.ts`); `pnpm audit` and gitleaks in `make audit` and CI; CORS limited to the configured origins.

Before production with a real tenant, revisit this: either move to a backend-for-frontend session (the API completes the code flow and sets an `HttpOnly`, `Secure`, `SameSite=Lax` cookie, adding CSRF protection, and the browser never sees tokens), or keep browser tokens with Entra refresh-token rotation and short lifetimes. Serve the CSP as an HTTP header (adding `frame-ancestors 'none'`) when the SPA is hosted. CORS currently sets `allow_credentials=True` for local origins; that has no effect with bearer tokens but must be reviewed if cookies are introduced.
