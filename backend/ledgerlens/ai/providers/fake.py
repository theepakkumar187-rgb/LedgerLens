"""In-memory provider for unit tests. Responses come from a responder function, a fixed mapping
by prompt name, or an example generated from the schema."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ledgerlens.ai.types import ProviderRequest, ProviderResponse, Usage

Responder = Callable[[ProviderRequest], dict[str, Any]]


def example_from_schema(schema: dict[str, Any]) -> Any:
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            return example_from_schema(schema[key][0])
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "null")
    if kind == "object":
        return {k: example_from_schema(v) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        return []
    if kind == "string":
        return ""
    if kind == "integer":
        return 0
    if kind == "number":
        return 0
    if kind == "boolean":
        return False
    return None


class FakeProvider:
    name = "fake"
    billable = False

    def __init__(
        self,
        responses: dict[str, dict[str, Any]] | None = None,
        *,
        responder: Responder | None = None,
        usage: Usage | None = None,
        model_id: str | None = None,
    ) -> None:
        self.responses = responses or {}
        self.responder = responder
        self.usage = usage or Usage(input_tokens=100, output_tokens=20)
        self.model_id = model_id
        self.calls: list[ProviderRequest] = []

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        self.calls.append(request)
        if self.responder is not None:
            data = self.responder(request)
        elif request.prompt_name in self.responses:
            data = self.responses[request.prompt_name]
        else:
            data = example_from_schema(request.schema)
        return ProviderResponse(
            data=data, usage=self.usage, model_id=self.model_id or request.model_id
        )
