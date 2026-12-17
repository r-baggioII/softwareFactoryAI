"""Eval dataset format: one YAML file per task, built from a real closed issue."""

import json
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sfai_schemas import Complexity, Risk, Spec

DATASETS = Path(__file__).parents[2] / "datasets"
Sha = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class Labels(BaseModel):
    """Expected Classifier output. ``complexity`` describes the real fix."""

    model_config = ConfigDict(extra="forbid")

    complexity: Complexity
    risk: Risk


class HiddenTests(BaseModel):
    """Tests from the real fix. They are never shown to an agent."""

    model_config = ConfigDict(extra="forbid")

    runner: Literal["jest", "vitest"]
    files: Annotated[list[str], Field(min_length=1)]
    fixtures: list[str] = []


class EvalTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    issue: int
    pull_request: int
    base_commit: Sha
    fix_commit: Sha
    package: str
    relevant_files: Annotated[list[str], Field(min_length=1)]
    hidden_tests: HiddenTests
    labels: Labels
    spec: Spec


class Expected(BaseModel):
    """What validation observed when it replayed the task."""

    fail_to_pass: list[str]
    pass_to_pass: list[str]


def load_tasks(name: str) -> list[EvalTask]:
    paths = sorted((DATASETS / name).glob("*.yaml"))
    return [EvalTask.model_validate(yaml.safe_load(path.read_text())) for path in paths]


def expected_path(name: str) -> Path:
    return DATASETS / name / "expected.json"


def load_expected(name: str) -> dict[str, Expected]:
    path = expected_path(name)
    if not path.exists():
        return {}
    return {k: Expected.model_validate(v) for k, v in json.loads(path.read_text()).items()}


def save_expected(name: str, expected: dict[str, Expected]) -> None:
    content = {k: v.model_dump() for k, v in sorted(expected.items())}
    expected_path(name).write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n")
