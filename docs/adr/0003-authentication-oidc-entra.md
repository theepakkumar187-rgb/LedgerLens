# ADR 0003: Authentication with OIDC (Entra ID), groups mapped to roles and departments

- Status: Accepted (IdP to be confirmed as Entra ID, see open questions in the v2 plan)
- Date: 2026-12-28

## Context

The client is expected to use Microsoft Entra ID. The original plan used a dev login locally and Cognito federated to Entra in production. Access depends on role (Admin, Owner, Finance, Viewer) and department, and must be enforced in search, chat and exports. Real Entra tenant access is not available during the local build.

## Decision

- The API is an OIDC relying party using the authorization code flow with PKCE. The SPA receives a session from the API (HttpOnly cookie); tokens are not stored in browser storage.
- Locally, a mock OIDC provider runs inside the API process in `local` and `test` environments only (`OIDC_PROVIDER=mock`). It issues signed tokens for seeded synthetic users with group claims. It is disabled and unreachable in any other environment.
- Production uses Microsoft Entra ID directly (`OIDC_PROVIDER=entra`). Cognito is not required.
- IdP group claims map to roles and departments through a configured mapping file (`OIDC_GROUP_MAPPING_FILE`). A user's effective roles and departments are recomputed at each login and stored with the session.
- Authorization is enforced in the service layer and in SQL filters. Postgres row-level security by department is the backstop: the app sets `app.user_id`, `app.roles` and `app.departments` with `SET LOCAL` per transaction.

## Consequences

- The same code path runs locally and in production; only the issuer changes.
- Entra group overage (more than 200 groups) needs a Graph lookup; handled in the AWS and Entra phase.
- RLS adds a small per-transaction cost and requires every department-scoped table to carry `department_id`.
- Tests can log in as any role without network access.
