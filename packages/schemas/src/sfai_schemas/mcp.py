"""The platform's MCP servers (spec §7.7, ADR 17): who may call which tool, and with what.

Agents reach them from their sandboxes with a per-run token, which says which run, Work
Item, tenant and repository the call is for. The servers take all of those from the token,
never from a tool's arguments, and check the table below on every list and call.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

McpAgent = Literal["developer", "qa"]  # the Voice Agent joins in M4
McpServer = Literal["workitems", "code-search", "docs"]

# Spec §7.7 and §11. QA gets no `related_work_items` and no `docs`: it judges against the
# Spec, and nothing written by the Developer reaches it (no tool reads notes back).
MCP_TOOLS: dict[McpAgent, dict[McpServer, frozenset[str]]] = {
    "developer": {
        "workitems": frozenset({"get_spec", "append_note", "related_work_items"}),
        "code-search": frozenset({"semantic_search", "find_symbol", "read_file"}),
        "docs": frozenset({"search_docs", "get_doc"}),
    },
    "qa": {
        "workitems": frozenset({"get_spec", "append_note"}),
        "code-search": frozenset({"semantic_search", "find_symbol", "read_file"}),
    },
}


def allowed(agent: str, server: str, tool: str) -> bool:
    return tool in MCP_TOOLS.get(agent, {}).get(server, frozenset())  # type: ignore[call-overload]


class RunClaims(BaseModel):
    """What a per-run MCP token says. Signed by the runner; the sandbox only carries it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID  # the `agent_runs` row: the token dies when the run is recorded finished
    workitem_id: UUID
    tenant_id: UUID
    repo: str
    agent: McpAgent


class WorkItemNote(BaseModel):
    """A note an agent left on a Work Item for the people who follow it."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    author: str  # e.g. "agent:developer"
    text: str = Field(max_length=4000)
    created_at: datetime
