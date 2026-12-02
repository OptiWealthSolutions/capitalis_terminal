"""
Qualitative report contract (Pydantic V2). Single source of truth for:
API ingestion, MCP tool input, Gemini structured output, DB payload.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

TICKER_PATTERN = r"^[A-Z0-9][A-Z0-9.\-=^]{0,14}$"

PILLAR_NAMES = ("moat", "management", "business_quality", "competitive_position", "governance_risk")

PILLAR_RUBRIC: dict[str, str] = {
    "moat": "Durability of competitive advantage (network effects, switching costs, cost advantage, "
            "intangibles, efficient scale). 5 = wide and widening, 0 = none.",
    "management": "Capital allocation track record (ROIC vs WACC, buybacks at sane prices, M&A discipline), "
                  "insider alignment, guidance credibility. 5 = exemplary.",
    "business_quality": "Pricing power, recurring revenue share, customer/supplier concentration, cyclicality. "
                        "5 = high pricing power, diversified, recurring.",
    "competitive_position": "Market share trend and disruption risk over 3-5 years. 5 = gaining share, "
                            "low disruption threat.",
    "governance_risk": "Governance, accounting quality, litigation, regulatory and ESG controversy exposure. "
                       "5 = clean, 0 = severe unresolved issues.",
}


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: str = Field(min_length=8, max_length=600)
    source_url: HttpUrl
    source_title: str | None = Field(default=None, max_length=300)
    published: date | None = None


class Pillar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["assessed", "unknown"]
    score: int | None = Field(default=None, ge=0, le=5)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    summary: str = Field(default="", max_length=800)
    evidence: list[Evidence] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _coherent(self) -> "Pillar":
        if self.status == "assessed":
            if self.score is None:
                raise ValueError("assessed pillar requires a score")
            if not self.evidence:
                raise ValueError("assessed pillar requires at least one evidence item")
        else:
            self.score = None
            self.confidence = 0.0
        return self


class Pillars(BaseModel):
    model_config = ConfigDict(extra="forbid")

    moat: Pillar
    management: Pillar
    business_quality: Pillar
    competitive_position: Pillar
    governance_risk: Pillar


class RedFlag(BaseModel):
    model_config = ConfigDict(extra="forbid")

    severity: Literal["low", "medium", "high"]
    category: Literal["accounting", "governance", "legal_regulatory", "financing", "business", "esg", "other"]
    evidence: Evidence


class QualReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(pattern=TICKER_PATTERN)
    company_name: str | None = Field(default=None, max_length=200)
    as_of: date
    pillars: Pillars
    red_flags: list[RedFlag] = Field(default_factory=list, max_length=15)
    catalysts: list[str] = Field(default_factory=list, max_length=8)
    thesis: str = Field(min_length=20, max_length=600)
    kill_criteria: list[str] = Field(min_length=2, max_length=6)
    provider: str | None = Field(default=None, max_length=60)
    model: str | None = Field(default=None, max_length=80)

    @field_validator("ticker", mode="before")
    @classmethod
    def _upper(cls, v: str) -> str:
        return str(v).strip().upper()


# ---------------------------------------------------------------------------
# Draft contract for server-side structuring: evidence references a source id
# from the grounding metadata instead of a free URL -> fabricated URLs impossible.
# ---------------------------------------------------------------------------

class DraftEvidence(BaseModel):
    claim: str
    source_id: str = Field(description="Id of a source from the numbered list, e.g. S3")
    published: date | None = None


class DraftPillar(BaseModel):
    status: Literal["assessed", "unknown"]
    score: int | None = Field(default=None, ge=0, le=5)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    summary: str = ""
    evidence: list[DraftEvidence] = Field(default_factory=list)


class DraftPillars(BaseModel):
    moat: DraftPillar
    management: DraftPillar
    business_quality: DraftPillar
    competitive_position: DraftPillar
    governance_risk: DraftPillar


class DraftRedFlag(BaseModel):
    severity: Literal["low", "medium", "high"]
    category: Literal["accounting", "governance", "legal_regulatory", "financing", "business", "esg", "other"]
    evidence: DraftEvidence


class DraftReport(BaseModel):
    company_name: str | None = None
    pillars: DraftPillars
    red_flags: list[DraftRedFlag] = Field(default_factory=list)
    catalysts: list[str] = Field(default_factory=list)
    thesis: str
    kill_criteria: list[str] = Field(default_factory=list)
