"""Model usage records (`llm_calls`), pricing and the daily spend cap."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from typing import Protocol

from sqlalchemy import text

from ledgerlens.ai.types import Usage
from ledgerlens.core.db import Database
from ledgerlens.core.ids import new_id
from ledgerlens.core.time import Clock, system_clock

MTOK = Decimal(1_000_000)


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: Decimal
    output: Decimal
    cache_write: Decimal
    cache_read: Decimal


# Prefix match on the model id; keep in sync with Anthropic's price list.
PRICES: dict[str, Price] = {
    "claude-haiku-4-5": Price(Decimal("1"), Decimal("5"), Decimal("1.25"), Decimal("0.10")),
    "claude-sonnet-4-5": Price(Decimal("3"), Decimal("15"), Decimal("3.75"), Decimal("0.30")),
    "claude-sonnet-4": Price(Decimal("3"), Decimal("15"), Decimal("3.75"), Decimal("0.30")),
    "claude-opus-4-5": Price(Decimal("5"), Decimal("25"), Decimal("6.25"), Decimal("0.50")),
}
# Unknown models are priced like the most expensive known tier, so the cap stays conservative.
FALLBACK_PRICE = Price(Decimal("15"), Decimal("75"), Decimal("18.75"), Decimal("1.50"))


def price_for(model_id: str) -> Price:
    for prefix in sorted(PRICES, key=len, reverse=True):
        if model_id.startswith(prefix):
            return PRICES[prefix]
    return FALLBACK_PRICE


def cost_usd(model_id: str, usage: Usage) -> Decimal:
    p = price_for(model_id)
    total = (
        p.input * usage.input_tokens
        + p.output * usage.output_tokens
        + p.cache_write * usage.cache_write_tokens
        + p.cache_read * usage.cache_read_tokens
    ) / MTOK
    return total.quantize(Decimal("0.000001"))


@dataclass(frozen=True)
class CallRecord:
    occurred_at: datetime
    provider: str
    billable: bool
    model_id: str
    prompt_name: str
    prompt_version: str
    input_hash: str
    status: str
    error_code: str | None
    usage: Usage
    cost: Decimal
    latency_ms: int
    attempts: int
    user_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None
    request_id: str | None = None


class UsageSink(Protocol):
    def record(self, call: CallRecord) -> None: ...

    def spent_since(self, since: datetime) -> Decimal: ...


class MemoryUsageSink:
    def __init__(self) -> None:
        self.calls: list[CallRecord] = []
        self._lock = threading.Lock()

    def record(self, call: CallRecord) -> None:
        with self._lock:
            self.calls.append(call)

    def spent_since(self, since: datetime) -> Decimal:
        with self._lock:
            return sum(
                (c.cost for c in self.calls if c.billable and c.occurred_at >= since), Decimal(0)
            )


class DbUsageSink:
    """Writes one `llm_calls` row per call in its own short transaction."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def record(self, call: CallRecord) -> None:
        with self.db.system_transaction() as conn:
            conn.execute(
                text(
                    "INSERT INTO llm_calls (id, occurred_at, provider, model_id, prompt_name,"
                    " prompt_version, input_hash, status, error_code, input_tokens, output_tokens,"
                    " cache_read_tokens, cache_write_tokens, cost_amount, cost_currency,"
                    " latency_ms, attempts, user_id, job_id, request_id, created_by, updated_by)"
                    " VALUES (:id, :at, :provider, :model, :pname, :pver, :hash, :status, :err,"
                    " :inp, :out, :cr, :cw, :cost, 'USD', :lat, :attempts, :uid, :job, :rid,"
                    " :uid, :uid)"
                ),
                {
                    "id": new_id(),
                    "at": call.occurred_at,
                    "provider": call.provider,
                    "model": call.model_id,
                    "pname": call.prompt_name,
                    "pver": call.prompt_version,
                    "hash": call.input_hash,
                    "status": call.status,
                    "err": call.error_code,
                    "inp": call.usage.input_tokens,
                    "out": call.usage.output_tokens,
                    "cr": call.usage.cache_read_tokens,
                    "cw": call.usage.cache_write_tokens,
                    "cost": call.cost if call.billable else Decimal(0),
                    "lat": call.latency_ms,
                    "attempts": call.attempts,
                    "uid": call.user_id,
                    "job": call.job_id,
                    "rid": call.request_id,
                },
            )

    def spent_since(self, since: datetime) -> Decimal:
        with self.db.system_transaction() as conn:
            value = conn.execute(
                text(
                    "SELECT coalesce(sum(cost_amount), 0) FROM llm_calls"
                    " WHERE occurred_at >= :since AND cost_amount > 0"
                ),
                {"since": since},
            ).scalar_one()
        return Decimal(value)


def start_of_day(clock: Clock = system_clock) -> datetime:
    now = clock.now()
    return datetime.combine(now.date(), time.min, tzinfo=now.tzinfo)
