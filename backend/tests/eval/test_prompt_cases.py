"""Prompt eval cases (`make eval`, recorded mode; `make record` refreshes with a live key).

Every versioned prompt runs its `cases.json` through ModelClient and must match each case's
expected output keys (`expect`) and, for extraction prompts, expected field values
(`expectFields`). Cases may point at a sample document; its prompt input is then built exactly
as the pipeline builds it. Scored extraction quality lives in test_extraction_eval.py.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

from ledgerlens.ai.model_client import build_model_client
from ledgerlens.ai.prompts import list_prompts, load_prompt
from tests.conftest import make_settings
from tests.eval.inputs import case_inputs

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
    variables, documents = case_inputs(case, settings, client)
    result = client.complete(load_prompt(name, version), variables, documents)
    for key, expected in case["expect"].items():
        assert result.data[key] == expected, f"{name}.{version} {case['name']}: {key}"
    fields = {f["name"]: f["value"] for f in result.data.get("fields", [])}
    for key, expected in case.get("expectFields", {}).items():
        assert fields.get(key) == expected, f"{name}.{version} {case['name']}: field {key}"
    sections = [s["key"] for s in result.data.get("sections", [])]
    if "expectSections" in case:
        assert sections == case["expectSections"], f"{name}.{version} {case['name']}: sections"
