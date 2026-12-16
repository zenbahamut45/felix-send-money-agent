"""End-to-end conversations against the real model through ADK's Runner.

Skipped unless RUN_LIVE_TESTS=1 (needs Gemini credentials). Assertions are on
session *state*, not on the model's wording, so they're stable across runs.
"""

import os
import uuid

import pytest
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from agents.send_money import root_agent

pytestmark = pytest.mark.skipif(os.getenv("RUN_LIVE_TESTS") != "1", reason="set RUN_LIVE_TESTS=1 to run")

APP = "send_money"


async def converse(messages: list[str]) -> tuple[dict, list[str]]:
    sessions = InMemorySessionService()
    runner = Runner(agent=root_agent, app_name=APP, session_service=sessions)
    session = await sessions.create_session(app_name=APP, user_id="test")
    replies = []
    for text in messages:
        parts = []
        async for event in runner.run_async(
            user_id="test",
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text=text)]),
        ):
            if event.content and event.content.parts and event.author != "user":
                parts += [p.text for p in event.content.parts if p.text and not p.thought]
        replies.append(" ".join(parts))
        print(f"\nUSER:  {text}\nAGENT: {replies[-1]}")
    final = await sessions.get_session(app_name=APP, user_id="test", session_id=session.id)
    return final.state["transfer"], replies


@pytest.mark.asyncio
async def test_open_ended_to_confirmation_with_correction_and_ambiguity():
    draft, replies = await converse([
        "Hi, I want to send money",
        "To John",
        "The one in Honduras",
        "150 dollars",
        "Actually make it 120",
        "Cash pickup please",
        "Yes, send it",
    ])
    assert draft["status"] == "confirmed", replies
    assert draft["beneficiary"]["full_name"] == "John Rivera"
    assert draft["amount"] == 120
    assert draft["delivery_method"] == "cash_pickup"
    assert draft["confirmation"]["reference"].startswith("FLX-")


@pytest.mark.asyncio
async def test_side_question_does_not_lose_state():
    draft, replies = await converse([
        "I'd like to send $300 to Maria Lopez",
        "Wait, what's the exchange rate to Mexico today?",
        "ok, mobile wallet",
    ])
    assert draft["amount"] == 300 and draft["delivery_method"] == "mobile_wallet"
    assert draft["status"] == "ready_for_review"
    assert "18.45" in replies[1]


@pytest.mark.asyncio
async def test_country_change_mid_flow():
    draft, _ = await converse([
        "Send 200 dollars to Pedro Alvarez in Mexico by mobile wallet",
        "Sorry, he's in Guatemala, not Mexico",
    ])
    assert draft["country"] == "GT"
    assert draft["delivery_method"] is None  # no mobile wallet in Guatemala
    assert draft["beneficiary"]["full_name"] == "Pedro Alvarez"
