"""REST entry point.

We don't hand-roll routes: ADK's own FastAPI app already exposes the session
and run endpoints (POST /apps/{app}/users/{user}/sessions, POST /run,
POST /run_sse, GET /apps/{app}/users/{user}/sessions/{id}, GET /health), and
it drives the agent through ADK's Runner, so the HTTP layer adds no routing
logic of its own.
"""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn
from google.adk.cli.fast_api import get_fast_api_app

AGENTS_DIR = str(Path(__file__).parent / "agents")

fastapi_app = get_fast_api_app(
    agents_dir=AGENTS_DIR,
    # memory:// for local/demo. Swap for sqlite://, postgresql:// or
    # agentengine:// to persist sessions across restarts and instances.
    session_service_uri=os.getenv("SESSION_SERVICE_URI", "memory://"),
    artifact_service_uri=os.getenv("ARTIFACT_SERVICE_URI", "memory://"),
    memory_service_uri=os.getenv("MEMORY_SERVICE_URI", "memory://"),
    use_local_storage=False,
    allow_origins=[o for o in os.getenv("ALLOW_ORIGINS", "").split(",") if o],
    web=os.getenv("ADK_WEB_UI", "false").lower() == "true",
    host="0.0.0.0",
    port=int(os.getenv("PORT", "8080")),
)

# --- Tracing -------------------------------------------------------------
# ADK configures an OTLP exporter when OTEL_EXPORTER_OTLP_* is set (Langfuse
# locally). FastAPI 0.16x also emits its own HTTP/operation spans; turn those
# off so each trace's root is ADK's per-turn span, which the plugin enriches.
if hasattr(fastapi_app, "_telemetry"):
    fastapi_app._telemetry.update(tracing=False, operation_spans=False)


class DropUpstreamTraceContext:
    """Start every agent turn as its own trace.

    Cloud Run's front end adds a `traceparent` header that is usually marked
    *unsampled*. OpenTelemetry's default (parent-based) sampler honours it, so
    every ADK span of the request was silently dropped in production while
    local runs (no such header) traced fine. This app's traces belong in
    Langfuse, not in the platform's request trace, so upstream trace context is
    ignored. (ADK applies the same idea on Agent Engine.)
    """

    HEADERS = {b"traceparent", b"tracestate", b"x-cloud-trace-context", b"grpc-trace-bin"}

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "headers": [(k, v) for k, v in scope["headers"] if k.lower() not in self.HEADERS]}
        await self.inner(scope, receive, send)


app = DropUpstreamTraceContext(fastapi_app)

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
