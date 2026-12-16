"""Tiny client for the ADK REST API exposed by agent_service."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import requests

TIMEOUT = 90


def _get(d: dict, *keys):
    """Read a key that may be camelCase or snake_case."""
    for k in keys:
        if k in d:
            return d[k]
    return None


@dataclass
class TurnResult:
    reply: str
    trace: list[dict] = field(default_factory=list)  # tool calls and results, in order


class AgentClient:
    def __init__(self, base_url: str, app_name: str = "send_money"):
        self.base_url = base_url.rstrip("/")
        self.app_name = app_name
        # On Cloud Run the API is private; the UI's service account mints an
        # ID token for it. Locally this is off.
        self.use_id_token = os.getenv("AGENT_API_USE_ID_TOKEN", "false").lower() == "true"

    def _headers(self) -> dict:
        if not self.use_id_token:
            return {}
        import google.auth.transport.requests
        import google.oauth2.id_token

        token = google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), self.base_url)
        return {"Authorization": f"Bearer {token}"}

    def health(self) -> bool:
        try:
            return requests.get(f"{self.base_url}/health", headers=self._headers(), timeout=5).ok
        except requests.RequestException:
            return False

    def create_session(self, user_id: str) -> str:
        r = requests.post(
            f"{self.base_url}/apps/{self.app_name}/users/{user_id}/sessions",
            json={},
            headers=self._headers(),
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        return r.json()["id"]

    def get_state(self, user_id: str, session_id: str) -> dict:
        r = requests.get(
            f"{self.base_url}/apps/{self.app_name}/users/{user_id}/sessions/{session_id}",
            headers=self._headers(),
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        return r.json().get("state", {}) or {}

    def send(self, user_id: str, session_id: str, text: str) -> TurnResult:
        r = requests.post(
            f"{self.base_url}/run",
            json={
                "appName": self.app_name,
                "userId": user_id,
                "sessionId": session_id,
                "newMessage": {"role": "user", "parts": [{"text": text}]},
            },
            headers=self._headers(),
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        return self._parse_events(r.json())

    @staticmethod
    def _parse_events(events: list[dict]) -> TurnResult:
        texts, trace = [], []
        for ev in events:
            if ev.get("author") == "user":
                continue
            for part in (ev.get("content") or {}).get("parts", []) or []:
                call = _get(part, "functionCall", "function_call")
                resp = _get(part, "functionResponse", "function_response")
                if call:
                    trace.append({"type": "call", "name": call.get("name"), "args": call.get("args", {})})
                elif resp:
                    trace.append({"type": "result", "name": resp.get("name"), "response": resp.get("response", {})})
                elif part.get("text") and not part.get("thought"):
                    texts.append(part["text"])
        return TurnResult(reply="\n\n".join(t.strip() for t in texts if t.strip()), trace=trace)
