"""Send Money agent: a single ADK LlmAgent over a deterministic state model.

    user ──► LlmAgent (Gemini) ──► tools ──► state.py rules ──► session.state["transfer"]
                 ▲                                                    │
                 └──────── instruction rebuilt from state each turn ◄─┘

See README.md for the reasoning behind a single agent vs. a multi-agent tree.
"""

from __future__ import annotations

import os

from google.adk.agents import LlmAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.apps import App
from google.genai import types

from . import state as st
from .prompts import build_instruction
from .tools import ALL_TOOLS
from .tracing import LangfuseTracingPlugin

MODEL = os.getenv("SEND_MONEY_MODEL", "gemini-3.5-flash")


def ensure_transfer_state(callback_context: CallbackContext) -> None:
    """Seed an empty draft on the first turn so clients can render state
    before the model has recorded anything."""
    if st.STATE_KEY not in callback_context.state:
        st.save(callback_context.state, st.TransferDraft())
    return None


root_agent = LlmAgent(
    name="send_money_agent",
    model=MODEL,
    description="Guides a user through setting up an international money transfer.",
    instruction=build_instruction,
    tools=ALL_TOOLS,
    before_agent_callback=ensure_transfer_state,
    generate_content_config=types.GenerateContentConfig(temperature=0.2),
)

# The App wraps the agent with application-wide plugins. ADK's loader picks up
# `app` before `root_agent`. The tracing plugin is inert unless OTLP export is
# configured (see observability/).
app = App(name="send_money", root_agent=root_agent, plugins=[LangfuseTracingPlugin()])
