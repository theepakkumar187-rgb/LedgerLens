import pytest

from ledgerlens.core.errors import (
    NotFound,
    PreconditionFailed,
    PreconditionRequired,
    RateLimited,
    Unauthorized,
    problem,
)
from ledgerlens.core.ratelimit import RateLimiter
from ledgerlens.core.web import check_if_match, decode_cursor, encode_cursor, make_etag


def test_problem_details_shape() -> None:
    body = NotFound("contract not found", code="contract.not_found").to_problem(
        instance="/api/v1/contracts/1", request_id="req-1"
    )
    assert body == {
        "type": "https://ledgerlens.example/problems/contract/not_found",
        "title": "Not found",
        "status": 404,
        "code": "contract.not_found",
        "detail": "contract not found",
        "instance": "/api/v1/contracts/1",
        "requestId": "req-1",
    }
    assert problem(status=500, code="internal_error", title="x")["type"].endswith("internal_error")


def test_rate_limited_and_unauthorized_headers() -> None:
    err = RateLimited(12)
    assert err.status == 429
    assert err.headers == {"Retry-After": "12"}
    assert err.to_problem()["retryAfter"] == 12
    assert "WWW-Authenticate" in Unauthorized().headers


def test_if_match() -> None:
    etag = make_etag("abc", 3)
    check_if_match(etag, etag)
    check_if_match(f"W/{etag}", etag)
    check_if_match("*", etag)
    with pytest.raises(PreconditionRequired):
        check_if_match(None, etag)
    with pytest.raises(PreconditionFailed):
        check_if_match(make_etag("abc", 2), etag)


def test_cursor_round_trip_and_rejects_garbage() -> None:
    cursor = encode_cursor({"id": "x", "createdAt": "2026-01-01"})
    assert decode_cursor(cursor) == {"id": "x", "createdAt": "2026-01-01"}
    assert decode_cursor(None) is None
    with pytest.raises(Exception, match="invalid cursor"):
        decode_cursor("%%%")


def test_rate_limiter_window_and_retry_after() -> None:
    now = [1000.0]
    limiter = RateLimiter(now=lambda: now[0])
    for _ in range(3):
        limiter.hit("k", 3, 60)
    with pytest.raises(RateLimited) as info:
        limiter.hit("k", 3, 60)
    assert info.value.headers["Retry-After"] == "60"
    now[0] += 61
    limiter.hit("k", 3, 60)
    limiter.hit("other", 3, 60)
