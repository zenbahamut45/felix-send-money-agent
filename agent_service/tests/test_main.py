"""The API must not inherit the platform's (often unsampled) trace context."""

import asyncio

from main import DropUpstreamTraceContext


def test_upstream_trace_headers_are_dropped():
    seen = {}

    async def inner(scope, receive, send):
        seen["headers"] = dict(scope["headers"])

    scope = {
        "type": "http",
        "headers": [
            (b"traceparent", b"00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-00"),
            (b"X-Cloud-Trace-Context", b"abc/123;o=0"),
            (b"authorization", b"Bearer x"),
        ],
    }
    asyncio.run(DropUpstreamTraceContext(inner)(scope, None, None))
    assert seen["headers"] == {b"authorization": b"Bearer x"}
