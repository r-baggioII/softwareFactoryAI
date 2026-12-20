"""Eval dataset format.

The target repo has no issue history, so tasks are synthetic: each one starts from a
real commit and ``setup`` either breaks something (a bug) or takes a feature out. The
untouched commit is the reference solution, and the hidden tests check the Spec.
"""

import json
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sfai_schemas import Complexity, Risk, Spec, TestConfig

DATASETS = Path(__file__).parents[2] / "datasets"
Sha = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class Labels(BaseModel):
    """Expected Classifier output for the change that solves the task."""

    model_config = ConfigDict(extra="forbid")

    complexity: Complexity
    risk: Risk


class SetupEdit(BaseModel):
    """Replace ``old``, which must occur exactly once in ``file``, with ``new``."""

    model_config = ConfigDict(extra="forbid")

    file: str
    old: Annotated[str, StringConstraints(min_length=1)]
    new: str


class EvalTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Annotated[str, StringConstraints(pattern=r"^[a-z]+-[0-9]{3}$")]
    kind: Literal["bug", "feature"]
    base_commit: Sha
    setup: Annotated[list[SetupEdit], Field(min_length=1)]
    relevant_files: Annotated[list[str], Field(min_length=1)]
    hidden_tests: Annotated[list[str], Field(min_length=1)]
    labels: Labels
    spec: Spec

    def hidden_test_paths(self, dataset: str) -> list[Path]:
        return [DATASETS / dataset / "tasks" / self.id / name for name in self.hidden_tests]


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str
    clone_url: str
    image: str
    # The repository's test command and JUnit report, as in its `repositories` row (ADR 11).
    tests: TestConfig


class Expected(BaseModel):
    """What validation observed when it replayed the task."""

    fail_to_pass: list[str]
    pass_to_pass: list[str]


def load_target(name: str) -> Target:
    return Target.model_validate(yaml.safe_load((DATASETS / name / "dataset.yaml").read_text()))


def load_tasks(name: str) -> list[EvalTask]:
    paths = sorted((DATASETS / name / "tasks").glob("*/task.yaml"))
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
