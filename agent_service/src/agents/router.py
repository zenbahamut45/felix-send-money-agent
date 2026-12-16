from pathlib import Path

from fastapi import FastAPI
from google.adk.cli.fast_api import get_fast_api_app

from core.config import Settings
from core.telemetry import disable_http_spans

AGENTS_DIR = Path(__file__).parent


def build_agent_app(settings: Settings) -> FastAPI:
    """ADK's API server for every agent package in this directory."""
    app = get_fast_api_app(
        agents_dir=str(AGENTS_DIR),
        session_service_uri=settings.session_service_uri,
        artifact_service_uri="memory://",
        memory_service_uri="memory://",
        use_local_storage=False,
        allow_origins=settings.allow_origins,
        web=False,
    )
    disable_http_spans(app)
    return app
