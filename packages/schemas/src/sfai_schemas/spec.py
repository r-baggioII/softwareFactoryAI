"""The Spec: the client's confirmed request, and the contract for Developer and QA agents."""

from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SpecType(StrEnum):
    bug = "bug"
    change = "change"
    feature = "feature"


class AcceptanceCriterion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Annotated[str, StringConstraints(pattern=r"^AC[1-9][0-9]*$")]
    given: str | None = None
    when: str | None = None
    then: NonBlank


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: SpecType
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    description: NonBlank
    acceptance_criteria: Annotated[list[AcceptanceCriterion], Field(min_length=1)]
    out_of_scope: list[str] = []
    affected_area: str | None = None
    reproduction_steps: list[str] = []
    attachments: list[str] = []
    language: str = "en"

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        ids = [criterion.id for criterion in self.acceptance_criteria]
        if len(ids) != len(set(ids)):
            raise ValueError("acceptance criterion ids must be unique")
        if self.type is SpecType.bug and not any(s.strip() for s in self.reproduction_steps):
            raise ValueError("reproduction_steps are required for bugs")
        return self
