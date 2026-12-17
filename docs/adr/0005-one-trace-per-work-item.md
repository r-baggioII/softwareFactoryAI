# 5. One trace per Work Item

Date: 2026-12-16 · Status: accepted

## Context

The spec (§7.10) makes the Work Item the root span. FastAPI now creates its own span for
every request, which would fill Langfuse with a trace per GET and health check.

## Decision

- Creating a Work Item starts a new root span, `work_item`, and stores its `trace_id`. An
  incoming `traceparent` header is ignored, so a caller cannot choose the trace.
- FastAPI's built-in telemetry is off. Request metrics arrive with Prometheus in M5.
- Every span carries `workitem_id` and `tenant_id`.
- Spans go straight from the service to Langfuse. An OpenTelemetry Collector arrives in M5.

## Consequences

- Later services continue the trace from the stored `trace_id`.
- Model calls made outside a Work Item, such as manual tests, appear as separate traces.
- The Spec's text is stored in Langfuse, so Langfuse needs the same access control as the
  database.
