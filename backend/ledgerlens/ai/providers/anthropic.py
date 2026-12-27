"""Anthropic Claude provider: forced tool use with a strict JSON schema, prompt caching on the
system prompt, retries with exponential backoff and jitter (tenacity)."""

from __future__ import annotations

from typing import Any

import anthropic
from tenacity import (
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    wait_random_exponential,
)

from ledgerlens.ai.types import ModelError, ProviderRequest, ProviderResponse, Usage

RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, anthropic.APIConnectionError):
        return True
    if isinstance(exc, anthropic.APIStatusError):
        return exc.status_code in RETRYABLE_STATUS
    return False


class AnthropicProvider:
    name = "anthropic"
    billable = True

    def __init__(
        self,
        api_key: str,
        *,
        timeout_seconds: float = 120.0,
        max_attempts: int = 4,
        client: Any = None,
        wait_max_seconds: float = 30.0,
    ) -> None:
        self.client = client or anthropic.Anthropic(
            api_key=api_key, timeout=timeout_seconds, max_retries=0
        )
        self.max_attempts = max_attempts
        self.wait_max_seconds = wait_max_seconds

    def _params(self, request: ProviderRequest) -> dict[str, Any]:
        return {
            "model": request.model_id,
            "max_tokens": request.max_tokens,
            "system": [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ],
            "tools": [
                {
                    "name": request.tool_name,
                    "description": request.tool_description,
                    "input_schema": request.schema,
                    "strict": True,
                }
            ],
            "tool_choice": {"type": "tool", "name": request.tool_name},
            "messages": [{"role": "user", "content": [{"type": "text", "text": request.user}]}],
            "metadata": {"user_id": "ledgerlens"},
        }

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        params = self._params(request)
        retrying = Retrying(
            stop=stop_after_attempt(self.max_attempts),
            wait=wait_random_exponential(multiplier=1, max=self.wait_max_seconds),
            retry=retry_if_exception(is_retryable),
            reraise=True,
        )
        attempts = 0
        try:
            for attempt in retrying:
                with attempt:
                    attempts = attempt.retry_state.attempt_number
                    message = self.client.messages.create(**params)
        except anthropic.APIError as exc:
            raise ModelError(
                f"Anthropic call failed: {type(exc).__name__}",
                extra={"providerError": type(exc).__name__},
            ) from exc
        tool_input: dict[str, Any] | None = None
        for block in message.content:
            if getattr(block, "type", None) == "tool_use" and block.name == request.tool_name:
                tool_input = dict(block.input)
                break
        if tool_input is None:
            raise ModelError("the model did not call the required tool")
        usage = message.usage
        return ProviderResponse(
            data=tool_input,
            usage=Usage(
                input_tokens=int(usage.input_tokens or 0),
                output_tokens=int(usage.output_tokens or 0),
                cache_read_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
                cache_write_tokens=int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
            ),
            model_id=str(message.model or request.model_id),
            stop_reason=message.stop_reason,
            attempts=attempts,
        )
