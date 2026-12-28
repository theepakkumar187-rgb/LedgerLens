"""Health, /me per role, 401 handling, the mock OIDC PKCE flow and Problem Details."""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from fastapi.testclient import TestClient

from ledgerlens.devtools.mock_oidc import MockOidcProvider

pytestmark = pytest.mark.integration

EXPECTED = {
    "admin": (["Admin"], ["IT", "OPS"], True),
    "owner.it": (["Owner"], ["IT"], False),
    "finance": (["Finance"], ["IT", "OPS"], True),
    "viewer.it": (["Viewer"], ["IT"], False),
    "viewer.ops": (["Viewer"], ["OPS"], False),
}


def test_health(client: TestClient) -> None:
    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert live.headers["x-request-id"]
    assert live.headers["x-content-type-options"] == "nosniff"
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ok", "checks": {"database": "ok", "migrations": "ok"}}


@pytest.mark.parametrize("username", sorted(EXPECTED))
def test_me_per_role(
    client: TestClient, auth_headers: dict[str, dict[str, str]], username: str
) -> None:
    response = client.get("/api/v1/me", headers=auth_headers[username])
    assert response.status_code == 200, response.text
    body = response.json()
    roles, departments, all_departments = EXPECTED[username]
    assert body["roles"] == roles
    # Per-test departments (tests/conftest.py `department`) may still sit in the principal cache.
    codes = [d["code"] for d in body["departments"] if not re.fullmatch(r"T[0-9a-f]{8}", d["code"])]
    assert sorted(codes) == departments
    assert body["allDepartments"] is all_departments
    assert body["email"] == f"{username}@ledgerlens.example"
    assert body["displayName"]
    assert "me:read" in body["permissions"]
    assert ("jobs:manage" in body["permissions"]) is (username == "admin")


def test_me_without_token_is_401_problem(client: TestClient) -> None:
    response = client.get("/api/v1/me", headers={"X-Request-Id": "req-abc"})
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["www-authenticate"].startswith("Bearer")
    body = response.json()
    assert body["code"] == "auth.unauthenticated"
    assert body["requestId"] == "req-abc"
    assert response.headers["x-request-id"] == "req-abc"


def test_invalid_and_expired_tokens_are_rejected(
    client: TestClient, oidc: MockOidcProvider
) -> None:
    garbage = client.get("/api/v1/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert garbage.status_code == 401
    expired = oidc.mint_access_token("admin", ttl_seconds=-120)
    response = client.get("/api/v1/me", headers={"Authorization": f"Bearer {expired}"})
    assert response.status_code == 401
    assert response.json()["code"] == "auth.token_expired"
    wrong_aud = oidc.mint_access_token("admin", extra={"aud": "someone-else"})
    assert (
        client.get("/api/v1/me", headers={"Authorization": f"Bearer {wrong_aud}"}).status_code
        == 401
    )
    forged = jwt.encode(
        {
            "sub": "mock|admin",
            "iss": oidc.issuer,
            "aud": oidc.audience,
            "exp": 9999999999,
            "iat": 1,
        },
        "a-forged-hmac-secret-that-is-long-enough",
        algorithm="HS256",
    )
    assert (
        client.get("/api/v1/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    )


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    return verifier, challenge


def test_authorization_code_pkce_flow(client: TestClient) -> None:
    discovery = client.get("/mock-oidc/.well-known/openid-configuration").json()
    assert discovery["code_challenge_methods_supported"] == ["S256"]
    assert client.get("/mock-oidc/jwks").json()["keys"][0]["alg"] == "RS256"

    verifier, challenge = _pkce()
    redirect_uri = "http://localhost:5173/auth/callback"
    params = {
        "response_type": "code",
        "client_id": "ledgerlens-web",
        "redirect_uri": redirect_uri,
        "scope": "openid profile email",
        "state": "st-1",
        "nonce": "n-1",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    page = client.get("/mock-oidc/authorize", params=params)
    assert page.status_code == 200
    assert "owner.it" in page.text
    assert "viewer.ops" in page.text
    assert "Content-Security-Policy" in page.headers

    login = client.post(
        "/mock-oidc/authorize", data={**params, "username": "owner.it"}, follow_redirects=False
    )
    assert login.status_code == 302
    location = urlsplit(login.headers["location"])
    query = parse_qs(location.query)
    assert f"{location.scheme}://{location.netloc}{location.path}" == redirect_uri
    assert query["state"] == ["st-1"]

    bad = client.post(
        "/mock-oidc/token",
        data={
            "grant_type": "authorization_code",
            "client_id": "ledgerlens-web",
            "code": query["code"][0],
            "redirect_uri": redirect_uri,
            "code_verifier": "wrong-verifier",
        },
    )
    assert bad.status_code == 400
    assert bad.json()["error"] == "invalid_grant"

    # A failed exchange burns the code; sign in again and exchange correctly.
    login = client.post(
        "/mock-oidc/authorize", data={**params, "username": "owner.it"}, follow_redirects=False
    )
    code = parse_qs(urlsplit(login.headers["location"]).query)["code"][0]
    tokens = client.post(
        "/mock-oidc/token",
        data={
            "grant_type": "authorization_code",
            "client_id": "ledgerlens-web",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        },
    ).json()
    assert tokens["token_type"] == "Bearer"
    id_claims = jwt.decode(tokens["id_token"], options={"verify_signature": False})
    assert id_claims["nonce"] == "n-1"
    assert id_claims["aud"] == "ledgerlens-web"
    me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert me.json()["roles"] == ["Owner"]
    userinfo = client.get(
        "/mock-oidc/userinfo", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    assert userinfo.json()["preferred_username"] == "owner.it"

    refreshed = client.post(
        "/mock-oidc/token",
        data={
            "grant_type": "refresh_token",
            "client_id": "ledgerlens-web",
            "refresh_token": tokens["refresh_token"],
        },
    )
    assert refreshed.status_code == 200
    reused = client.post(
        "/mock-oidc/token",
        data={
            "grant_type": "refresh_token",
            "client_id": "ledgerlens-web",
            "refresh_token": tokens["refresh_token"],
        },
    )
    assert reused.status_code == 400


def test_authorize_rejects_non_loopback_redirect_and_missing_pkce(client: TestClient) -> None:
    base = {"response_type": "code", "client_id": "ledgerlens-web", "code_challenge_method": "S256"}
    evil = client.get(
        "/mock-oidc/authorize",
        params={**base, "redirect_uri": "https://evil.example/cb", "code_challenge": "x"},
    )
    assert evil.status_code == 400
    no_pkce = client.get(
        "/mock-oidc/authorize", params={**base, "redirect_uri": "http://localhost:5173/cb"}
    )
    assert no_pkce.status_code == 400


def test_logout_redirects_to_loopback_only(client: TestClient) -> None:
    ok = client.get(
        "/mock-oidc/logout",
        params={"post_logout_redirect_uri": "http://localhost:5173/"},
        follow_redirects=False,
    )
    assert ok.status_code == 302
    other = client.get(
        "/mock-oidc/logout",
        params={"post_logout_redirect_uri": "https://evil.example/"},
        follow_redirects=False,
    )
    assert other.status_code == 200


def test_unknown_route_and_validation_errors_are_problem_details(
    client: TestClient, auth_headers: dict[str, dict[str, str]]
) -> None:
    missing = client.get("/api/v1/nothing-here")
    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"
    invalid = client.get("/api/v1/jobs/not-a-uuid", headers=auth_headers["admin"])
    assert invalid.status_code == 422
    body = invalid.json()
    assert body["code"] == "validation_failed"
    assert body["errors"][0]["pointer"] == "/path/job_id"


def test_me_scopes_each_permission_to_the_departments_of_its_roles(
    client: TestClient, oidc: MockOidcProvider
) -> None:
    # Owner in IT and Viewer in OPS: write permissions apply in IT only (review finding).
    token = oidc.mint_access_token(
        "viewer.ops",
        extra={
            "sub": "mock|mixed.owner-it.viewer-ops",
            "email": "mixed@ledgerlens.example",
            "name": "Mixed Groups",
            "groups": ["LL-Owners-IT", "LL-Viewers-OPS"],
        },
    )
    headers = {"Authorization": f"Bearer {token}"}
    body = client.get("/api/v1/me", headers=headers).json()
    assert body["roles"] == ["Owner", "Viewer"]
    by_code = {d["code"]: d["id"] for d in body["departments"]}
    it, ops = by_code["IT"], by_code["OPS"]
    scopes = body["departmentsByPermission"]
    for permission in ("contracts:edit", "documents:upload", "alerts:acknowledge", "invoices:read"):
        assert scopes[permission] == [it], permission
    assert sorted(scopes["contracts:read"]) == sorted([it, ops])
    assert body["aiProvider"] in ("anthropic", "recorded", "fake")

    upload = client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": ("c.pdf", b"%PDF-1.4 not really", "application/pdf")},
        data={"departmentId": ops},
    )
    assert upload.status_code == 422, upload.text
    assert upload.json()["errors"][0]["pointer"] == "/departmentId"
