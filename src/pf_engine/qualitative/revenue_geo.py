"""
Revenue by geography: where a company earns its revenue (not where it is headquartered).

Agents read the segment note of the latest annual report (10-K / 20-F / URD / annual report) and map the
disclosed segments onto a fixed taxonomy, so portfolio exposure is the weighted sum of company shares.
Segments that straddle buckets (e.g. "Asia-Pacific" without a split) go to the broadest matching bucket.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from .schema import TICKER_PATTERN

BUCKETS = (
    "United States", "Canada", "Latin America", "United Kingdom", "Europe ex-UK", "China & Hong Kong",
    "Taiwan", "Japan", "South Korea", "India", "Asia-Pacific other", "Middle East & Africa", "Unallocated",
)
BUCKET_REGION = {
    "United States": "Amérique du Nord", "Canada": "Amérique du Nord", "Latin America": "Amérique latine",
    "United Kingdom": "Europe", "Europe ex-UK": "Europe", "China & Hong Kong": "Asie-Pacifique",
    "Taiwan": "Asie-Pacifique", "Japan": "Asie-Pacifique", "South Korea": "Asie-Pacifique", "India": "Asie-Pacifique",
    "Asia-Pacific other": "Asie-Pacifique", "Middle East & Africa": "Moyen-Orient & Afrique", "Unallocated": "Non ventilé",
}
Bucket = Literal[BUCKETS]  # type: ignore[valid-type]


class GeoSlice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bucket: Bucket
    share: float = Field(ge=0.0, le=1.0, description="Share of total revenue, 0-1")
    disclosed_as: str = Field(default="", max_length=120, description="Segment label as written in the filing")


class RevenueGeography(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(pattern=TICKER_PATTERN)
    fiscal_year: int = Field(ge=2015, le=2100)
    period_end: date
    slices: list[GeoSlice] = Field(min_length=1, max_length=len(BUCKETS))
    source_url: HttpUrl
    source_title: str = Field(min_length=3, max_length=300)
    published: date | None = None
    notes: str = Field(default="", max_length=600, description="Mapping choices, e.g. 'Asia-Pacific not split'")
    provider: str | None = Field(default=None, max_length=60)
    model: str | None = Field(default=None, max_length=80)

    @field_validator("ticker", mode="before")
    @classmethod
    def _upper(cls, v: str) -> str:
        return str(v).strip().upper()

    @model_validator(mode="after")
    def _consistent(self) -> "RevenueGeography":
        buckets = [s.bucket for s in self.slices]
        if len(set(buckets)) != len(buckets):
            raise ValueError("each bucket at most once")
        total = sum(s.share for s in self.slices)
        if abs(total - 1.0) > 0.03:
            raise ValueError(f"shares must sum to 1 (+/- 3%), got {total:.3f}")
        if self.published and self.published > date.today():
            raise ValueError("published date in the future")
        if self.period_end > date.today():
            raise ValueError("period_end in the future")
        return self


def exposure(weights: dict[str, float], geo: dict[str, dict[str, float]]) -> tuple[pd.Series, list[str]]:
    """
    Portfolio revenue exposure by bucket: sum_i w_i * share_i,b over covered lines, renormalized to the covered
    weight. Returns (exposure by bucket, tickers without data).
    """
    w = pd.Series(weights, dtype=float)
    missing = [t for t in w.index if t not in geo]
    covered = w.drop(missing, errors="ignore")
    if covered.sum() <= 0:
        return pd.Series(dtype=float), missing
    mat = pd.DataFrame({t: geo[t] for t in covered.index}).T.reindex(columns=list(BUCKETS)).fillna(0.0)
    exp = (mat.mul(covered / covered.sum(), axis=0)).sum()
    return exp[exp > 0].sort_values(ascending=False), missing
