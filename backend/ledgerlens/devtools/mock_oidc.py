"""Mock OIDC provider for local development and tests (ADR 0003).

Mounted at /mock-oidc only when OIDC_PROVIDER=mock and APP_ENV is local or test. It implements the
authorization code flow with PKCE (S256 only), refresh tokens, discovery, JWKS, userinfo and
end-session, and signs RS256 tokens for the seeded users in `mock_users.py`. The sign-in page is a
user picker; there are no passwords.
"""

from __future__ import annotations

import base64
import hashlib
import html
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import APIRouter, Form, Header, Query
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from jwt.algorithms import RSAAlgorithm

from ledgerlens.core.authz import public
from ledgerlens.core.config import Settings, resolve_path
from ledgerlens.devtools.mock_users import MOCK_USERS, MOCK_USERS_BY_NAME, MockUser

CODE_TTL_SECONDS = 120
REFRESH_TTL_SECONDS = 12 * 3600
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def pkce_challenge(verifier: str) -> str:
    return _b64url(hashlib.sha256(verifier.encode("ascii")).digest())


def is_loopback_uri(uri: str) -> bool:
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and (parts.hostname or "") in LOOPBACK_HOSTS


@dataclass
class _AuthCode:
    username: str
    client_id: str
    redirect_uri: str
    code_challenge: str
    nonce: str | None
    scope: str
    expires_at: float


@dataclass
class _RefreshToken:
    username: str
    client_id: str
    scope: str
    expires_at: float


class OidcError(Exception):
    def __init__(self, error: str, description: str, status: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status = status


def _load_or_create_key(path: Path | None) -> rsa.RSAPrivateKey:
    if path is not None and path.is_file():
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise ValueError("mock OIDC key must be RSA")
        return key
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        path.write_bytes(pem)
        path.chmod(0o600)
    return key


class MockOidcProvider:
    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        client_id: str,
        key_path: Path | None = None,
        token_ttl_seconds: int = 3600,
    ) -> None:
        self.issuer = issuer.rstrip("/")
        self.audience = audience
        self.client_id = client_id
        self.token_ttl_seconds = token_ttl_seconds
        self._key = _load_or_create_key(key_path)
        public_jwk: dict[str, Any] = RSAAlgorithm.to_jwk(self._key.public_key(), as_dict=True)
        thumb = hashlib.sha256(f"{public_jwk['e']}.{public_jwk['n']}".encode()).digest()
        self.kid = _b64url(thumb)[:16]
        self._public_jwk = {**public_jwk, "kid": self.kid, "use": "sig", "alg": "RS256"}
        self._codes: dict[str, _AuthCode] = {}
        self._refresh: dict[str, _RefreshToken] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_settings(cls, settings: Settings) -> MockOidcProvider:
        key_path = (
            resolve_path(settings.oidc_mock_key_file) if settings.oidc_mock_key_file else None
        )
        return cls(
            issuer=settings.oidc_issuer,
            audience=settings.oidc_audience,
            client_id=settings.oidc_client_id,
            key_path=key_path,
            token_ttl_seconds=settings.oidc_token_ttl_seconds,
        )

    # ---------------------------------------------------------------- keys and tokens

    def jwks(self) -> dict[str, Any]:
        return {"keys": [dict(self._public_jwk)]}

    def _sign(self, claims: dict[str, Any]) -> str:
        return jwt.encode(claims, self._key, algorithm="RS256", headers={"kid": self.kid})

    def _identity_claims(self, user: MockUser) -> dict[str, Any]:
        return {
            "sub": user.subject,
            "email": user.email,
            "email_verified": True,
            "name": user.display_name,
            "preferred_username": user.username,
            "groups": list(user.groups),
        }

    def mint_access_token(
        self,
        username: str,
        *,
        scope: str = "openid profile email",
        ttl_seconds: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> str:
        user = MOCK_USERS_BY_NAME[username]
        now = int(time.time())
        claims = {
            **self._identity_claims(user),
            "iss": self.issuer,
            "aud": self.audience,
            "azp": self.client_id,
            "iat": now,
            "nbf": now,
            "exp": now + (ttl_seconds if ttl_seconds is not None else self.token_ttl_seconds),
            "scope": scope,
            "jti": secrets.token_urlsafe(12),
            **(extra or {}),
        }
        return self._sign(claims)

    def _id_token(self, user: MockUser, nonce: str | None) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            **self._identity_claims(user),
            "iss": self.issuer,
            "aud": self.client_id,
            "iat": now,
            "exp": now + self.token_ttl_seconds,
            "auth_time": now,
        }
        if nonce:
            claims["nonce"] = nonce
        return self._sign(claims)

    def _token_response(self, username: str, client_id: str, scope: str, nonce: str | None) -> Any:
        user = MOCK_USERS_BY_NAME[username]
        refresh = secrets.token_urlsafe(32)
        with self._lock:
            self._refresh[refresh] = _RefreshToken(
                username, client_id, scope, time.time() + REFRESH_TTL_SECONDS
            )
        return {
            "access_token": self.mint_access_token(username, scope=scope),
            "id_token": self._id_token(user, nonce),
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_in": self.token_ttl_seconds,
            "scope": scope,
        }

    # ---------------------------------------------------------------- flow

    def validate_authorize(
        self,
        *,
        response_type: str,
        client_id: str,
        redirect_uri: str,
        code_challenge: str | None,
        code_challenge_method: str | None,
    ) -> None:
        if client_id != self.client_id:
            raise OidcError("unauthorized_client", "unknown client_id")
        if not is_loopback_uri(redirect_uri):
            raise OidcError("invalid_request", "redirect_uri must be a loopback URL in mock mode")
        if response_type != "code":
            raise OidcError("unsupported_response_type", "only response_type=code is supported")
        if not code_challenge or code_challenge_method != "S256":
            raise OidcError("invalid_request", "PKCE with code_challenge_method=S256 is required")

    def issue_code(
        self,
        *,
        username: str,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        nonce: str | None,
        scope: str,
    ) -> str:
        if username not in MOCK_USERS_BY_NAME:
            raise OidcError("access_denied", "unknown user")
        code = secrets.token_urlsafe(32)
        with self._lock:
            self._codes[code] = _AuthCode(
                username,
                client_id,
                redirect_uri,
                code_challenge,
                nonce,
                scope,
                time.time() + CODE_TTL_SECONDS,
            )
        return code

    def exchange_code(
        self, *, code: str, client_id: str, redirect_uri: str, code_verifier: str
    ) -> Any:
        with self._lock:
            entry = self._codes.pop(code, None)
        if entry is None or entry.expires_at < time.time():
            raise OidcError("invalid_grant", "authorization code is invalid or expired")
        if entry.client_id != client_id or entry.redirect_uri != redirect_uri:
            raise OidcError("invalid_grant", "client_id or redirect_uri does not match")
        if not secrets.compare_digest(pkce_challenge(code_verifier), entry.code_challenge):
            raise OidcError("invalid_grant", "PKCE verification failed")
        return self._token_response(entry.username, client_id, entry.scope, entry.nonce)

    def refresh(self, *, refresh_token: str, client_id: str) -> Any:
        with self._lock:
            entry = self._refresh.pop(refresh_token, None)
        if entry is None or entry.expires_at < time.time() or entry.client_id != client_id:
            raise OidcError("invalid_grant", "refresh token is invalid or expired")
        return self._token_response(entry.username, client_id, entry.scope, None)

    def userinfo(self, access_token: str) -> dict[str, Any]:
        try:
            claims: dict[str, Any] = jwt.decode(
                access_token,
                self._key.public_key(),
                algorithms=["RS256"],
                audience=self.audience,
                issuer=self.issuer,
            )
        except jwt.PyJWTError as exc:
            raise OidcError("invalid_token", "access token is not valid", status=401) from exc
        return {k: claims[k] for k in self._identity_claims(MOCK_USERS[0]) if k in claims}

    def discovery(self) -> dict[str, Any]:
        base = self.issuer
        return {
            "issuer": base,
            "authorization_endpoint": f"{base}/authorize",
            "token_endpoint": f"{base}/token",
            "userinfo_endpoint": f"{base}/userinfo",
            "jwks_uri": f"{base}/jwks",
            "end_session_endpoint": f"{base}/logout",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": ["openid", "profile", "email", "offline_access"],
            "claims_supported": [
                "sub",
                "email",
                "name",
                "preferred_username",
                "groups",
            ],
        }


# -------------------------------------------------------------------- HTTP


def _error_json(err: OidcError) -> JSONResponse:
    return JSONResponse(
        {"error": err.error, "error_description": err.description},
        status_code=err.status,
        headers={"Cache-Control": "no-store"},
    )


_PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
}


def _login_page(params: dict[str, str]) -> str:
    hidden = "".join(
        f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">'
        for k, v in params.items()
    )
    rows = "".join(
        f'<li><button type="submit" name="username" value="{html.escape(user.username)}">'
        f'<span class="name">{html.escape(user.display_name)}</span>'
        f'<span class="meta">{html.escape(user.username)} &middot; {html.escape(user.summary)}'
        "</span></button></li>"
        for user in MOCK_USERS
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in - LedgerLens mock identity provider</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#f1f3f5;
color:#1a1b1e;margin:0;display:flex;min-height:100vh;align-items:center;justify-content:center}}
main{{background:#fff;border:1px solid #dee2e6;border-radius:8px;padding:32px;width:420px;
box-shadow:0 1px 3px rgba(0,0,0,.08)}}
h1{{font-size:20px;margin:0 0 4px}} p{{color:#495057;margin:0 0 20px;font-size:14px}}
ul{{list-style:none;padding:0;margin:0;display:grid;gap:8px}}
button{{width:100%;text-align:left;border:1px solid #ced4da;background:#fff;border-radius:6px;
padding:12px 14px;cursor:pointer;display:flex;flex-direction:column;gap:2px;font:inherit}}
button:hover{{border-color:#1c7ed6;background:#e7f5ff}}
button:focus-visible{{outline:3px solid #1c7ed6;outline-offset:2px}}
.name{{font-weight:600}} .meta{{font-size:13px;color:#495057}}
.note{{margin-top:20px;font-size:12px;color:#495057}}
</style></head>
<body><main>
<h1>Sign in to LedgerLens</h1>
<p>Development identity provider. Choose a synthetic user.</p>
<form method="post" action="authorize">{hidden}<ul>{rows}</ul></form>
<p class="note">Mock provider for local development only. No passwords are used.</p>
</main></body></html>"""


def build_router(provider: MockOidcProvider) -> APIRouter:
    router = APIRouter(prefix="/mock-oidc", include_in_schema=False, dependencies=[public()])

    @router.get("/.well-known/openid-configuration")
    def discovery() -> JSONResponse:
        return JSONResponse(provider.discovery())

    @router.get("/jwks")
    def jwks() -> JSONResponse:
        return JSONResponse(provider.jwks())

    @router.get("/authorize")
    def authorize_page(
        response_type: Annotated[str, Query()] = "",
        client_id: Annotated[str, Query()] = "",
        redirect_uri: Annotated[str, Query()] = "",
        scope: Annotated[str, Query()] = "openid",
        state: Annotated[str, Query()] = "",
        nonce: Annotated[str, Query()] = "",
        code_challenge: Annotated[str | None, Query()] = None,
        code_challenge_method: Annotated[str | None, Query()] = None,
        login_hint: Annotated[str, Query()] = "",
    ) -> Response:
        try:
            provider.validate_authorize(
                response_type=response_type,
                client_id=client_id,
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
            )
        except OidcError as err:
            return _error_json(err)
        if login_hint in MOCK_USERS_BY_NAME and code_challenge:
            code = provider.issue_code(
                username=login_hint,
                client_id=client_id,
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                nonce=nonce or None,
                scope=scope,
            )
            return _redirect_with_code(redirect_uri, code, state)
        params = {
            "response_type": response_type,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": scope,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge or "",
            "code_challenge_method": code_challenge_method or "",
        }
        return HTMLResponse(_login_page(params), headers=_PAGE_HEADERS)

    @router.post("/authorize")
    def authorize_submit(
        username: Annotated[str, Form()],
        response_type: Annotated[str, Form()],
        client_id: Annotated[str, Form()],
        redirect_uri: Annotated[str, Form()],
        code_challenge: Annotated[str, Form()],
        code_challenge_method: Annotated[str, Form()],
        scope: Annotated[str, Form()] = "openid",
        state: Annotated[str, Form()] = "",
        nonce: Annotated[str, Form()] = "",
    ) -> Response:
        try:
            provider.validate_authorize(
                response_type=response_type,
                client_id=client_id,
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
            )
            code = provider.issue_code(
                username=username,
                client_id=client_id,
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                nonce=nonce or None,
                scope=scope,
            )
        except OidcError as err:
            return _error_json(err)
        return _redirect_with_code(redirect_uri, code, state)

    @router.post("/token")
    def token(
        grant_type: Annotated[str, Form()],
        client_id: Annotated[str, Form()],
        code: Annotated[str, Form()] = "",
        redirect_uri: Annotated[str, Form()] = "",
        code_verifier: Annotated[str, Form()] = "",
        refresh_token: Annotated[str, Form()] = "",
    ) -> JSONResponse:
        try:
            if grant_type == "authorization_code":
                body = provider.exchange_code(
                    code=code,
                    client_id=client_id,
                    redirect_uri=redirect_uri,
                    code_verifier=code_verifier,
                )
            elif grant_type == "refresh_token":
                body = provider.refresh(refresh_token=refresh_token, client_id=client_id)
            else:
                raise OidcError("unsupported_grant_type", f"grant_type {grant_type} not supported")
        except OidcError as err:
            return _error_json(err)
        return JSONResponse(body, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    @router.get("/userinfo")
    def userinfo(authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
        scheme, _, token_value = (authorization or "").partition(" ")
        try:
            if scheme.lower() != "bearer" or not token_value:
                raise OidcError("invalid_token", "bearer token required", status=401)
            return JSONResponse(provider.userinfo(token_value.strip()))
        except OidcError as err:
            return _error_json(err)

    @router.get("/logout")
    def logout(
        post_logout_redirect_uri: Annotated[str, Query()] = "",
        state: Annotated[str, Query()] = "",
    ) -> Response:
        if post_logout_redirect_uri and is_loopback_uri(post_logout_redirect_uri):
            target = post_logout_redirect_uri
            if state:
                sep = "&" if "?" in target else "?"
                target = f"{target}{sep}{urlencode({'state': state})}"
            return RedirectResponse(target, status_code=302)
        return HTMLResponse(
            "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Signed out</title>"
            "</head><body><main><h1>Signed out</h1></main></body></html>",
            headers=_PAGE_HEADERS,
        )

    return router


def _redirect_with_code(redirect_uri: str, code: str, state: str) -> RedirectResponse:
    params = {"code": code}
    if state:
        params["state"] = state
    sep = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(f"{redirect_uri}{sep}{urlencode(params)}", status_code=302)
