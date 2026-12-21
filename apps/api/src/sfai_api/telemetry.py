"""OpenTelemetry to Langfuse, with one trace per Work Item (spec section 7.10)."""

import base64
import logging
import secrets
from typing import Any

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

from sfai_api.settings import Settings

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("sfai.api")


def configure_telemetry(settings: Settings, service_name: str = "sfai-api") -> TracerProvider:
    """Without Langfuse settings spans are still created, so trace ids stay valid."""
    provider = TracerProvider(
        resource=Resource.create(
            {"service.name": service_name, "deployment.environment.name": settings.environment}
        )
    )
    if settings.langfuse_host and settings.langfuse_public_key and settings.langfuse_secret_key:
        pair = f"{settings.langfuse_public_key}:{settings.langfuse_secret_key.get_secret_value()}"
        exporter = OTLPSpanExporter(
            endpoint=f"{settings.langfuse_host.rstrip('/')}/api/public/otel/v1/traces",
            headers={
                "Authorization": f"Basic {base64.b64encode(pair.encode()).decode()}",
                "x-langfuse-ingestion-version": "4",
            },
        )
        provider.add_span_processor(BatchSpanProcessor(exporter))
    else:
        logger.warning("Langfuse is not configured: traces will not be exported")
    trace.set_tracer_provider(provider)
    return provider


def trace_context(trace_id: str) -> Any:
    """A parent in an existing trace (a Work Item's or an intake session's), for new spans."""
    parent = SpanContext(
        trace_id=int(trace_id, 16),
        span_id=secrets.randbits(64) or 1,
        is_remote=True,
        trace_flags=TraceFlags(TraceFlags.SAMPLED),
    )
    return trace.set_span_in_context(NonRecordingSpan(parent))
