"""Classifier output: complexity picks the model tier, risk picks the autonomy."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Complexity(StrEnum):
    S = "S"
    M = "M"
    L = "L"


class Risk(StrEnum):
    low = "low"
    high = "high"


ModelTier = Literal["small", "medium", "frontier"]


class Classification(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    complexity: Complexity
    risk: Risk
    model_tier: ModelTier
    human_review_required: bool
    rationale: str
