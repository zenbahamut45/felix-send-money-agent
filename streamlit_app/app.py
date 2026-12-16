"""Streamlit test harness: a messaging-style chat with the agent, live transfer state alongside."""

from __future__ import annotations

import html
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import streamlit as st

from api_client import AgentClient

API_URL = os.getenv("AGENT_API_URL", "http://localhost:8080")
PASSCODE = os.getenv("APP_PASSCODE", "")
LANGFUSE_UI_URL = os.getenv("LANGFUSE_UI_URL", "").rstrip("/")  # set only when Langfuse runs
AGENT_NAME = "Félix Assistant"
AGENT_INITIALS = "FA"

FIELDS = [
    ("beneficiary", "Recipient"),
    ("country", "Country"),
    ("amount", "Amount"),
    ("delivery_method", "Delivery"),
]
STATUS_BADGE = {
    "collecting": ("collecting", "Collecting details"),
    "ready_for_review": ("review", "Ready for review"),
    "confirmed": ("confirmed", "Confirmed"),
    "cancelled": ("cancelled", "Cancelled"),
}
COUNTRY_NAMES = {"MX": "Mexico", "GT": "Guatemala", "HN": "Honduras", "SV": "El Salvador", "CO": "Colombia", "DO": "Dominican Republic"}
SCENARIOS = {
    "Open-ended start": ["I want to send money"],
    "Everything at once": ["Send $250 to Maria Lopez by mobile wallet"],
    "Ambiguous recipient": ["Send 100 dollars to John", "The one in Honduras"],
    "Mid-flow correction": ["I need to send 300 to Carlos Mendoza", "Actually make it 450", "cash pickup"],
    "Side question": ["I want to send money to Colombia", "What's the exchange rate there and how long does it take?"],
}

st.set_page_config(page_title="Félix · Send Money Agent", page_icon="💸", layout="wide", initial_sidebar_state="auto")
st.markdown(f"<style>{(Path(__file__).parent / 'style.css').read_text()}</style>", unsafe_allow_html=True)


def avatar(size: str = "") -> str:
    return f'<div class="fx-avatar {size}">{AGENT_INITIALS}</div>'


if PASSCODE and not st.session_state.get("authed"):
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid, st.container(key="gate"):
        st.html(
            f'{avatar("lg")}<div class="fx-gate-title">{AGENT_NAME}</div>'
            '<div class="fx-gate-sub">Send Money Agent · enter the demo passcode to start chatting</div>'
        )
        code = st.text_input("Demo passcode", type="password", label_visibility="collapsed", placeholder="Demo passcode")
        if code:
            if code == PASSCODE:
                st.session_state.authed = True
                st.rerun()
            st.error("Incorrect passcode.")
    st.stop()


client = AgentClient(API_URL)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def clock(ts: datetime | None) -> str:
    """Format a UTC timestamp in the viewer's browser timezone, e.g. '4:07 PM'."""
    if ts is None:
        return ""
    offset = st.context.timezone_offset  # minutes, as in JS getTimezoneOffset(); None before the browser reports it
    local = ts.astimezone(timezone(-timedelta(minutes=offset))) if offset is not None else ts
    return local.strftime("%I:%M %p").lstrip("0")


def new_conversation() -> None:
    st.session_state.user_id = f"demo-{uuid.uuid4().hex[:6]}"
    st.session_state.session_id = client.create_session(st.session_state.user_id)
    st.session_state.messages = []
    st.session_state.agent_state = {}
    st.session_state.awaiting_reply = False
    st.session_state.pending_script = []


def queue_user_message(text: str) -> None:
    """Show the user's bubble right away; the agent call runs at the end of the script, behind a typing indicator."""
    st.session_state.messages.append({"role": "user", "content": text, "ts": now_utc()})
    st.session_state.awaiting_reply = True


def fetch_reply() -> None:
    text = st.session_state.messages[-1]["content"]
    try:
        result = client.send(st.session_state.user_id, st.session_state.session_id, text)
        reply, trace = result.reply or "_(no text reply)_", result.trace
    except Exception as exc:  # surface API errors in the chat instead of crashing
        reply, trace = f"⚠️ Agent API error: `{exc}`", []
    st.session_state.messages.append({"role": "assistant", "content": reply, "trace": trace, "ts": now_utc()})
    st.session_state.awaiting_reply = False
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

if not st.session_state.awaiting_reply and st.session_state.get("pending_script"):
    queue_user_message(st.session_state.pending_script.pop(0))
awaiting = st.session_state.awaiting_reply


with st.sidebar:
    st.html(
        f'<div class="fx-brand">{avatar()}<div><div class="fx-brand-name">Send Money Agent</div>'
        '<div class="fx-brand-sub">Google ADK · Gemini · Félix technical assessment</div></div></div>'
    )
    if st.button("New conversation", icon=":material/edit_square:", type="primary", use_container_width=True):
        new_conversation()
        st.rerun()

    st.markdown("**Try a scenario**")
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


def render_trace(trace: list[dict]) -> None:
    calls = sum(t["type"] == "call" for t in trace)
    with st.expander(f"{calls} tool call{'s' if calls != 1 else ''}", icon=":material/build:"):
        for t in trace:
            if t["type"] == "call":
                st.markdown(f"**→ `{t['name']}`**")
                st.code(json.dumps(t["args"], indent=2, ensure_ascii=False), language="json")
            else:
                resp = t["response"]
                short = {k: v for k, v in resp.items() if k != "transfer"} or resp
                st.markdown(f"**← `{t['name']}`**")
                st.code(json.dumps(short, indent=2, ensure_ascii=False), language="json")


def render_messages() -> None:
    messages = st.session_state.messages
    st.html('<div class="fx-chip fx-day">Today</div>')
    st.html(
        '<div class="fx-chip fx-notice">🔒 Demo conversation with an AI agent. '
        "Recipients, rates and transfers are mock data; no real money moves.</div>"
    )
    if not messages and not awaiting:
        st.html('<div class="fx-chip fx-hint">Say <b>“I want to send money”</b>, or pick a scenario in the sidebar.</div>')
    for i, msg in enumerate(messages):
        role = "user" if msg["role"] == "user" else "agent"
        with st.container(key=f"bubble-{role}-{i}"):
            st.markdown(msg["content"])
            if role == "user":
                read = i + 1 < len(messages)  # the agent has answered this message
                ticks = f'<span class="fx-ticks{" read" if read else ""}" title="{"Read" if read else "Delivered"}">✓✓</span>'
            else:
                ticks = ""
            if msg.get("trace"):
                render_trace(msg["trace"])
            st.html(f'<div class="fx-meta">{clock(msg.get("ts"))}{ticks}</div>')
    if awaiting:
        st.html('<div class="fx-typing" aria-label="Agent is typing"><span></span><span></span><span></span></div>')


def field_values(draft: dict) -> dict:
    ben = draft.get("beneficiary") or {}
    return {
        "beneficiary": ben.get("full_name") and f"{ben['full_name']}{'' if ben.get('id') else ' (new)'}",
        "country": COUNTRY_NAMES.get(draft.get("country"), draft.get("country")),
        "amount": draft.get("amount") is not None and f"{draft['amount']:,.2f} {draft.get('amount_currency', 'USD')}",
        "delivery_method": draft.get("delivery_method") and draft["delivery_method"].replace("_", " ").title(),
    }


def render_details() -> None:
    draft = st.session_state.agent_state.get("transfer") or {}
    status = draft.get("status", "collecting")
    css, label = STATUS_BADGE.get(status, ("cancelled", status))
    values = field_values(draft)
    missing = [k for k, _ in FIELDS if not values[k]]
    clarification = draft.get("pending_clarification")
    next_field = None if clarification else (missing[0] if missing else None)
    names = dict(FIELDS)

    if status == "confirmed":
        next_step = "Transfer submitted. Nothing left to collect."
    elif status == "cancelled":
        next_step = "Transfer cancelled."
    elif clarification:
        next_step = "Waiting for the customer to answer a clarifying question."
    elif status == "ready_for_review" or not missing:
        next_step = "Customer reviews the summary and confirms."
    else:
        next_step = f"Ask for the {names[next_field].lower()}."

    done = len(FIELDS) - len(missing)
    rows = []
    for key, name in FIELDS:
        if values[key]:
            state, mark, value = "done", "✓", html.escape(str(values[key]))
        elif key == next_field:
            state, mark, value = "next", "→", "<i>asking next</i>"
        else:
            state, mark, value = "todo", "", "<i>missing</i>"
        rows.append(
            f'<div class="fx-field {state}"><span class="fx-dot">{mark}</span>'
            f'<span class="fx-field-name">{name}</span><span class="fx-field-value">{value}</span></div>'
        )
    st.html(
        f'<div class="fx-details-head"><span class="fx-details-title">Transfer details</span>'
        f'<span class="fx-status {css}">{html.escape(label)}</span></div>'
        f'<div class="fx-progress"><div style="width:{done / len(FIELDS):.0%}"></div></div>'
        f'<div class="fx-progress-label">{done} of {len(FIELDS)} details collected'
        f'{" · missing " + ", ".join(names[k] for k in missing) if missing else ""}</div>'
        f'<div class="fx-fields">{"".join(rows)}</div>'
        f'<div class="fx-next"><span>Next step</span>{html.escape(next_step)}</div>'
    )

    if clarification:
        st.warning("**Clarification needed:** " + clarification["question"])
        for opt in clarification.get("options", []):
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


chat_col, details_col = st.columns([5, 3], gap="medium")

with chat_col, st.container(key="phone", gap=None):
    status_line = '<span class="typing">typing…</span>' if awaiting else "online"
    st.html(
        f'<div class="fx-header">{avatar()}<div class="fx-header-text"><div class="fx-name">{AGENT_NAME}</div>'
        f'<div class="fx-status-line">{status_line}</div></div>'
        f'<div class="fx-header-tag">Send money · AI agent</div></div>'
    )
    with st.container(key="chatpane", height=560, autoscroll=True):
        render_messages()
    prompt = st.chat_input("Type a message", key="composer", disabled=awaiting)

with details_col, st.container(key="details"):
    render_details()


if prompt:
    queue_user_message(prompt)
    st.rerun()

if awaiting:
    fetch_reply()
    st.rerun()
