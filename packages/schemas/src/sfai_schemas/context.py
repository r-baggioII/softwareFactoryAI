"""The Expander's output: the code an executor should read first (spec §7.5)."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class ContextSnippet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_line: Annotated[int, Field(ge=1)]
    end_line: Annotated[int, Field(ge=1)]
    symbol: str | None = None
    text: str


class ContextFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    score: float
    # Why the file was picked, e.g. "semantic", "text: 'Vaciar papelera'", "symbol: zoomTo".
    reasons: list[str] = []
    snippets: list[ContextSnippet] = []


class ContextPack(BaseModel):
    """Files ranked by relevance, with snippets that fit a token budget."""

    model_config = ConfigDict(extra="forbid")

    files: list[ContextFile] = []
    token_estimate: Annotated[int, Field(ge=0)] = 0
    notes: list[str] = []

    @property
    def paths(self) -> list[str]:
        return [f.path for f in self.files]
