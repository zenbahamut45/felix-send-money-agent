from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from agents.router import build_agent_app
from core.config import settings
from core.logging import setup_logging
from core.telemetry import DropUpstreamTraceContext, disable_http_spans
from health.router import router as health_router

setup_logging(settings.log_level)
agent_app = build_agent_app(settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    async with agent_app.router.lifespan_context(agent_app):
        yield


app = FastAPI(title="Send Money Agent", lifespan=lifespan)
disable_http_spans(app)
app.add_middleware(DropUpstreamTraceContext)
app.include_router(health_router)
app.mount("/", agent_app)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=settings.port, log_config=None)
