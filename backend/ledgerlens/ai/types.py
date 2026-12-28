"""Types shared by ModelClient and providers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from ledgerlens.core.errors import AppError


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def to_json(self) -> dict[str, int]:
        return {
            "inputTokens": self.input_tokens,
            "outputTokens": self.output_tokens,
            "cacheReadTokens": self.cache_read_tokens,
            "cacheWriteTokens": self.cache_write_tokens,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Usage:
        return cls(
            input_tokens=int(data.get("inputTokens", 0)),
            output_tokens=int(data.get("outputTokens", 0)),
            cache_read_tokens=int(data.get("cacheReadTokens", 0)),
            cache_write_tokens=int(data.get("cacheWriteTokens", 0)),
        )


@dataclass(frozen=True)
class ProviderRequest:
    model_id: str
    prompt_name: str
    prompt_version: str
    input_hash: str
    system: str
    user: str
    tool_name: str
    tool_description: str
    schema: dict[str, Any]
    max_tokens: int


@dataclass(frozen=True)
class ProviderResponse:
    data: dict[str, Any]
    usage: Usage
    model_id: str
    stop_reason: str | None = None
    attempts: int = 1
    extra: dict[str, Any] = field(default_factory=dict)


class Provider(Protocol):
    name: str
    #: Whether calls cost money and count towards the daily spend cap.
    billable: bool

    def complete(self, request: ProviderRequest) -> ProviderResponse: ...


#: Receives the tool input JSON text produced so far (partial, not yet valid JSON).
PartialCallback = Callable[[str], None]


@runtime_checkable
class StreamingProvider(Protocol):
    """A provider that can report the tool input while the model is still writing it."""

    def complete_streaming(
        self, request: ProviderRequest, on_partial: PartialCallback
    ) -> ProviderResponse: ...


class ModelError(AppError):
    status = 502
    code = "ai.provider_error"
    title = "The AI model call failed"


class ModelOutputInvalid(ModelError):
    code = "ai.invalid_output"
    title = "The AI model returned output that does not match the schema"


class RecordingNotFound(ModelError):
    status = 503
    code = "ai.recording_missing"
    title = "No recorded model response for this input"


class SpendCapReached(AppError):
    status = 429
    code = "ai.daily_spend_cap_reached"
    title = "The daily AI spend cap has been reached"


class ProviderNotConfigured(AppError):
    status = 503
    code = "ai.provider_not_configured"
    title = "The AI provider is not configured"
