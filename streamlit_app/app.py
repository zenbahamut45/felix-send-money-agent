"""Streamlit test harness for the Send Money agent.

Left: the conversation. Right: the agent's internal state, read straight from
the ADK session (the same JSON the agent's tools write), so you can watch what
it has gathered, what's pending and what it will ask next.
"""

from __future__ import annotations

import json
import os
import uuid

import streamlit as st

from api_client import AgentClient

API_URL = os.getenv("AGENT_API_URL", "http://localhost:8080")
PASSCODE = os.getenv("APP_PASSCODE", "")
LANGFUSE_UI_URL = os.getenv("LANGFUSE_UI_URL", "").rstrip("/")  # set only when Langfuse runs

FIELDS = [
    ("beneficiary", "Recipient"),
    ("country", "Country"),
    ("amount", "Amount"),
    ("delivery_method", "Delivery"),
]
STATUS_BADGE = {
    "collecting": ("🟡", "Collecting details"),
    "ready_for_review": ("🔵", "Ready for review"),
    "confirmed": ("🟢", "Confirmed"),
    "cancelled": ("⚪", "Cancelled"),
}
COUNTRY_NAMES = {"MX": "Mexico", "GT": "Guatemala", "HN": "Honduras", "SV": "El Salvador", "CO": "Colombia", "DO": "Dominican Republic"}
SCENARIOS = {
    "Open-ended start": ["I want to send money"],
    "Everything at once": ["Send $250 to Maria Lopez by mobile wallet"],
    "Ambiguous recipient": ["Send 100 dollars to John", "The one in Honduras"],
    "Mid-flow correction": ["I need to send 300 to Carlos Mendoza", "Actually make it 450", "cash pickup"],
    "Side question": ["I want to send money to Colombia", "What's the exchange rate there and how long does it take?"],
}

st.set_page_config(page_title="Félix · Send Money Agent", page_icon="💸", layout="wide")


# ---------------------------------------------------------------- access gate
if PASSCODE and not st.session_state.get("authed"):
    st.title("💸 Send Money Agent")
    code = st.text_input("Demo passcode", type="password")
    if code:
        if code == PASSCODE:
            st.session_state.authed = True
            st.rerun()
        st.error("Incorrect passcode.")
    st.stop()


# ---------------------------------------------------------------- session
client = AgentClient(API_URL)


def new_conversation() -> None:
    st.session_state.user_id = f"demo-{uuid.uuid4().hex[:6]}"
    st.session_state.session_id = client.create_session(st.session_state.user_id)
    st.session_state.messages = []
    st.session_state.agent_state = {}


def send(text: str) -> None:
    st.session_state.messages.append({"role": "user", "content": text})
    with st.spinner("Thinking…"):
        try:
            result = client.send(st.session_state.user_id, st.session_state.session_id, text)
            reply, trace = result.reply or "_(no text reply)_", result.trace
        except Exception as exc:  # surface API errors in the chat instead of crashing
            reply, trace = f"⚠️ Agent API error: `{exc}`", []
        st.session_state.messages.append({"role": "assistant", "content": reply, "trace": trace})
        try:
            st.session_state.agent_state = client.get_state(st.session_state.user_id, st.session_state.session_id)
        except Exception:
            pass


if "session_id" not in st.session_state:
    try:
        new_conversation()
    except Exception as exc:
        st.error(f"Can't reach the agent API at {API_URL}: {exc}")
        st.stop()


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("💸 Send Money Agent")
    st.caption("Google ADK · Gemini · Félix technical assessment")
    if st.button("🔄 New conversation", use_container_width=True):
        new_conversation()
        st.rerun()

    st.subheader("Try a scenario")
    st.caption("Sends the scenario's messages one after another.")
    for name, script in SCENARIOS.items():
        if st.button(name, use_container_width=True, help=" → ".join(script)):
            new_conversation()
            st.session_state.pending_script = list(script)
            st.rerun()

    st.divider()
    ok = client.health()
    st.caption(f"API: `{API_URL}` {'✅' if ok else '❌'}")
    st.caption(f"Session: `{st.session_state.session_id[:8]}…`")
    if LANGFUSE_UI_URL:
        st.link_button(
            "🔭 This conversation in Langfuse",
            f"{LANGFUSE_UI_URL}/sessions/{st.session_state.session_id}",
            use_container_width=True,
        )
    with st.expander("Saved recipients (mock data)"):
        st.markdown(
            "- John Martinez · Mexico\n- John Rivera · Honduras\n- Maria Lopez · Mexico\n"
            "- María Fernanda Ruiz · Colombia\n- Carlos Mendoza · Guatemala\n\n"
            "Supported: Mexico, Guatemala, Honduras, El Salvador, Colombia, Dominican Republic"
        )

# Play scripted scenarios one message per rerun so the UI updates between turns.
if st.session_state.get("pending_script"):
    send(st.session_state.pending_script.pop(0))
    st.rerun()


# ---------------------------------------------------------------- layout
chat_col, state_col = st.columns([3, 2], gap="large")

with chat_col:
    st.subheader("Conversation")
    if not st.session_state.messages:
        st.info("Say something like **“I want to send money”**, or pick a scenario on the left.")
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg.get("trace"):
                with st.expander(f"🔧 Agent trace ({sum(t['type'] == 'call' for t in msg['trace'])} tool calls)"):
                    for t in msg["trace"]:
                        if t["type"] == "call":
                            st.markdown(f"**→ `{t['name']}`**")
                            st.code(json.dumps(t["args"], indent=2, ensure_ascii=False), language="json")
                        else:
                            resp = t["response"]
                            # Keep the trace focused on what changed this call.
                            short = {k: v for k, v in resp.items() if k != "transfer"} or resp
                            st.markdown(f"**← `{t['name']}`**")
                            st.code(json.dumps(short, indent=2, ensure_ascii=False), language="json")

with state_col:
    st.subheader("Agent state")
    draft = st.session_state.agent_state.get("transfer") or {}
    status = draft.get("status", "collecting")
    icon, label = STATUS_BADGE.get(status, ("⚪", status))
    st.markdown(f"**Status:** {icon} {label}")

    # Recompute the same view the agent sees, from the raw draft.
    ben = draft.get("beneficiary") or {}
    values = {
        "beneficiary": ben.get("full_name") and f"{ben['full_name']}{'' if ben.get('id') else ' (new)'}",
        "country": COUNTRY_NAMES.get(draft.get("country"), draft.get("country")),
        "amount": draft.get("amount") is not None and f"{draft['amount']:,.2f} {draft.get('amount_currency', 'USD')}",
        "delivery_method": draft.get("delivery_method") and draft["delivery_method"].replace("_", " ").title(),
    }
    missing = [k for k, _ in FIELDS if not values[k]]
    next_field = None if draft.get("pending_clarification") else (missing[0] if missing else None)
    rows = []
    for key, name in FIELDS:
        if values[key]:
            rows.append(f"| ✅ | {name} | {values[key]} |")
        elif key == next_field:
            rows.append(f"| 👉 | {name} | _asking next_ |")
        else:
            rows.append(f"| ⬜ | {name} | _pending_ |")
    st.markdown("| | Field | Value |\n|---|---|---|\n" + "\n".join(rows))

    if draft.get("pending_clarification"):
        c = draft["pending_clarification"]
        st.warning("**Clarification needed:** " + c["question"])
        for opt in c.get("options", []):
            st.markdown(f"- {opt['label']}")

    if draft.get("corrections"):
        with st.expander(f"✏️ Corrections ({len(draft['corrections'])})", expanded=True):
            for c in draft["corrections"]:
                st.markdown(f"- **{c['field']}**: ~~{c['old']}~~ → {c['new']}")

    if draft.get("confirmation"):
        st.success(f"Submitted · reference **{draft['confirmation']['reference']}**")
        st.code(json.dumps(draft["confirmation"], indent=2, ensure_ascii=False), language="json")

    with st.expander("Raw session state (ADK)"):
        st.json(st.session_state.agent_state or {})


# ---------------------------------------------------------------- input
if prompt := st.chat_input("Type a message…"):
    send(prompt)
    st.rerun()
