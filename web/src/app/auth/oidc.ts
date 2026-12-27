import { UserManager, WebStorageStateStore } from 'oidc-client-ts';

import { config } from '../../config';

let manager: UserManager | null = null;

/**
 * Authorization code flow with PKCE (S256) against the configured OIDC provider: the local mock
 * provider in development, Entra ID later. Tokens live in sessionStorage so they end with the tab.
 */
export function getUserManager(): UserManager {
  manager ??= new UserManager({
    authority: config.oidc.authority,
    client_id: config.oidc.clientId,
    redirect_uri: config.oidc.redirectUri(),
    post_logout_redirect_uri: config.oidc.postLogoutRedirectUri(),
    response_type: 'code',
    scope: config.oidc.scope,
    loadUserInfo: false,
    // Renew with the refresh token shortly before the access token expires.
    automaticSilentRenew: true,
    accessTokenExpiringNotificationTimeInSeconds: 120,
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
    stateStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });
  return manager;
}
