import random
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerlens.core.jobs import BACKOFF_CAP_SECONDS, backoff_seconds
from ledgerlens.worker.scheduler import align_down, due_windows


@given(st.integers(min_value=1, max_value=40), st.integers(min_value=0, max_value=2**32))
def test_backoff_is_full_jitter_within_exponential_ceiling(attempt: int, seed: int) -> None:
    delay = backoff_seconds(attempt, rng=random.Random(seed))
    ceiling = min(BACKOFF_CAP_SECONDS, 2.0 * 2 ** (attempt - 1))
    assert 0 <= delay <= ceiling


def test_backoff_grows_and_is_deterministic_with_seed() -> None:
    first = [backoff_seconds(a, rng=random.Random(7)) for a in range(1, 6)]
    again = [backoff_seconds(a, rng=random.Random(7)) for a in range(1, 6)]
    assert first == again
    maxima = [max(backoff_seconds(a, rng=random.Random(s)) for s in range(200)) for a in (1, 5)]
    assert maxima[1] > maxima[0]
    with pytest.raises(ValueError, match="attempt"):
        backoff_seconds(0)


def test_due_windows_catch_up_and_limits() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    hour = timedelta(hours=1)
    now = start + timedelta(hours=3, minutes=30)
    windows = due_windows(start, hour, now)
    assert windows == [
        (start, start + hour),
        (start + hour, start + 2 * hour),
        (start + 2 * hour, start + 3 * hour),
    ]
    assert due_windows(start, hour, now, catch_up=False) == [windows[-1]]
    assert due_windows(start, hour, now, max_catch_up=2) == windows[-2:]
    assert due_windows(start, hour, start + timedelta(minutes=59)) == []


def test_align_down() -> None:
    moment = datetime(2026, 3, 4, 10, 17, tzinfo=UTC)
    assert align_down(moment, timedelta(hours=1)) == datetime(2026, 3, 4, 10, tzinfo=UTC)
    assert align_down(moment, timedelta(days=1)) == datetime(2026, 3, 4, tzinfo=UTC)
