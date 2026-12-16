from fastapi import FastAPI


def disable_http_spans(app: FastAPI) -> None:
    """Keep ADK's per-turn span as the trace root instead of FastAPI's request spans."""
    if hasattr(app, "_telemetry"):
        app._telemetry.update(tracing=False, operation_spans=False)


class DropUpstreamTraceContext:
    """Ignore incoming trace headers so every turn starts its own trace.

    Cloud Run sends an unsampled `traceparent`; with the default parent-based
    sampler that silently drops every span.
    """

    HEADERS = {b"traceparent", b"tracestate", b"x-cloud-trace-context", b"grpc-trace-bin"}

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "headers": [(k, v) for k, v in scope["headers"] if k.lower() not in self.HEADERS]}
        await self.app(scope, receive, send)
