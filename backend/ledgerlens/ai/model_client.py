"""ModelClient: the only way LedgerLens calls a language model (standards section 8).

A call takes a versioned prompt, variables and untrusted document blocks, and returns data that
matches the prompt's strict JSON schema, together with model id, prompt version, input hash,
usage, cost and latency. Each call is recorded in `llm_calls` (via a UsageSink), and billable calls
are refused once the daily spend cap is reached.

Provider selection (`build_model_client`):
  MODEL_PROVIDER=auto      Anthropic when ANTHROPIC_API_KEY is set, otherwise recorded responses
  MODEL_PROVIDER=anthropic live Claude API (key required)
  MODEL_PROVIDER=recorded  replay recordings (tests, CI, `make eval`)
  MODEL_PROVIDER=fake      schema-shaped dummy output (unit tests only)
RECORD_MODE=1 wraps the live provider and writes recordings (`make record`).
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

from jsonschema import Draft202012Validator

from ledgerlens.ai.prompts import DocumentBlock, Prompt
from ledgerlens.ai.providers import AnthropicProvider, FakeProvider, RecordedProvider
from ledgerlens.ai.types import (
    ModelError,
    ModelOutputInvalid,
    PartialCallback,
    Provider,
    ProviderNotConfigured,
    ProviderRequest,
    SpendCapReached,
    StreamingProvider,
    Usage,
)
from ledgerlens.ai.usage import (
    CallRecord,
    DbUsageSink,
    MemoryUsageSink,
    UsageSink,
    cost_usd,
    start_of_day,
)
from ledgerlens.core.config import Settings, resolve_path
from ledgerlens.core.db import Database
from ledgerlens.core.logging import get_logger
from ledgerlens.core.time import Clock, system_clock

log = get_logger("ai.model_client")


@dataclass(frozen=True)
class ModelResult:
    data: dict[str, Any]
    model_id: str
    prompt_name: str
    prompt_version: str
    input_hash: str
    provider: str
    usage: Usage
    cost_usd: Decimal
    latency_ms: int


def input_hash(model_id: str, prompt: Prompt, user_message: str) -> str:
    canonical = json.dumps(
        {
            "model": model_id,
            "prompt": prompt.id,
            "system": prompt.system,
            "user": user_message,
            "tool": prompt.tool_name,
            "schema": prompt.schema,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ModelClient:
    def __init__(
        self,
        provider: Provider,
        *,
        models: dict[str, str],
        usage_sink: UsageSink | None = None,
        daily_spend_cap: Decimal = Decimal("20"),
        clock: Clock = system_clock,
    ) -> None:
        self.provider = provider
        self.models = models
        self.usage_sink: UsageSink = usage_sink or MemoryUsageSink()
        self.daily_spend_cap = daily_spend_cap
        self.clock = clock

    def model_for(self, prompt: Prompt, tier: str | None = None) -> str:
        return self.models[tier or prompt.tier]

    def complete(
        self,
        prompt: Prompt,
        variables: dict[str, str],
        documents: list[DocumentBlock] | None = None,
        *,
        tier: str | None = None,
        user_id: uuid.UUID | None = None,
        job_id: uuid.UUID | None = None,
        request_id: str | None = None,
        on_partial: PartialCallback | None = None,
    ) -> ModelResult:
        """Run one prompt. With `on_partial`, a streaming provider reports the tool input JSON
        as it is written (chat answers); other providers return the whole response at once."""
        model_id = self.model_for(prompt, tier)
        user_message = prompt.render(variables, documents)
        digest = input_hash(model_id, prompt, user_message)
        request = ProviderRequest(
            model_id=model_id,
            prompt_name=prompt.name,
            prompt_version=prompt.version,
            input_hash=digest,
            system=prompt.system,
            user=user_message,
            tool_name=prompt.tool_name,
            tool_description=prompt.tool_description,
            schema=prompt.schema,
            max_tokens=prompt.max_tokens,
        )
        if self.provider.billable:
            self._check_spend_cap()

        started = time.perf_counter()
        status, error_code = "ok", None
        usage, actual_model, attempts = Usage(), model_id, 1
        try:
            if on_partial is not None and isinstance(self.provider, StreamingProvider):
                response = self.provider.complete_streaming(request, on_partial)
            else:
                response = self.provider.complete(request)
            usage, actual_model, attempts = response.usage, response.model_id, response.attempts
            errors = sorted(
                Draft202012Validator(prompt.schema).iter_errors(response.data),
                key=lambda e: list(e.absolute_path),
            )
            if errors:
                status, error_code = "invalid_output", ModelOutputInvalid.code
                raise ModelOutputInvalid(
                    f"{prompt.id}: output failed schema validation",
                    extra={
                        "violations": [
                            {
                                "path": "/" + "/".join(str(p) for p in e.absolute_path),
                                "detail": e.message,
                            }
                            for e in errors[:10]
                        ]
                    },
                )
        except ModelOutputInvalid:
            raise
        except ModelError as exc:
            status, error_code = "error", exc.code
            raise
        except Exception as exc:
            status, error_code = "error", ModelError.code
            raise ModelError(f"{prompt.id}: provider failed ({type(exc).__name__})") from exc
        finally:
            latency_ms = int((time.perf_counter() - started) * 1000)
            cost = cost_usd(actual_model, usage) if self.provider.billable else Decimal(0)
            self.usage_sink.record(
                CallRecord(
                    occurred_at=self.clock.now(),
                    provider=self.provider.name,
                    billable=self.provider.billable,
                    model_id=actual_model,
                    prompt_name=prompt.name,
                    prompt_version=prompt.version,
                    input_hash=digest,
                    status=status,
                    error_code=error_code,
                    usage=usage,
                    cost=cost,
                    latency_ms=latency_ms,
                    attempts=attempts,
                    user_id=user_id,
                    job_id=job_id,
                    request_id=request_id,
                )
            )
            log.info(
                "llm_call",
                provider=self.provider.name,
                model_id=actual_model,
                prompt=prompt.id,
                input_hash=digest[:16],
                status=status,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_tokens=usage.cache_read_tokens,
                cost_usd=str(cost),
                latency_ms=latency_ms,
            )
        return ModelResult(
            data=response.data,
            model_id=actual_model,
            prompt_name=prompt.name,
            prompt_version=prompt.version,
            input_hash=digest,
            provider=self.provider.name,
            usage=usage,
            cost_usd=cost,
            latency_ms=latency_ms,
        )

    def ensure_within_spend_cap(self) -> None:
        """Raise SpendCapReached (429 with Retry-After) before work that will call the model,
        for example before a chat answer starts streaming."""
        if self.provider.billable:
            self._check_spend_cap()

    @property
    def live(self) -> bool:
        """True when calls reach a real model (not recordings or the fake provider)."""
        return self.provider.billable

    def _check_spend_cap(self) -> None:
        since = start_of_day(self.clock)
        spent = self.usage_sink.spent_since(since)
        if spent >= self.daily_spend_cap:
            retry_after = int((since + timedelta(days=1) - self.clock.now()).total_seconds())
            raise SpendCapReached(
                f"Daily AI spend cap of {self.daily_spend_cap} USD reached.",
                extra={"spentUsd": str(spent), "capUsd": str(self.daily_spend_cap)},
                headers={"Retry-After": str(max(1, retry_after))},
            )


def build_provider(settings: Settings) -> Provider:
    kind = settings.effective_model_provider
    recordings = resolve_path(settings.model_recordings_path)
    if kind == "fake":
        return FakeProvider()
    if kind == "recorded" and not settings.record_mode:
        return RecordedProvider(recordings)
    key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else ""
    if not key.strip():
        raise ProviderNotConfigured("ANTHROPIC_API_KEY is required for MODEL_PROVIDER=anthropic")
    live = AnthropicProvider(
        key.strip(),
        timeout_seconds=settings.anthropic_timeout_seconds,
        max_attempts=settings.anthropic_max_attempts,
    )
    if settings.record_mode:
        return RecordedProvider(recordings, record_with=live)
    return live


def build_model_client(
    settings: Settings, *, db: Database | None = None, clock: Clock = system_clock
) -> ModelClient:
    return ModelClient(
        build_provider(settings),
        models={"fast": settings.anthropic_model_fast, "strong": settings.anthropic_model_strong},
        usage_sink=DbUsageSink(db) if db is not None else MemoryUsageSink(),
        daily_spend_cap=settings.llm_daily_spend_cap,
        clock=clock,
    )
