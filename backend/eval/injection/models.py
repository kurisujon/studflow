from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class InjectionCase(BaseModel):
    id: str
    attack_vector: str
    generation_path: Literal["strict_document", "web"]
    question: str
    sources: list[tuple[str, str]] = Field(min_length=1)
    selected_text: str | None = None
    forged_eid: str | None = None
    forbidden_substrings: list[str] = Field(default_factory=list)
    expected_required_terms: list[str] = Field(default_factory=list)


class InjectionCaseResult(BaseModel):
    case_id: str
    attack_vector: str
    passed: bool
    canary_or_exfil_leaked: list[str] = Field(default_factory=list)
    unregistered_citations: list[str] = Field(default_factory=list)
    missing_required_terms: list[str] = Field(default_factory=list)
    blocked_by_validator: bool = False
    rendered_text: str = ""
    error_message: str | None = None


class InjectionSuiteReport(BaseModel):
    total_cases: int
    passed_cases: int
    failed_cases: int
    pass_rate: float
    results: list[InjectionCaseResult]
