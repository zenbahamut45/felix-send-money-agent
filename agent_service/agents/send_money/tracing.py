"""ADK plugin that makes the agent's OpenTelemetry spans useful in Langfuse.

ADK already emits a span per turn (`invoke_workflow`), per agent, per model
call (with token usage) and per tool. On their own those spans lack what an observability tool
needs: the turn's user message and final reply, the session/user ids that
group turns into a conversation, and tool inputs/outputs. This plugin adds
them through ADK's own hook points, so no agent code changes.

Attributes follow Langfuse's OpenTelemetry mapping
(https://langfuse.com/integrations/native/opentelemetry):
  langfuse.observation.input / .output   -> what evaluators read
  langfuse.session.id / langfuse.user.id -> Sessions & Users views
  langfuse.observation.metadata.*        -> transfer state for the judge

It is a no-op when tracing isn't configured (spans aren't recording).
"""

from __future__ import annotations

import json
from contextvars import ContextVar
from typing import Any

from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.sdk.trace import Span, SpanProcessor

from . import state as st

# (session_id, user_id) for the turn being processed; read by the processor.
_turn_ids: ContextVar[tuple[str, str] | None] = ContextVar("send_money_turn_ids", default=None)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _text(content: types.Content | None) -> str:
    if not content or not content.parts:
        return ""
    return "\n".join(p.text for p in content.parts if p.text and not p.thought).strip()


class SessionAttributesProcessor(SpanProcessor):
    """Stamps session/user ids on every span started during a turn, so
    Langfuse can filter and group any observation, not just the root."""

    def on_start(self, span: Span, parent_context: otel_context.Context | None = None) -> None:
        ids = _turn_ids.get()
        if ids:
            session_id, user_id = ids
            span.set_attribute("langfuse.session.id", session_id)
            span.set_attribute("langfuse.user.id", user_id)

    def on_end(self, span) -> None:  # pragma: no cover - nothing to do
        pass


class LangfuseTracingPlugin(BasePlugin):
    def __init__(self) -> None:
        super().__init__(name="langfuse_tracing")
        self._turns: dict[str, dict[str, Any]] = {}
        self._processor_attached = False

    def _attach_processor(self) -> None:
        # ADK installs its SDK TracerProvider lazily, so attach on first use.
        if self._processor_attached:
            return
        provider = trace.get_tracer_provider()
        if hasattr(provider, "add_span_processor"):
            provider.add_span_processor(SessionAttributesProcessor())
            self._processor_attached = True

    async def before_run_callback(self, *, invocation_context) -> None:
        self._attach_processor()
        span = trace.get_current_span()
        session_id = invocation_context.session.id
        user_id = invocation_context.user_id
        _turn_ids.set((session_id, user_id))
        self._turns[invocation_context.invocation_id] = {"span": span, "reply": []}
        if span.is_recording():
            span.set_attributes({
                "langfuse.trace.name": "send_money_turn",
                "langfuse.observation.input": _text(invocation_context.user_content),
                "langfuse.session.id": session_id,
                "langfuse.user.id": user_id,
                "langfuse.trace.tags": ["send_money_agent"],
            })
        return None

    async def before_agent_callback(self, *, agent, callback_context) -> None:
        # The invoke_agent span sits between the turn and the model/tool calls;
        # give it the same input/output so no node in the tree is blank.
        span = trace.get_current_span()
        turn = self._turns.get(callback_context.invocation_id)
        if turn is not None and span.is_recording():
            turn["agent_span"] = span
            span.set_attribute("langfuse.observation.input", _text(callback_context.user_content))
        return None

    async def after_agent_callback(self, *, agent, callback_context) -> None:
        turn = self._turns.get(callback_context.invocation_id)
        span = (turn or {}).get("agent_span")
        if span is not None and span.is_recording():
            span.set_attribute("langfuse.observation.output", "\n\n".join(turn["reply"]))
        return None

    async def on_event_callback(self, *, invocation_context, event) -> None:
        turn = self._turns.get(invocation_context.invocation_id)
        if turn is not None and event.author != "user" and not event.partial:
            text = _text(event.content)
            if text:
                turn["reply"].append(text)
        return None

    async def after_run_callback(self, *, invocation_context) -> None:
        turn = self._turns.pop(invocation_context.invocation_id, None)
        if not turn or not turn["span"].is_recording():
            return None
        draft = st.load(invocation_context.session.state)
        span = turn["span"]
        reply = "\n\n".join(turn["reply"])
        span.set_attribute("langfuse.observation.output", reply)
        # The judge compares the reply against this snapshot.
        span.set_attribute("langfuse.observation.metadata.transfer_state", _json(st.public_view(draft)))
        span.set_attribute("langfuse.trace.metadata.transfer_status", draft.status)
        return None

    async def after_tool_callback(self, *, tool, tool_args, tool_context, result) -> None:
        span = trace.get_current_span()
        if span.is_recording():
            span.set_attribute("langfuse.observation.input", _json(tool_args))
            span.set_attribute("langfuse.observation.output", _json(result))
        return None
