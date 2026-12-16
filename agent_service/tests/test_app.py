import asyncio

from fastapi.testclient import TestClient

from core.telemetry import DropUpstreamTraceContext
from main import app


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


def test_health_and_mounted_adk_routes():
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/list-apps").json() == ["send_money"]

        session = client.post("/apps/send_money/users/u1/sessions", json={}).json()
        state = client.get(f"/apps/send_money/users/u1/sessions/{session['id']}").json()["state"]
        assert state == {} or "transfer" in state
