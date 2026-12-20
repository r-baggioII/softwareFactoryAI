"""How a repository's tests are run and read (ADR 11)."""

from pathlib import PurePosixPath
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _check_path(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value:
        raise ValueError(f"{value!r} must be relative and inside the repository")
    if any(c.isspace() or c in "'\"$`;&|<>*?" for c in value):
        raise ValueError(f"{value!r} may not hold spaces or shell characters")
    return value


class TestConfig(BaseModel):
    """A repository's test command, the JUnit XML report it leaves, and its test files.

    Set by the platform, never by an agent: the agent could otherwise choose how it is judged.
    """

    __test__ = False  # not a pytest class
    model_config = ConfigDict(extra="forbid", frozen=True)

    command: Annotated[
        str, Field(min_length=1, description="A shell command, run from the repository root.")
    ]
    report: Annotated[
        str,
        Field(
            min_length=1,
            description="Where the command leaves a JUnit XML report, relative to the root.",
        ),
    ]
    paths: Annotated[
        list[str],
        Field(
            description=(
                "The repository's tests and their setup: files or folders, relative to the "
                "root. An agent may add files there but not change or delete the base "
                "branch's: they are restored before the tests run."
            ),
        ),
    ] = []

    @field_validator("report")
    @classmethod
    def _report_inside_the_repository(cls, value: str) -> str:
        return _check_path(value)

    @field_validator("paths")
    @classmethod
    def _paths_inside_the_repository(cls, value: list[str]) -> list[str]:
        return [_check_path(p.rstrip("/")) for p in value]


class PreviewConfig(BaseModel):
    """How to serve a branch for review and QA (ADR 14). A repository without one has no
    preview. The command runs in the repository's image, from the branch's root, and must
    listen on ``$PORT`` on every interface."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    command: Annotated[str, Field(min_length=1)]
    ready_path: Annotated[str, Field(pattern=r"^/[^\s]*$")] = "/"
