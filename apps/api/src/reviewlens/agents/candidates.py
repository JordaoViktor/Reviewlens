from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=500)
    start_line: int = Field(ge=1, le=1_000_000)
    end_line: int = Field(ge=1, le=1_000_000)
    side: Literal["LEFT", "RIGHT"] = "RIGHT"
    category: Literal["security", "reliability", "performance", "quality", "testing", "secrets", "style"]
    severity: Literal["critical", "high", "medium", "low", "info"]
    rule_id: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=240)
    message: str = Field(min_length=1, max_length=2000)
    evidence: str = Field(min_length=1, max_length=2000)
    suggestion: str = Field(default="", max_length=2000)
    confidence: Literal["high", "medium", "low"] = "low"


class CandidateBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: list[Candidate] = Field(default_factory=list, max_length=50)


class SummaryOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=600)


class ProviderHealth(BaseModel):
    ok: bool
    provider: str
    model: str = ""
    detail: str = ""
