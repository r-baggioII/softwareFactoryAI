"""Write the JSON Schema bundle that the TypeScript types are generated from."""

import json
import sys
from pathlib import Path

from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from sfai_schemas import (
    AgentRun,
    AgentRunSummary,
    AuditEvent,
    Classification,
    ContextPack,
    DeveloperResult,
    HumanAction,
    QAReport,
    QAResult,
    Spec,
    TestConfig,
    WorkItem,
    WorkItemCreate,
    WorkItemNote,
)

EXPORTED: tuple[type[BaseModel], ...] = (
    Spec,
    Classification,
    WorkItem,
    WorkItemCreate,
    AuditEvent,
    DeveloperResult,
    AgentRun,
    ContextPack,
    TestConfig,
    QAReport,
    QAResult,
    HumanAction,
    WorkItemNote,
    AgentRunSummary,
)


def _drop_property_titles(node: object) -> None:
    """Pydantic titles every property; left in, each becomes a noisy TypeScript alias."""
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            for prop in properties.values():
                if isinstance(prop, dict):
                    prop.pop("title", None)
        for value in node.values():
            _drop_property_titles(value)
    elif isinstance(node, list):
        for value in node:
            _drop_property_titles(value)


def bundle() -> dict[str, object]:
    _, schema = models_json_schema(
        [(model, "serialization") for model in EXPORTED], title="SfaiSchemas"
    )
    _drop_property_titles(schema)
    return schema


def main() -> None:
    target = Path(sys.argv[1])
    target.write_text(json.dumps(bundle(), indent=2) + "\n")
