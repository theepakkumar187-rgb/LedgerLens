"""Recorded-response provider for tests, CI and `make eval` (no API key needed).

Recordings live in `<MODEL_RECORDINGS_PATH>/<prompt>/<version>/<input_hash>.json`. The input hash
covers the model id, prompt id, system prompt, rendered user message and schema, so any change to
a prompt, model or input needs a new recording (`make record` with ANTHROPIC_API_KEY set).
In record mode the wrapped live provider is called and the response is written to disk.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ledgerlens.ai.types import (
    PartialCallback,
    Provider,
    ProviderRequest,
    ProviderResponse,
    RecordingNotFound,
    StreamingProvider,
    Usage,
)


class RecordedProvider:
    name = "recorded"
    billable = False

    def __init__(self, root: Path, *, record_with: Provider | None = None) -> None:
        self.root = root
        self.record_with = record_with
        if record_with is not None:
            self.name = f"recording:{record_with.name}"
            self.billable = record_with.billable

    def path_for(self, request: ProviderRequest) -> Path:
        return (
            self.root / request.prompt_name / request.prompt_version / f"{request.input_hash}.json"
        )

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        path = self.path_for(request)
        if self.record_with is not None:
            response = self.record_with.complete(request)
            self._write(path, request, response)
            return response
        return self._replay(request, path)

    def complete_streaming(
        self, request: ProviderRequest, on_partial: PartialCallback
    ) -> ProviderResponse:
        """Record mode streams from the live provider; replay returns the whole response."""
        if self.record_with is not None and isinstance(self.record_with, StreamingProvider):
            response = self.record_with.complete_streaming(request, on_partial)
            self._write(self.path_for(request), request, response)
            return response
        return self.complete(request)

    def _replay(self, request: ProviderRequest, path: Path) -> ProviderResponse:
        if not path.is_file():
            raise RecordingNotFound(
                f"No recording for {request.prompt_name}.{request.prompt_version} "
                f"({request.input_hash[:12]}). Run `make record` with ANTHROPIC_API_KEY set.",
                extra={"inputHash": request.input_hash},
            )
        stored = json.loads(path.read_text(encoding="utf-8"))
        return ProviderResponse(
            data=stored["response"],
            usage=Usage.from_json(stored.get("usage", {})),
            model_id=stored.get("modelId", request.model_id),
            stop_reason=stored.get("stopReason"),
            attempts=1,
        )

    def _write(self, path: Path, request: ProviderRequest, response: ProviderResponse) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        record: dict[str, Any] = {
            "promptName": request.prompt_name,
            "promptVersion": request.prompt_version,
            "modelId": response.model_id,
            "requestedModelId": request.model_id,
            "inputHash": request.input_hash,
            "recordedWith": self.record_with.name if self.record_with else None,
            "response": response.data,
            "usage": response.usage.to_json(),
            "stopReason": response.stop_reason,
        }
        path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
