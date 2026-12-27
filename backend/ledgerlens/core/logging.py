"""Structured JSON logging with request context (request_id, trace_id, user_id, module).

Never log document content, extracted values, prompts or model outputs. Ids, counts, timings and
hashes are fine.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog
from structlog.contextvars import bind_contextvars, clear_contextvars, get_contextvars

_configured = False


def _add_module(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    logger_name = event_dict.pop("logger_name", None)
    if "module" not in event_dict and logger_name:
        event_dict["module"] = logger_name
    return event_dict


def configure_logging(level: str = "INFO", fmt: str = "json") -> None:
    global _configured
    if _configured:
        return
    renderer: Any = (
        structlog.processors.JSONRenderer()
        if fmt == "json"
        else structlog.dev.ConsoleRenderer(colors=False)
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _add_module,
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping().get(level.upper(), logging.INFO)
        ),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )
    logging.basicConfig(level=level.upper(), stream=sys.stdout, format="%(message)s")
    _configured = True


def get_logger(module: str) -> Any:
    return structlog.get_logger(logger_name=module)


def bind_request_context(**values: Any) -> None:
    bind_contextvars(**{k: v for k, v in values.items() if v is not None})


def clear_request_context() -> None:
    clear_contextvars()


def current_context() -> dict[str, Any]:
    return dict(get_contextvars())
