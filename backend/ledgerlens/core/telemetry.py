"""OpenTelemetry tracing. Enabled only when OTEL_EXPORTER_OTLP_ENDPOINT is set."""

from __future__ import annotations

from typing import Any

from ledgerlens.core.config import Settings

_provider_installed = False


def configure_tracing(app: Any, settings: Settings) -> bool:
    """Instrument a FastAPI app. Returns True when an exporter is configured."""
    global _provider_installed
    if not settings.otel_exporter_otlp_endpoint:
        return False
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    if not _provider_installed:
        provider = TracerProvider(
            resource=Resource.create({"service.name": settings.otel_service_name})
        )
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint + "/v1/traces")
            )
        )
        trace.set_tracer_provider(provider)
        _provider_installed = True
    FastAPIInstrumentor.instrument_app(app)
    return True
