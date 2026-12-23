"""OpenTelemetry setup shared by agent-api and mcp-server.

An SDK TracerProvider is always installed (so every request has a trace id that is written to the audit log
and propagated agent-api -> mcp-server via W3C traceparent). Exporters are opt-in:
OTEL_CONSOLE=true, OTEL_EXPORTER_OTLP_ENDPOINT=<http://collector:4318>, or Langfuse via LANGFUSE_* settings.
"""

from __future__ import annotations

import base64

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

from mandate_common.settings import Settings, get_settings

_configured = False


def setup_telemetry(service_name: str, settings: Settings | None = None) -> None:
    global _configured
    if _configured:
        return
    s = settings or get_settings()
    provider = TracerProvider(resource=Resource.create({"service.name": service_name, "service.namespace": "mandate"}))
    if s.otel_console:
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    if s.otel_exporter_otlp_endpoint or s.langfuse_otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        if s.otel_exporter_otlp_endpoint:
            endpoint = s.otel_exporter_otlp_endpoint.rstrip("/") + "/v1/traces"
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        if s.langfuse_otlp_endpoint and s.langfuse_public_key:
            auth = base64.b64encode(
                f"{s.langfuse_public_key}:{s.langfuse_secret_key.get_secret_value()}".encode()
            ).decode()
            provider.add_span_processor(
                BatchSpanProcessor(
                    OTLPSpanExporter(endpoint=s.langfuse_otlp_endpoint, headers={"Authorization": f"Basic {auth}"})
                )
            )
    trace.set_tracer_provider(provider)
    _configured = True


def tracer(name: str) -> trace.Tracer:
    return trace.get_tracer(name)
