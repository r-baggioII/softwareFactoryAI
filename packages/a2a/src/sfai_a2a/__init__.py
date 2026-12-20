"""A2A between the Orchestrator and the agents (spec §10, ADR 16)."""

import os

# The SDK's own tracing is deprecated; ours makes the client and server spans.
os.environ.setdefault("OTEL_INSTRUMENTATION_A2A_SDK_ENABLED", "false")


from sfai_a2a.client import A2AError, RemoteSkill
from sfai_a2a.server import Rejected, Skill, agent_card, build_app, serve
from sfai_a2a.settings import A2ASettings, get_settings

__all__ = [
    "A2AError",
    "A2ASettings",
    "Rejected",
    "RemoteSkill",
    "Skill",
    "agent_card",
    "build_app",
    "get_settings",
    "serve",
]
