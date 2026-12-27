"""Export the OpenAPI spec: `python -m ledgerlens.api.openapi [path]` (used by `make openapi`)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from ledgerlens.api.app import create_app
from ledgerlens.core.config import BACKEND_ROOT, Settings


def render() -> str:
    # Fixed settings so the spec does not depend on a developer's .env.
    settings = Settings(
        _env_file=None,
        app_env="local",
        oidc_provider="mock",
        oidc_mock_key_file=None,
        oidc_group_mapping_file=None,
        log_level="ERROR",
    )
    spec = create_app(settings).openapi()
    return json.dumps(spec, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else BACKEND_ROOT / "openapi.json"
    target.write_text(render(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
