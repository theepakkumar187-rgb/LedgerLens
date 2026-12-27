"""Versioned prompts.

Layout: `ai/prompts/<name>/v<N>/` with
  meta.json    {"description", "tier": "fast"|"strong", "maxTokens", "toolName", "toolDescription"}
  system.md    system prompt (instructions only, never document text)
  user.md      user message template with {{variable}} placeholders; {{documents}} receives the
               untrusted document blocks
  schema.json  strict JSON schema of the tool input (additionalProperties false, all required)
  cases.json   eval cases: [{"name", "variables", "documents"?, "expect"}]

The version string stored on AI outputs is `v<N>`; the prompt id is `<name>.v<N>`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

PROMPTS_DIR = Path(__file__).resolve().parent
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
_VERSION = re.compile(r"^v[1-9][0-9]*$")


class PromptError(ValueError):
    pass


@dataclass(frozen=True)
class DocumentBlock:
    """Untrusted document text passed to the model as data."""

    doc_id: str
    text: str
    page: int | None = None
    label: str | None = None


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    description: str
    tier: Literal["fast", "strong"]
    max_tokens: int
    tool_name: str
    tool_description: str
    system: str
    user_template: str
    schema: dict[str, Any]
    cases: list[dict[str, Any]] = field(default_factory=list)

    @property
    def id(self) -> str:
        return f"{self.name}.{self.version}"

    @property
    def variables(self) -> set[str]:
        return set(_PLACEHOLDER.findall(self.user_template)) - {"documents"}

    def render(
        self, variables: dict[str, str], documents: list[DocumentBlock] | None = None
    ) -> str:
        missing = self.variables - set(variables)
        extra = set(variables) - self.variables
        if missing or extra:
            raise PromptError(
                f"{self.id}: missing variables {sorted(missing)}, unexpected {sorted(extra)}"
            )
        docs = render_documents(documents or [])

        def sub(match: re.Match[str]) -> str:
            key = match.group(1)
            return docs if key == "documents" else str(variables[key])

        return _PLACEHOLDER.sub(sub, self.user_template)


def _escape_block(text: str) -> str:
    # A document must not be able to close its own block and speak as the user.
    return re.sub(r"</\s*document", "<\\/document", text, flags=re.IGNORECASE)


def render_documents(documents: list[DocumentBlock]) -> str:
    parts = []
    for doc in documents:
        attrs = f'id="{_escape_attr(doc.doc_id)}"'
        if doc.page is not None:
            attrs += f' page="{doc.page}"'
        if doc.label:
            attrs += f' label="{_escape_attr(doc.label)}"'
        parts.append(f"<document {attrs}>\n{_escape_block(doc.text)}\n</document>")
    return "\n".join(parts)


def _escape_attr(value: str) -> str:
    return value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def assert_strict_schema(schema: dict[str, Any], path: str = "$") -> None:
    """Every object must set additionalProperties false and require all its properties."""
    if schema.get("type") == "object" or "properties" in schema:
        if schema.get("additionalProperties") is not False:
            raise PromptError(f"{path}: objects need additionalProperties: false")
        props = schema.get("properties", {})
        if set(schema.get("required", [])) != set(props):
            raise PromptError(f"{path}: every property must be required (use null unions)")
        for key, sub in props.items():
            assert_strict_schema(sub, f"{path}.{key}")
    for key in ("items",):
        if isinstance(schema.get(key), dict):
            assert_strict_schema(schema[key], f"{path}[]")
    for key in ("anyOf", "oneOf", "allOf"):
        for i, sub in enumerate(schema.get(key, []) or []):
            assert_strict_schema(sub, f"{path}.{key}[{i}]")
    for name, sub in (schema.get("$defs") or {}).items():
        assert_strict_schema(sub, f"{path}.$defs.{name}")


def load_prompt_from_dir(directory: Path, name: str, version: str) -> Prompt:
    if not _VERSION.match(version):
        raise PromptError(f"invalid prompt version {version!r}")
    base = directory / name / version
    if not base.is_dir():
        raise PromptError(f"prompt {name}.{version} not found")
    meta = json.loads((base / "meta.json").read_text(encoding="utf-8"))
    schema = json.loads((base / "schema.json").read_text(encoding="utf-8"))
    assert_strict_schema(schema)
    cases_path = base / "cases.json"
    cases = json.loads(cases_path.read_text(encoding="utf-8")) if cases_path.is_file() else []
    if not cases:
        raise PromptError(f"prompt {name}.{version} needs at least one eval case")
    tier = meta.get("tier", "fast")
    if tier not in ("fast", "strong"):
        raise PromptError(f"{name}.{version}: tier must be fast or strong")
    return Prompt(
        name=name,
        version=version,
        description=str(meta.get("description", "")),
        tier=tier,
        max_tokens=int(meta.get("maxTokens", 1024)),
        tool_name=str(meta.get("toolName", f"submit_{name}")),
        tool_description=str(meta.get("toolDescription", meta.get("description", name))),
        system=(base / "system.md").read_text(encoding="utf-8").strip(),
        user_template=(base / "user.md").read_text(encoding="utf-8").strip(),
        schema=schema,
        cases=cases,
    )


@lru_cache
def load_prompt(name: str, version: str) -> Prompt:
    return load_prompt_from_dir(PROMPTS_DIR, name, version)


def list_prompts(directory: Path = PROMPTS_DIR) -> list[tuple[str, str]]:
    found = []
    for prompt_dir in sorted(
        p for p in directory.iterdir() if p.is_dir() and p.name != "__pycache__"
    ):
        for version_dir in sorted(prompt_dir.iterdir()):
            if version_dir.is_dir() and _VERSION.match(version_dir.name):
                found.append((prompt_dir.name, version_dir.name))
    return found
