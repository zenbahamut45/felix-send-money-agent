"""Keyless OpenAI-compatible proxy to Gemini on Vertex AI.

Langfuse's LLM-as-a-judge needs an "LLM connection". Its native Vertex AI
option only accepts a service-account JSON key. Instead, Langfuse talks to
this proxy as an OpenAI-compatible provider, and the proxy authenticates to
Vertex with Application Default Credentials: a mounted gcloud ADC file
locally, Workload Identity on GKE. No long-lived keys exist anywhere.

Vertex exposes an OpenAI-compatible Chat Completions endpoint, so the proxy
only swaps auth and the model prefix; request and response bodies pass through.
"""

from __future__ import annotations

import os

import google.auth
import google.auth.transport.requests
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

PROJECT = os.environ["GOOGLE_CLOUD_PROJECT"]
LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "global")
MODELS = [m.strip() for m in os.getenv("PROXY_MODELS", "gemini-3.5-flash").split(",") if m.strip()]
# Shared token so the proxy isn't an open relay to your Vertex quota.
PROXY_TOKEN = os.getenv("PROXY_TOKEN", "")

HOST = "aiplatform.googleapis.com" if LOCATION == "global" else f"{LOCATION}-aiplatform.googleapis.com"
UPSTREAM = f"https://{HOST}/v1/projects/{PROJECT}/locations/{LOCATION}/endpoints/openapi/chat/completions"

_creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
_client = httpx.AsyncClient(timeout=120)
app = FastAPI(title="vertex-openai-proxy")


def _access_token() -> str:
    if not _creds.valid:
        _creds.refresh(google.auth.transport.requests.Request())
    return _creds.token


def _check_auth(request: Request) -> None:
    if PROXY_TOKEN and request.headers.get("authorization", "") != f"Bearer {PROXY_TOKEN}":
        raise HTTPException(status_code=401, detail="invalid proxy token")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "project": PROJECT, "location": LOCATION}


@app.get("/v1/models")
async def models(request: Request) -> dict:
    _check_auth(request)
    return {"object": "list", "data": [{"id": m, "object": "model", "owned_by": "google"} for m in MODELS]}


@app.post("/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    _check_auth(request)
    body = await request.json()
    model = body.get("model", MODELS[0])
    body["model"] = model if model.startswith("google/") else f"google/{model}"
    headers = {"Authorization": f"Bearer {_access_token()}", "Content-Type": "application/json"}

    if body.get("stream"):
        upstream = await _client.send(_client.build_request("POST", UPSTREAM, json=body, headers=headers), stream=True)
        return StreamingResponse(
            upstream.aiter_raw(),
            status_code=upstream.status_code,
            media_type=upstream.headers.get("content-type", "text/event-stream"),
            background=BackgroundTask(upstream.aclose),
        )

    upstream = await _client.post(UPSTREAM, json=body, headers=headers)
    try:
        return JSONResponse(upstream.json(), status_code=upstream.status_code)
    except ValueError:
        return Response(upstream.content, status_code=upstream.status_code)
