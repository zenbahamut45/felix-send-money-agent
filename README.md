# Félix · Send Money Agent

A conversational agent, built on **Google ADK** with **Gemini**, that walks a user from
an open-ended *"I want to send money"* to a confirmed transfer. It collects the
recipient, the destination country, the amount and the delivery method. Along
the way it handles corrections, side questions and ambiguous recipients, and it
keeps an explicit, inspectable state on every turn.

| | |
|---|---|
| **Agent API** | FastAPI service (`agent_service/src/main.py`) mounting ADK's API server (`/run`, `/run_sse`, sessions). Dockerized |
| **Test UI** | Streamlit, styled as a mobile messaging chat: live transfer-details panel, per-turn tool trace, one-click scenarios |
| **Sessions** | Durable ADK sessions on **Vertex AI Agent Engine** (`agentengine://`), so conversations survive restarts and the API scales out |
| **Run locally** | `docker compose up --build` → http://localhost:8501 |
| **Diagram** | [`docs/architecture.drawio`](docs/architecture.drawio) (open in [draw.io](https://app.diagrams.net) or the VS Code draw.io extension) |
| **Live demo** | https://streamlit-bdjjyas7fq-uc.a.run.app (passcode shared separately) |
| **Observability** | Self-hosted **Langfuse** (local compose + GKE): every turn traced, scored by two LLM-as-a-judge evaluators. https://langfuse.35-186-225-215.sslip.io (viewer login shared separately) |

---

## 1. How the requirements are met

| Assignment asks for… | How it's done | Proven by |
|---|---|---|
| Start from an open-ended request; work out what's missing | `state.missing_fields()` + `state.next_step()` compute what's still needed, in a fixed order. The model sees this on every turn | `test_open_ended_start_asks_for_recipient_first` |
| Ask only for what's needed, and take in answers as they arrive | The model passes **only the fields mentioned** to `update_transfer`. Several fields in one message are all captured. `next_step` names exactly one thing to ask next | `test_multiple_fields_in_one_message` |
| Allow small corrections | Re-calling `update_transfer` with a new value *is* a correction. Dependent fields are re-validated (a **cascade**), and each change is logged in `corrections` | `test_country_correction_clears_incompatible_method_and_saved_recipient`, `test_amount_correction_is_logged` |
| Track the flow's internal state | A typed `TransferDraft` (Pydantic) lives in **ADK session state** (`state["transfer"]`). It persists across turns and is readable over REST | `test_state_roundtrip_through_session_dict`, the Streamlit state panel |
| Confirmation summary at the end | `confirm_transfer` returns a JSON receipt (reference, recipient, destination, delivery, full quote), and the agent also gives a natural-language summary | `test_confirm_produces_summary_and_locks_draft` |
| *Optional:* handle ambiguity ("to John") | Two saved Johns trigger a `pending_clarification` with options. A known country narrows the match. An unknown single name asks for a full name | `test_ambiguous_first_name_requires_clarification`, `test_known_country_disambiguates_recipient` |
| Stay within ADK's flow model, no custom routers | One `LlmAgent` run by ADK's `Runner`. The agent endpoints are ADK's own `get_fast_api_app`, mounted into the service. No hand-written agent routing or intent classifier | `agent_service/src/agents/router.py` |
| Simulated validation / lookups | `catalog.py`: 6 corridors, FX rates, fees, delivery methods, limits, saved recipients | — |

---

## 2. Architecture

```mermaid
flowchart LR
  U([User]) -->|HTTPS| UI[Streamlit UI :8501<br/>chat · state panel · trace]
  UI -->|REST: /apps/.../sessions, /run| API
  subgraph API[agent-api :8080 — FastAPI + mounted ADK app]
    R[ADK Runner] --> S[(SessionService<br/>state.transfer)]
    R --> A[LlmAgent send_money_agent<br/>InstructionProvider + 6 tools]
    A --> RULES[state.py rules<br/>+ catalog.py mock data]
    RULES --> S
  end
  A -->|function calling| G[Gemini 3.5 Flash<br/>Vertex AI / AI Studio]
```

The draw.io file has two pages: **(1) system architecture**, covering the local and
deployed shape, and **(2) the agent turn loop**, covering the draft state machine
and an example correction cascade.

### One turn, step by step

1. The user's message reaches ADK's `Runner` through `POST /run`.
2. On the first turn, `before_agent_callback` seeds an empty draft.
3. The **InstructionProvider** (`build_instruction`) rebuilds the system prompt
   from the base rules plus a **live JSON snapshot** of the draft: what's
   collected, what's missing, any pending clarification, `next_step` and the quote.
4. Gemini interprets the message and calls `update_transfer(...)` with every
   detail it found.
5. `state.py` applies **deterministic rules**: it validates against the catalog,
   disambiguates, cascades corrections, enforces limits, and recomputes
   `missing` and `next_step`.
6. The draft is written back to `session.state`, and ADK records the change as
   a `state_delta` event.
7. Gemini reads the tool result (`errors`, `notes`, `next_step`) and replies.
   It asks for one thing, asks for a clarification, or presents the summary.

---

## 3. Key design decisions (and why)

**1. The agent runs the conversation; its tools enforce the rules.**
The model works out what the user meant ("the one in Honduras", "make it 120",
"pesos"), decides which of its six tools to call, and writes every reply.
Everything with a correct answer lives in plain Python that only runs inside
those tools and never calls a model: validation, limits, pricing, what's
missing and a suggested next question (derived from real dependencies: the
country gates delivery methods, the amount gates the cash-pickup cap).
Three things follow from this:
- **Determinism:** the flow can't drift between runs, and the agent can't
  "forget" a field or confirm an incomplete transfer, because `confirm()` refuses.
- **Testability:** 31 unit tests cover the business logic and app wiring in
  about a second, with no API key.
- **Auditability:** for a financial product, the rules that decide what goes
  into a transfer are readable code, not prompt text.

**2. A single `LlmAgent` instead of a multi-agent tree.**
I considered a coordinator with sub-agents (one per field, or collect →
review → confirm), as well as `SequentialAgent`/`LoopAgent` pipelines. I
rejected them because users jump around: one message can set three fields,
correct a fourth and ask a side question. Splitting by field or by phase means
the agents constantly hand control back and forth, with context lost at each
handoff, and that becomes routing logic in its own right. Here, one agent with
good tools and an explicit state handles any order of input. ADK's flow model
is used as designed: the Runner drives the loop, tools mutate session state
through `ToolContext`, callbacks seed state, and the instruction is a provider.
If the product grew, say into KYC, recipient onboarding or tracking an existing
transfer, those would become **sub-agents** reached through ADK's
`transfer_to_agent`, with this agent as one of them.

**3. State goes into the prompt on every turn (InstructionProvider).**
The model doesn't have to work out "what do we have so far?" from a long chat
history. The prompt is rebuilt from `session.state` before each model call, so
the snapshot is always current. That's why side questions and corrections
don't make it lose its place.

**4. Tools return `next_step`, not just "ok".**
Every `update_transfer` call returns `applied`, `errors`, side-effect `notes`
and the `next_step`, including options and a suggestion (a saved recipient's
usual delivery method, for example). The model is told what changed and what
to do next. It doesn't have to infer either.

**5. Corrections cascade, and the agent tells the user what changed.**
Changing the country re-checks everything that depended on it. A saved
recipient tied to another country is removed. A delivery method that isn't
offered there is cleared. A local-currency amount that no longer matches is
reset. Each side effect comes back as a `note`, and the model explains it.
Every change is appended to `corrections` (old → new).

**6. Ambiguity is resolved with what's already known, and asked about otherwise.**
"John" matches two saved recipients. If the country is already known, that
narrows it to one, and the agent doesn't ask. Otherwise a
`pending_clarification` with the options blocks progress until the user picks.
An unknown single name ("Pedro") gets a request for a full name. An unknown
full name is accepted as a new recipient.

**7. The question order is recipient → country → amount → delivery method.**
Recipient comes first because a saved recipient tells us the country (one less
question) and their usual delivery method (a suggestion). Delivery method comes
last because which methods are available depends on the country, and cash
pickup has a lower limit, which depends on the amount.

**8. Confirmation needs the user's explicit agreement.**
The draft only becomes `ready_for_review` when all fields are valid. The
instruction requires a summary followed by an explicit "yes" before
`confirm_transfer`, and the tool refuses an incomplete draft regardless. After
confirmation the draft is locked; any new details start a fresh transfer.

**9. The agent's REST layer is ADK's own.**
`src/main.py` sets up logging and a FastAPI app, includes each feature's
router (`health/`) and mounts ADK's `get_fast_api_app` (built in
`agents/router.py`) for session CRUD, `/run` and `/run_sse`, all running
through the same Runner. Writing my own agent routes would have duplicated it
and moved away from ADK's patterns. The UI reads agent state straight from
`GET /apps/send_money/users/{user}/sessions/{id}`.

### Alternatives I'd discuss

| Option | Why not here |
|---|---|
| Sub-agent per field, or per phase (collect / review / confirm) | Constant handoffs, and context gets lost when users jump between topics |
| `SequentialAgent` / `LoopAgent` / workflow graph | A fixed order fights free-form input, and it needs exit conditions for every loop |
| `output_schema` to extract all fields each turn | Re-extracting the full state every turn loses corrections and can't use tools in the same call |
| ADK tool confirmation (`require_confirmation`) for `confirm_transfer` | A good fit in production. Here a conversational "yes" keeps the demo client simple, and the tool's own guard plus the instruction enforce it |

---

## 4. The state model

**State is a typed draft in the ADK session. Only tools can change it, every
change is recorded as a session event, and the model sees a fresh snapshot of
it on every turn.**

| | |
|---|---|
| **Stored** | `TransferDraft` (Pydantic) under `session.state["transfer"]`. `missing`, `next_step` and the quote are derived on read, never stored |
| **Written** | Only by the tools, through `ToolContext.state`; each write becomes a `state_delta` event |
| **Read** | By Gemini in every prompt (InstructionProvider), by the UI over REST, by Langfuse on every trace |
| **Kept** | **Vertex AI Agent Engine Sessions** (ADK's `VertexAiSessionService`, `SESSION_SERVICE_URI=agentengine://…`). Sessions survive restarts and redeploys, and any Cloud Run instance can serve any conversation. Local runs default to `memory://` |

`session.state["transfer"]` after "send 150 to John" → "the one in Honduras" →
"actually make it 120" → "cash pickup":

```json
{
  "beneficiary": {"full_name": "John Rivera", "id": "ben_002", "country": "HN", "preferred_method": "cash_pickup"},
  "country": "HN",
  "amount": 120.0,
  "amount_currency": "USD",
  "delivery_method": "cash_pickup",
  "pending_clarification": null,
  "status": "ready_for_review",
  "corrections": [{"field": "amount", "old": "150.00 USD", "new": "120.00 USD"}],
  "confirmation": null
}
```

What `update_transfer` returned at each step of that flow (from an actual run):

```text
"send 150 to John"      applied=[amount]               next_step=clarify (2 saved Johns)
"the one in Honduras"   applied=[beneficiary, country] note="Country set to Honduras from the saved recipient."
                                                       next_step=ask_delivery_method options=[Bank deposit, Cash pickup] suggestion=Cash pickup
"actually make it 120"  applied=[amount]               (logged as a correction)
"cash pickup"           applied=[delivery_method]      next_step=review_and_confirm
quote: $120.00 + $3.99 fee = $123.99 → 2,994.00 HNL @ 24.95
confirm_transfer  →  {"reference": "FLX-B943802A", "status": "submitted", ...}
```

---

## 5. Running it locally

**Prerequisites:** Docker Desktop and Gemini access, either through a GCP
project with Vertex AI enabled or through an [AI Studio API key](https://aistudio.google.com/apikey).

```bash
cp .env.example .env      # pick Vertex AI or API key; set the project
gcloud auth application-default login   # only for the Vertex AI option
./observability/init_env.sh             # adds Langfuse secrets + COMPOSE_FILE to .env
docker compose up --build               # agent, UI, Langfuse (6 containers), judge proxy
python observability/setup_langfuse.py  # once: judge connection, evaluators, rule
```

- UI: http://localhost:8501. Pick a scenario in the sidebar or type a message.
- API: http://localhost:8080 (`/health`, `/list-apps`)
- Langfuse: http://localhost:3000. Log in with `LANGFUSE_ADMIN_EMAIL` /
  `LANGFUSE_ADMIN_PASSWORD` from `.env`. The UI sidebar links to the current
  conversation's session.

Skipping `init_env.sh` (no `COMPOSE_FILE` in `.env`) runs only the agent and
the UI, with tracing off.

If you use an API key instead of Vertex AI, the ADC mount is unused. You can
point `ADC_PATH` at any existing file, or remove the volume.

### Without Docker

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r agent_service/requirements-dev.txt -r streamlit_app/requirements.txt
set -a; source .env; set +a
python agent_service/src/main.py                             # :8080
(cd streamlit_app && streamlit run app.py)                   # :8501
# or ADK's built-in dev UI:  adk web agent_service/src/agents
```

### Tests

```bash
cd agent_service
pytest                          # 31 deterministic tests, no API key needed
RUN_LIVE_TESTS=1 pytest -s      # + 3 multi-turn conversations against Gemini
```

The live tests assert on **session state**, not on the model's wording: for
example, after "To John" → "The one in Honduras" → "150" → "Actually make it
120" → "Cash pickup" → "Yes", the draft must be `confirmed` for John Rivera at
120 USD by cash pickup.

### Calling the API directly

```bash
SID=$(curl -s -X POST localhost:8080/apps/send_money/users/me/sessions \
        -H 'content-type: application/json' -d '{}' | jq -r .id)

curl -s localhost:8080/run -H 'content-type: application/json' -d "{
  \"appName\": \"send_money\", \"userId\": \"me\", \"sessionId\": \"$SID\",
  \"newMessage\": {\"role\": \"user\", \"parts\": [{\"text\": \"I want to send money to John\"}]}
}" | jq '.[-1].content.parts[0].text'

curl -s localhost:8080/apps/send_money/users/me/sessions/$SID | jq .state.transfer
```

---

## 6. Project layout

```
agent_service/
  src/
    main.py                    # logging, FastAPI app, routers, ADK mount, uvicorn
    core/
      config.py                # settings from env
      logging.py               # log format and levels
      telemetry.py             # drop upstream trace context, no HTTP spans
    health/router.py           # GET /health
    agents/
      router.py                # ADK get_fast_api_app (sessions, /run, /run_sse)
      send_money/
        agent.py               # root_agent: LlmAgent + callback + tools
        prompts.py             # base instruction + InstructionProvider (live state)
        tools.py               # ADK function tools (thin adapters)
        state.py               # TransferDraft model + deterministic rules
        catalog.py             # mock corridors, FX, fees, methods, recipients
        tracing.py             # ADK plugin: enrich OTel spans for Langfuse
  tests/                       # unit tests + live conversation tests
  Dockerfile
streamlit_app/
  app.py                       # chat + state panel + trace + scenarios
  api_client.py                # minimal ADK REST client (ID-token aware)
  Dockerfile
observability/
  docker-compose.langfuse.yaml # self-hosted Langfuse v4 + judge proxy (local)
  init_env.sh                  # generates Langfuse secrets into .env
  setup_langfuse.py            # LLM connection, evaluators, evaluation rule
  vertex_proxy/                # keyless OpenAI-compatible proxy → Vertex Gemini
deploy/
  setup_gcp.sh                 # Cloud Run + CI/CD bootstrap (WIF, SAs, registry)
  setup_agent_engine.py        # sessions-only Vertex AI Agent Engine (prints SESSION_SERVICE_URI)
  gke/                         # Langfuse on GKE: cluster, Helm values, manifests
docs/architecture.drawio
docker-compose.yaml
.env.example
```

---

## 7. Mock data

| Country | Currency | Rate (per USD) | Fee | Delivery methods |
|---|---|---|---|---|
| Mexico | MXN | 18.45 | $2.99 | Bank deposit, Cash pickup, Mobile wallet |
| Guatemala | GTQ | 7.72 | $3.99 | Bank deposit, Cash pickup |
| Honduras | HNL | 24.95 | $3.99 | Bank deposit, Cash pickup |
| El Salvador | USD | 1.00 | $3.49 | Bank deposit, Cash pickup |
| Colombia | COP | 4,012.50 | $4.49 | Bank deposit, Mobile wallet |
| Dominican Republic | DOP | 60.10 | $3.99 | Bank deposit, Cash pickup |

Limits: $1–$2,999 per transfer; cash pickup up to $1,500.
Saved recipients: John Martinez (MX), John Rivera (HN), Maria Lopez (MX),
María Fernanda Ruiz (CO), Carlos Mendoza (GT).

---

## 8. Deployment (GCP Cloud Run + GitHub Actions)

```mermaid
flowchart LR
  GH[push to main] --> T[Unit tests]
  T --> B[Build 2 images → Artifact Registry]
  B --> D1[Deploy agent-api<br/>private, up to 3 instances]
  D1 --> I[Grant UI SA run.invoker on agent-api]
  I --> D2[Deploy streamlit<br/>public + passcode]
  D2 --> S[Smoke test: UI 200, anonymous API 403]
```

| Piece | How |
|---|---|
| **Auth from GitHub** | Workload Identity Federation. GitHub's OIDC token is exchanged for the `github-deployer` SA. The provider only trusts this repo (`attribute-condition`), and **no JSON keys exist**. |
| **agent-api** | Cloud Run, `--no-allow-unauthenticated`, up to 3 instances. Runs as `agent-api` SA with only `roles/aiplatform.user` (Gemini and Agent Engine Sessions on Vertex AI). |
| **Sessions** | A sessions-only Vertex AI Agent Engine in `us-central1`, created once by `deploy/setup_agent_engine.py`; its resource name is `SESSION_SERVICE_URI` in the workflow. |
| **streamlit** | Cloud Run, public, `--session-affinity` for Streamlit's websocket. Runs as `streamlit-ui` SA, which holds `run.invoker` on agent-api and nothing else. Calls the API with a Google **ID token** minted from the metadata server. |
| **Passcode** | Secret Manager `app-passcode`, mounted as `APP_PASSCODE`. Only the UI SA can read it. |
| **Least privilege** | Three service accounts, one job each. The deployer can deploy and push images but can't read the secret. |
| **Smoke test** | After deploy, CI checks that the UI is healthy **and** that an anonymous call to the API is rejected (403). |

**Reproducing it in another project:**

```bash
PROJECT_ID=<your-project> GITHUB_REPO=<owner/repo> ./deploy/setup_gcp.sh   # idempotent
PROJECT_ID=<your-project> python deploy/setup_agent_engine.py                # prints SESSION_SERVICE_URI
# put the printed WIF_PROVIDER / DEPLOY_SA / SESSION_SERVICE_URI into .github/workflows/ci-cd.yml, then push to main
gcloud secrets versions access latest --secret app-passcode --project <your-project>
```

The live Gemini tests can also run in CI: **Actions → CI/CD → Run workflow → live_tests**.

## 9. Observability and evaluation (Langfuse)

```mermaid
flowchart LR
  A[ADK agent<br/>+ tracing plugin] -->|OTLP/HTTP spans| LW[Langfuse web]
  LW --> CH[(ClickHouse)]
  LW --> Q[[Redis queue]]
  Q --> W[Langfuse worker<br/>evaluation rule]
  W -->|OpenAI-compatible| P[vertex-proxy]
  P -->|ADC / Workload Identity| G[Gemini on Vertex AI]
  W -->|scores| CH
```

**Tracing: ADK-native, no SDK.** ADK already emits OpenTelemetry spans (one per
turn, agent, model call and tool) and exports them over OTLP when
`OTEL_EXPORTER_OTLP_TRACES_*` is set. Langfuse ingests OTLP directly. A small
**ADK plugin** ([`tracing.py`](agent_service/src/agents/send_money/tracing.py)) adds
what an observability tool needs, using ADK's own hook points:

| Hook | Adds to the span |
|---|---|
| `before_run_callback` | the user message (input), session id and user id, trace name `send_money_turn` |
| `on_event_callback` / `after_run_callback` | the final reply (output) and a **transfer-state snapshot** (metadata) |
| `before_agent_callback` / `after_agent_callback` | the same input/output on the `invoke_agent` span |
| `after_tool_callback` | tool arguments and result |
| span processor | session and user id on every child span |

Every model call's prompt and response (including the function calls Gemini
chose) are recorded **on its own span** through ADK's GenAI semantic
conventions (`OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental`,
`OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=SPAN_ONLY`). The default
`true` routes content to log events instead, which leaves Langfuse's
generations empty. So one turn reads as a single connected chain:

```
send_money_turn  in: "Send 100 dollars to John"            out: "I found more than one John…"
└─ invoke_agent  (same in/out)
   ├─ generate_content  out: update_transfer(amount=100, beneficiary="John")
   ├─ update_transfer   in: {amount, beneficiary}  out: {applied, notes: "Recipient is ambiguous…", next_step}
   └─ generate_content  out: "I found more than one John…"
```

FastAPI's own HTTP spans are switched off, so each trace is exactly one agent
turn, and all of a conversation's turns group under one Langfuse **session**.
The judge's own LLM calls are separate traces by Langfuse's design (environment
`langfuse-llm-as-a-judge`). Their scores attach to the turn, and each score
links to its judge trace.

> **Production gotcha (found and fixed):** traces worked locally but none
> arrived from Cloud Run, with no errors anywhere. Cloud Run's front end adds a
> `traceparent` header that is usually *unsampled*, and OpenTelemetry's default
> parent-based sampler then drops every span of the request. I reproduced it
> locally by sending the same header. The API now strips upstream trace context
> (`DropUpstreamTraceContext` in `core/telemetry.py`, with a unit test), so every turn is
> its own trace.
Local traces are tagged `environment=local`; Cloud Run traces are tagged
`environment=production`.

**Evaluation: LLM-as-a-judge, running inside Langfuse.**
[`setup_langfuse.py`](observability/setup_langfuse.py) creates everything through
Langfuse's public API, and is safe to rerun:

| Evaluator | Type | Judges |
|---|---|---|
| `turn_quality` | 0–1 | acted on everything the user said, asked for at most one missing detail (matching `next_step`), handled clarifications and side questions, stayed concise |
| `grounded_in_state` | true/false | every name, amount, fee, rate and status in the reply matches the transfer state; never claims "sent" unless `status == confirmed` |

An **evaluation rule** runs both evaluators on the root observation of every
`send_money_turn` trace. It maps `{{input}}`, `{{output}}` and
`{{transfer_state}}` from the span the plugin enriched. The judge sees the same
ground truth the agent's tools produced, so it checks for hallucinations
against real state rather than guessing.

> **It caught a real bug on its first run:** a confirmation reply quoted
> reference `FLX-…`, but the state snapshot didn't include the receipt, so
> `grounded_in_state` correctly returned `false`. The snapshot now carries
> `confirmation`, a unit test covers it, and the turn scores `true`.

**Keyless judge model.** Langfuse's Vertex AI connection only accepts a
service-account JSON key. Instead, the judge talks to
[`vertex_proxy`](observability/vertex_proxy/app.py), a 60-line OpenAI-compatible
proxy that calls Vertex AI's OpenAI-compatible endpoint with Application Default
Credentials. Locally those are your gcloud ADC; on GKE, Workload Identity as
`langfuse-judge` (`roles/aiplatform.user` only). It requires a shared bearer
token, so it isn't an open relay to the Vertex quota.

### Langfuse on GKE

| Piece | How |
|---|---|
| Cluster | Zonal Standard, 1 × e2-standard-4, Workload Identity, least-privilege node SA (`deploy/gke/setup_cluster.sh`) |
| Langfuse | Official Helm chart (`langfuse/langfuse` 2.4.x, Langfuse v4) with bundled Postgres, Valkey and SeaweedFS (S3) |
| ClickHouse | Single-pod StatefulSet ([`clickhouse.yaml`](deploy/gke/clickhouse.yaml)). The chart's bundled ClickHouse needs the alpha ClickHouse operator plus a Keeper cluster, which is too heavy for one node |
| HTTPS | GCE Ingress on a reserved static IP, Google-managed certificate for `langfuse.<ip>.sslip.io`, HTTP→HTTPS redirect |
| Secrets | Generated once into Secret Manager (`langfuse-gke-bootstrap`), copied into a Kubernetes Secret, never in git |
| Access | Admin (owner) plus a shared **read-only VIEWER** account; public sign-up disabled after bootstrap |
| Cloud Run → Langfuse | OTLP endpoint in the workflow; auth header from Secret Manager (`langfuse-otlp-headers`); `--no-cpu-throttling` so spans flush after the response |

```bash
PROJECT_ID=<project> ./deploy/gke/setup_cluster.sh     # cluster, IP, judge SA (once)
PROJECT_ID=<project> ./deploy/gke/deploy_langfuse.sh   # Helm, proxy, viewer, evaluators (idempotent)
```

## 10. Limitations and what I'd do next

- **Session retention.** Agent Engine keeps sessions until deleted; production
  would set a TTL and per-user session listing/cleanup. Memory Bank (same
  engine, `agentengine://` memory service) could remember recipients across
  conversations.
- **Mock data only.** `catalog.py` is the seam where real pricing, compliance
  and contacts services would plug in.
- **Offline evals.** Langfuse scores live traffic. Next, run the same judges
  over a Langfuse **dataset** of scripted conversations in CI (Langfuse
  experiments), so a prompt change is gated on scores before it ships.
- **Langfuse on one node.** Fine for a demo. For production, use managed
  Postgres (Cloud SQL), Memorystore, GCS instead of SeaweedFS, and replicated
  ClickHouse.
- **Production hardening.** Use ADK tool confirmation for `confirm_transfer`,
  add per-user rate limits, keep PII out of logs, and handle Spanish-first
  conversations explicitly.
