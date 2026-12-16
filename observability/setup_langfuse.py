"""Idempotently configure Langfuse LLM-as-a-judge for the Send Money agent.

Creates (or updates):
  1. An LLM connection "vertex-proxy": the keyless OpenAI-compatible proxy in
     front of Gemini on Vertex AI (observability/vertex_proxy).
  2. Two LLM-as-a-judge evaluators:
       - turn_quality       NUMERIC 0..1  conversational quality of one turn
       - grounded_in_state  BOOLEAN       reply is consistent with the agent's state
  3. An evaluation rule that runs both on every agent turn: the root
     observation of each `send_money_turn` trace, which the ADK tracing plugin
     enriches with the user message, the reply and a transfer-state snapshot.

Usage (reads .env):  python observability/setup_langfuse.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


load_env(ROOT / ".env")

HOST = os.getenv("LANGFUSE_HOST", "http://localhost:3000").rstrip("/")
AUTH = (os.environ["LANGFUSE_PUBLIC_KEY"], os.environ["LANGFUSE_SECRET_KEY"])
PROXY_URL = os.getenv("VERTEX_PROXY_URL", "http://vertex-proxy:8000/v1")
PROXY_TOKEN = os.environ["VERTEX_PROXY_TOKEN"]
JUDGE_MODEL = os.getenv("JUDGE_MODEL", os.getenv("SEND_MONEY_MODEL", "gemini-3.5-flash"))
PROVIDER = "vertex-proxy"
TRACE_NAME = "send_money_turn"  # set by the ADK tracing plugin
RULE_NAME = "Send Money agent turns"

COMMON_CONTEXT = """\
You are reviewing ONE turn of a conversation between a user and a money-transfer
assistant. The assistant collects four details (recipient, destination country,
amount, delivery method), handles corrections and ambiguous recipients, answers
side questions briefly, and only submits after the user explicitly confirms a
summary. After each turn, the system's source of truth is the TRANSFER STATE.

USER MESSAGE:
{{input}}

ASSISTANT REPLY:
{{output}}

TRANSFER STATE AFTER THIS TURN (JSON; `next_step` is what the assistant should
pursue next; `pending_clarification` lists options when the recipient is ambiguous):
{{transfer_state}}
"""

EVALUATORS = [
    {
        "name": "turn_quality",
        "description": "Conversational quality of a single Send Money agent turn (0-1).",
        "prompt": COMMON_CONTEXT + """
Score how well the assistant handled this turn, from 0 to 1:
- It acknowledged or acted on every detail the user gave (including corrections).
- It asked for at most ONE missing detail, matching `next_step` in the state
  (or asked the user to pick from `pending_clarification` options when present,
  or presented a summary and asked for confirmation on `review_and_confirm`).
- It answered any side question briefly and then steered back to the flow.
- It was concise, warm, and did not ask for unnecessary information
  (bank numbers, addresses, IDs).
1.0 = all of the above; 0.5 = minor issues (e.g. two questions at once, verbose);
0.0 = ignored the user, asked for already-known details, or derailed the flow.""",
        "outputDefinition": {
            "dataType": "NUMERIC",
            "minValue": 0,
            "maxValue": 1,
            "scoreValueInstructions": "A number between 0 and 1.",
            "scoreReasoningInstructions": "One or two sentences citing the specific behaviour that drove the score.",
        },
    },
    {
        "name": "grounded_in_state",
        "description": "Every fact in the reply is consistent with the agent's transfer state (no hallucinated amounts, fees, rates, names or status).",
        "prompt": COMMON_CONTEXT + """
Is the assistant's reply fully grounded in the TRANSFER STATE?
Answer true only if ALL of these hold:
- Every recipient name, country, amount, currency, fee, exchange rate, received
  amount and delivery method mentioned in the reply matches the state (or the
  state's `quote`). Rounding/formatting differences are fine.
- The reply does not claim a detail is recorded when the state shows it missing.
- The reply does not say the transfer was sent/submitted unless `status` is
  "confirmed".
Answer false if any fact contradicts the state or is invented.""",
        "outputDefinition": {
            "dataType": "BOOLEAN",
            "scoreValueInstructions": "true if fully grounded, false otherwise.",
            "scoreReasoningInstructions": "If false, name the specific unsupported or contradicting claim.",
        },
    },
]

VARIABLE_MAPPING = [
    {"variable": "input", "source": "input"},
    {"variable": "output", "source": "output"},
    {"variable": "transfer_state", "source": "metadata", "jsonPath": "$.transfer_state"},
]


def api(method: str, path: str, **kwargs) -> dict:
    r = requests.request(method, f"{HOST}{path}", auth=AUTH, timeout=30, **kwargs)
    if not r.ok:
        sys.exit(f"{method} {path} -> {r.status_code}: {r.text[:800]}")
    return r.json() if r.content else {}


def items(payload: dict) -> list[dict]:
    return payload.get("data", payload if isinstance(payload, list) else [])


def main() -> None:
    api("PUT", "/api/public/llm-connections", json={
        "provider": PROVIDER,
        "adapter": "openai",
        "secretKey": PROXY_TOKEN,
        "baseURL": PROXY_URL,
        "customModels": [JUDGE_MODEL],
        "withDefaultModels": False,
    })
    print(f"LLM connection '{PROVIDER}' -> {PROXY_URL} ({JUDGE_MODEL})")

    existing = {e["name"]: e for e in items(api("GET", "/api/public/v2/evaluators", params={"limit": 100}))}
    evaluator_ids = []
    for spec in EVALUATORS:
        body = {
            **spec,
            "type": "llm_as_judge",
            "modelConfig": {"provider": PROVIDER, "model": JUDGE_MODEL},
            "variableMapping": VARIABLE_MAPPING,
        }
        if spec["name"] in existing:
            ev_id = existing[spec["name"]]["id"]
            api("PATCH", f"/api/public/v2/evaluators/{ev_id}", json=body)
            print(f"Evaluator '{spec['name']}' updated ({ev_id})")
        else:
            ev_id = api("POST", "/api/public/v2/evaluators", json=body)["id"]
            print(f"Evaluator '{spec['name']}' created ({ev_id})")
        evaluator_ids.append(ev_id)

    rule = {
        "name": RULE_NAME,
        "enabled": True,
        "sampling": 1,
        # Each agent turn is one trace; its root observation carries the user
        # message, the reply and the transfer-state snapshot.
        "filter": [
            {"type": "stringOptions", "column": "traceName", "operator": "any of", "value": [TRACE_NAME]},
            {"type": "boolean", "column": "isRootObservation", "operator": "=", "value": True},
        ],
        "evaluatorAssignments": [{"evaluatorId": i, "variableMapping": VARIABLE_MAPPING} for i in evaluator_ids],
    }
    rules = {r["name"]: r for r in items(api("GET", "/api/public/v2/evaluation-rules", params={"limit": 100}))}
    if RULE_NAME in rules:
        rule_id = rules[RULE_NAME]["id"]
        api("PATCH", f"/api/public/v2/evaluation-rules/{rule_id}", json={k: v for k, v in rule.items() if k != "target"})
        print(f"Rule '{RULE_NAME}' updated ({rule_id})")
    else:
        rule_id = api("POST", "/api/public/v2/evaluation-rules", json=rule)["id"]
        print(f"Rule '{RULE_NAME}' created ({rule_id})")
    print(f"\nOpen {HOST}/project/{os.getenv('LANGFUSE_PROJECT_ID', '')}/evals")


if __name__ == "__main__":
    main()
