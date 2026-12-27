"""OIDC access token validation against the issuer's JWKS (RS256 only)."""

from __future__ import annotations

from typing import Any, Protocol

import jwt
from jwt import PyJWK, PyJWKClient, PyJWKSet

from ledgerlens.core.errors import Unauthorized

ALLOWED_ALGORITHMS = ["RS256"]


class SigningKeyResolver(Protocol):
    def key_for(self, token: str) -> Any: ...


class JwksUrlResolver:
    """Fetches and caches the issuer's JWKS over HTTPS (Entra ID and other real IdPs)."""

    def __init__(self, url: str) -> None:
        self._client = PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=10)

    def key_for(self, token: str) -> Any:
        try:
            return self._client.get_signing_key_from_jwt(token).key
        except jwt.PyJWKClientError as exc:
            raise Unauthorized("signing key not found") from exc


class StaticJwksResolver:
    """An in-memory JWKS (the in-process mock OIDC provider and tests)."""

    def __init__(self, jwks: dict[str, Any]) -> None:
        self._set = PyJWKSet.from_dict(jwks)

    def key_for(self, token: str) -> Any:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except jwt.PyJWTError as exc:
            raise Unauthorized("malformed token") from exc
        key: PyJWK
        for key in self._set.keys:
            if key.key_id == kid:
                return key.key
        raise Unauthorized("signing key not found")


class TokenVerifier:
    def __init__(self, *, issuer: str, audience: str, resolver: SigningKeyResolver) -> None:
        self.issuer = issuer
        self.audience = audience
        self.resolver = resolver

    def verify(self, token: str) -> dict[str, Any]:
        key = self.resolver.key_for(token)
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key,
                algorithms=ALLOWED_ALGORITHMS,
                audience=self.audience,
                issuer=self.issuer,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
                leeway=30,
            )
        except jwt.ExpiredSignatureError as exc:
            raise Unauthorized("token expired", code="auth.token_expired") from exc
        except jwt.PyJWTError as exc:
            raise Unauthorized("invalid token", code="auth.invalid_token") from exc
        return claims


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()
