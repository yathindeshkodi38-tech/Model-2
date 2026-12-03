"""Pydantic request/response schemas for TideProof API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

VerdictType = Literal["CONSISTENT", "CONTRADICTED", "NOT YET VERIFIABLE", "DISPUTED"]


class AuditFilters(BaseModel):
    verdicts: list[VerdictType] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    min_area_ha: float | None = Field(default=None, ge=0.0)
    include_overlaps_only: bool = False


class AuditPrioritizeRequest(BaseModel):
    budget_count: int = Field(..., ge=1, description="Number of field/desk audits available")
    filters: AuditFilters | None = None
