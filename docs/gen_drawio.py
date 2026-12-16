"""Generates docs/architecture.drawio (two pages)."""
import sys
from xml.sax.saxutils import escape

out = sys.argv[1]

BOX = "rounded=1;whiteSpace=wrap;html=1;arcSize=8;fontSize=12;align=center;verticalAlign=middle;spacing=8;"
BLUE = "fillColor=#dae8fc;strokeColor=#6c8ebf;"
GREEN = "fillColor=#d5e8d4;strokeColor=#82b366;"
YELLOW = "fillColor=#fff2cc;strokeColor=#d6b656;"
PURPLE = "fillColor=#e1d5e7;strokeColor=#9673a6;"
GREY = "fillColor=#f5f5f5;strokeColor=#666666;fontColor=#333333;"
RED = "fillColor=#f8cecc;strokeColor=#b85450;"
CONTAINER = "rounded=1;whiteSpace=wrap;html=1;arcSize=3;verticalAlign=top;align=left;spacingLeft=10;spacingTop=6;fontStyle=1;fontSize=13;"
EDGE = "edgeStyle=orthogonalEdgeStyle;rounded=1;html=1;endArrow=block;endFill=1;fontSize=11;labelBackgroundColor=#ffffff;"


class Page:
    def __init__(self, name):
        self.name, self.cells, self.n = name, [], 2

    def _id(self):
        self.n += 1
        return f"c{self.n}"

    def box(self, label, x, y, w, h, style=BOX + BLUE):
        i = self._id()
        self.cells.append(
            f'<mxCell id="{i}" value="{escape(label, {chr(34): "&quot;"})}" style="{style}" vertex="1" parent="1">'
            f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>'
        )
        return i

    def edge(self, a, b, label="", style=EDGE):
        i = self._id()
        self.cells.append(
            f'<mxCell id="{i}" value="{escape(label, {chr(34): "&quot;"})}" style="{style}" edge="1" parent="1" source="{a}" target="{b}">'
            f'<mxGeometry relative="1" as="geometry"/></mxCell>'
        )
        return i

    def xml(self):
        body = "".join(self.cells)
        return (
            f'<diagram name="{self.name}" id="{self.name.replace(" ", "-").lower()}">'
            '<mxGraphModel dx="1400" dy="900" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="1400" pageHeight="900" math="0" shadow="0">'
            f'<root><mxCell id="0"/><mxCell id="1" parent="0"/>{body}</root></mxGraphModel></diagram>'
        )


# ------------------------------------------------------------------ page 1
p1 = Page("1 System architecture")
p1.box("<b>Félix Send Money Agent — system architecture</b>", 40, 10, 700, 30, "text;html=1;fontSize=18;align=left;")
user = p1.box("<b>User / interviewer</b><br>(browser)", 40, 210, 120, 80, BOX + GREY)
p1.box("docker compose (local)  ·  2 × Cloud Run services (deployed)", 190, 60, 820, 420, CONTAINER + "fillColor=none;dashed=1;strokeColor=#999999;")
ui = p1.box(
    "<b>streamlit</b> :8501<br><br>• Chat<br>• Live agent-state panel<br>• Per-turn tool trace<br>• One-click demo scenarios<br>• Optional passcode gate",
    220, 140, 200, 200, BOX + YELLOW + "align=left;",
)
p1.box("<b>agent-api</b> :8080 — ADK FastAPI app (<font face=\"Courier New\">get_fast_api_app</font>)", 470, 100, 520, 360, CONTAINER + "fillColor=#f9fbff;strokeColor=#6c8ebf;")
rest = p1.box(
    "<b>ADK REST endpoints</b> (no custom routes)<br><font face=\"Courier New\" style=\"font-size:11px\">POST /apps/{app}/users/{user}/sessions · POST /run · POST /run_sse<br>GET /apps/{app}/users/{user}/sessions/{id} · GET /health</font>",
    490, 140, 480, 60, BOX + BLUE,
)
runner = p1.box("<b>ADK Runner</b><br>event loop, state_delta commits", 490, 230, 200, 60, BOX + BLUE)
sess = p1.box("<b>SessionService</b> (memory://)<br><font face=\"Courier New\">session.state[\"transfer\"]</font>", 760, 230, 210, 60, BOX + GREEN)
agent = p1.box(
    "<b>LlmAgent: send_money_agent</b><br>instruction = build_instruction(state)  ·  6 function tools<br>state.py rules  ·  catalog.py mock data",
    490, 330, 480, 80, BOX + PURPLE,
)
llm = p1.box("<b>Gemini 3.5 Flash</b><br>Vertex AI (ADC / service account)<br>or AI Studio API key", 1060, 330, 200, 80, BOX + RED)
p1.edge(user, ui, "HTTPS")
p1.edge(ui, rest, "REST")
p1.edge(rest, runner)
p1.edge(runner, sess, "read / write")
p1.edge(runner, agent, "run_async")
p1.edge(agent, llm, "generateContent<br>(function calling)")
p1.box(
    "<b>Deployed shape:</b> two Cloud Run services built from the same Dockerfiles. "
    "<b>streamlit</b> is public (passcode). <b>agent-api</b> is private (IAM <i>run.invoker</i> granted only to the UI's service account), "
    "so nobody can hit Gemini directly. Images go to Artifact Registry; GitHub Actions builds, tests and deploys via Workload Identity Federation (no JSON keys).",
    190, 510, 820, 80, BOX + GREY + "align=left;",
)

# ------------------------------------------------------------------ page 2
p2 = Page("2 Agent turn loop")
p2.box("<b>One conversational turn inside the agent</b>", 40, 10, 700, 30, "text;html=1;fontSize=18;align=left;")
s1 = p2.box("<b>1. User message</b><br>“send 150 to John”", 40, 60, 360, 50, BOX + GREY)
s2 = p2.box("<b>2. before_agent_callback</b><br>seed empty draft on first turn", 40, 140, 360, 50, BOX + BLUE)
s3 = p2.box("<b>3. InstructionProvider</b> build_instruction(ctx)<br>base rules + live TRANSFER STATE JSON<br>(collected · missing · pending_clarification · next_step · quote)", 40, 220, 360, 70, BOX + BLUE)
s4 = p2.box("<b>4. Gemini</b> — understands the message<br>extracts ALL mentioned fields → function call(s)", 40, 320, 360, 60, BOX + RED)
s5 = p2.box("<b>5. Tool</b> update_transfer(beneficiary=\"John\", amount=150)", 40, 410, 360, 50, BOX + PURPLE)
s6 = p2.box(
    "<b>6. state.py — deterministic rules</b> (no LLM)<br>validate vs catalog · disambiguate · cascade corrections<br>enforce limits · compute <i>missing</i> + <i>next_step</i>",
    40, 490, 360, 70, BOX + GREEN,
)
s7 = p2.box("<b>7. session.state[\"transfer\"] ← draft</b><br>recorded by ADK as a state_delta event", 40, 590, 360, 50, BOX + GREEN)
s8 = p2.box("<b>8. Gemini</b> — reads tool result (errors · notes · next_step)<br>replies: ask ONE next thing / clarify / summarize", 40, 670, 360, 60, BOX + RED)
for a, b in [(s1, s2), (s2, s3), (s3, s4), (s4, s5), (s5, s6), (s6, s7), (s7, s8)]:
    p2.edge(a, b)
p2.edge(s8, s3, "next turn: prompt is rebuilt<br>from the new state", EDGE + "exitX=1;exitY=0.5;entryX=1;entryY=0.5;dashed=1;")

p2.box("<b>Draft status (state machine)</b>", 520, 60, 400, 30, "text;html=1;fontSize=14;align=left;")
col = p2.box("<b>collecting</b><br>next_step = ask_beneficiary → country → amount → delivery_method", 520, 100, 380, 60, BOX + YELLOW)
cla = p2.box("<b>clarify</b><br>pending_clarification<br>(e.g. 2 saved “John”s)", 1040, 100, 220, 60, BOX + YELLOW)
rev = p2.box("<b>ready_for_review</b><br>all 4 fields valid → agent shows summary + quote", 520, 220, 380, 60, BOX + BLUE)
con = p2.box("<b>confirmed</b><br>confirm_transfer → FLX-reference + JSON receipt", 520, 340, 380, 60, BOX + GREEN)
can = p2.box("<b>cancelled</b><br>cancel_transfer", 1040, 340, 220, 60, BOX + GREY)
p2.edge(col, cla, "ambiguous / incomplete name")
p2.edge(cla, col, "user picks", EDGE + "exitX=0;exitY=0.8;entryX=1;entryY=0.8;")
p2.edge(col, rev, "last field filled")
p2.edge(rev, col, "user corrects a field", EDGE + "exitX=0;exitY=0.5;entryX=0;entryY=0.5;")
p2.edge(rev, con, "user says yes")
p2.edge(rev, can, "user stops")

p2.box(
    "<b>Tools</b> (thin adapters over state.py)<br>• update_transfer — record/correct any fields<br>• get_transfer_status — read-only snapshot<br>"
    "• get_corridor_info — rates, fees, methods (side questions)<br>• confirm_transfer — only after explicit yes<br>• cancel_transfer · start_new_transfer",
    520, 440, 380, 130, BOX + PURPLE + "align=left;",
)
p2.box(
    "<b>catalog.py</b> (simulated lookups)<br>6 corridors: MX GT HN SV CO DO<br>FX rates · fees · delivery methods · limits<br>5 saved recipients (2 Johns, 2 Marias)",
    960, 440, 220, 130, BOX + GREY + "align=left;",
)
p2.box(
    "<b>Correction cascade example</b><br>Maria Lopez (MX) · $100 · Mobile wallet → user: “actually Guatemala”<br>"
    "→ country=GT · saved MX recipient removed · Mobile wallet cleared (not offered in GT) · $100 kept<br>"
    "→ notes returned to the model so it explains the side effects and asks who receives in Guatemala",
    520, 600, 740, 90, BOX + GREEN + "align=left;",
)

# ------------------------------------------------------------------ page 3
p3 = Page("3 Observability and evals")
p3.box("<b>Tracing and LLM-as-a-judge with self-hosted Langfuse</b>", 40, 10, 900, 30, "text;html=1;fontSize=18;align=left;")
ag = p3.box("<b>ADK agent</b> (Cloud Run / compose)<br>OpenTelemetry spans per turn, agent, model call, tool", 40, 80, 260, 70, BOX + PURPLE)
pl = p3.box("<b>LangfuseTracingPlugin</b> (ADK plugin)<br>+ input / output / session / user<br>+ transfer_state snapshot · tool I/O", 40, 190, 260, 80, BOX + PURPLE + "align=left;")
p3.box("Langfuse v4 (GKE: Helm chart · local: docker compose)", 360, 60, 560, 400, CONTAINER + "fillColor=#f9fbff;strokeColor=#6c8ebf;")
web = p3.box("<b>langfuse-web</b><br>OTLP ingest <font face=\"Courier New\">/api/public/otel</font> · UI · public API", 390, 100, 240, 70, BOX + BLUE)
ch = p3.box("<b>ClickHouse</b><br>traces · observations · scores", 680, 100, 210, 70, BOX + GREEN)
pg = p3.box("<b>Postgres · Valkey · S3</b><br>config, queue, blobs", 680, 200, 210, 60, BOX + GREY)
wk = p3.box("<b>langfuse-worker</b><br>evaluation rule: every <i>send_money_turn</i> root observation", 390, 220, 240, 70, BOX + BLUE)
ev = p3.box("<b>Evaluators</b><br>• turn_quality (0–1)<br>• grounded_in_state (bool)<br>vars: {{input}} {{output}} {{transfer_state}}", 390, 330, 240, 100, BOX + YELLOW + "align=left;")
px = p3.box("<b>vertex-proxy</b><br>OpenAI-compatible · bearer token<br>ADC / Workload Identity (no keys)", 980, 220, 230, 80, BOX + PURPLE)
gm = p3.box("<b>Gemini 3.5 Flash</b><br>Vertex AI (judge model)", 980, 360, 230, 60, BOX + RED)
p3.edge(ag, pl, "hooks")
p3.edge(pl, web, "OTLP/HTTP")
p3.edge(web, ch, "store")
p3.edge(web, wk, "new observation")
p3.edge(wk, ev)
p3.edge(wk, px, "judge call")
p3.edge(px, gm, "")
p3.edge(wk, ch, "scores", EDGE + "dashed=1;")
p3.box("<b>Access on GKE:</b> HTTPS Ingress + Google-managed cert (sslip.io host) · admin + read-only VIEWER login · sign-up disabled · secrets in Secret Manager",
       40, 490, 880, 50, BOX + GREY + "align=left;")

with open(out, "w") as f:
    f.write('<mxfile host="app.diagrams.net" type="device">' + p1.xml() + p2.xml() + p3.xml() + "</mxfile>\n")
print("wrote", out)
