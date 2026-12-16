"""Create (or find) the Vertex AI Agent Engine that stores ADK sessions.

Usage: PROJECT_ID=... python deploy/setup_agent_engine.py
Prints the SESSION_SERVICE_URI to give the agent API.
"""

import os

import agentplatform

PROJECT = os.environ["PROJECT_ID"]
LOCATION = os.environ.get("AGENT_ENGINE_LOCATION", "us-central1")
DISPLAY_NAME = os.environ.get("AGENT_ENGINE_NAME", "send-money-sessions")

client = agentplatform.Client(project=PROJECT, location=LOCATION)

existing = list(client.runtimes.list(config={"filter": f'display_name="{DISPLAY_NAME}"'}))
if existing:
    name = existing[0].api_resource.name
    print(f"found   {name}")
else:
    engine = client.runtimes.create(config={"display_name": DISPLAY_NAME, "description": "ADK session store for the Send Money agent"})
    name = engine.api_resource.name
    print(f"created {name}")

print(f"SESSION_SERVICE_URI=agentengine://{name}")
