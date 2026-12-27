"""Prompt eval cases (`make eval`, recorded mode; `make record` refreshes with a live key).

Every versioned prompt runs its `cases.json` through ModelClient and must match each case's
expected fields. Feature prompts add richer scoring (field accuracy, citation checks) later.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

from ledgerlens.ai.model_client import build_model_client
from ledgerlens.ai.prompts import DocumentBlock, list_prompts, load_prompt
from tests.conftest import make_settings

pytestmark = pytest.mark.eval

CASES = [
    (name, version, case)
    for name, version in list_prompts()
    for case in load_prompt(name, version).cases
]


@pytest.mark.parametrize(
    ("name", "version", "case"), CASES, ids=[f"{n}.{v}:{c['name']}" for n, v, c in CASES]
)
def test_prompt_case(name: str, version: str, case: dict[str, Any]) -> None:
    settings = make_settings(
        model_provider=os.environ.get("MODEL_PROVIDER", "recorded"),
        record_mode=os.environ.get("RECORD_MODE", "0") == "1",
    )
    client = build_model_client(settings)
    documents = [DocumentBlock(**d) for d in case.get("documents", [])]
    result = client.complete(load_prompt(name, version), case["variables"], documents)
    for key, expected in case["expect"].items():
        assert result.data[key] == expected, f"{name}.{version} {case['name']}: {key}"
