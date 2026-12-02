"""
Pydantic schemas for Portfolio endpoints.
Strict validation prevents injection through ticker symbols.
"""

import re
from typing import Optional
from pydantic import BaseModel, Field, field_validator, model_validator


TICKER_RE = re.compile(r"^[A-Z0-9.\-\^=]{1,12}$")


def _validate_ticker(v: str) -> str:
    v = v.strip().upper()
    if " " in v or "/" in v:
        v = v.replace("/", "-").replace(" ", "-")
    if not TICKER_RE.match(v):
        raise ValueError(f"Invalid ticker format: {v!r}")
    return v


class OptimizationRequest(BaseModel):
    tickers: list[str] = Field(..., min_length=2, max_length=300)
    method: str = Field(..., pattern=r"^(HRP|MeanVar|MinVol|EqualWeights|Max_Sharpe|Markowitz|Min_Vol|Risk_Parity)$")
    capital: float = Field(..., gt=0, le=1_000_000_000)
    min_weight: float = Field(default=0.01, ge=0.0, le=1.0)
    max_weight: float = Field(default=0.40, ge=0.0, le=1.0)
    risk_aversion: float = Field(default=1.0, ge=0.1, le=10.0)
    max_assets: Optional[int] = Field(default=None, ge=2, le=300)
    top_scored_pct: int = Field(default=20, ge=1, le=100)

    @field_validator("tickers", mode="before")
    @classmethod
    def validate_tickers(cls, v: list[str]) -> list[str]:
        return [_validate_ticker(t) for t in v]


class MonteCarloRequest(BaseModel):
    tickers: list[str] = Field(..., min_length=1, max_length=300)
    weights: list[float] = Field(..., min_length=1, max_length=300)
    capital: float = Field(..., gt=0)
    n_simulations: int = Field(default=1000, ge=100, le=10000)
    horizon_days: int = Field(default=252, ge=21, le=1260)

    @field_validator("tickers", mode="before")
    @classmethod
    def validate_tickers(cls, v: list[str]) -> list[str]:
        return [_validate_ticker(t) for t in v]


class PerformanceRequest(BaseModel):
    tickers: list[str] = Field(..., min_length=1, max_length=300)
    weights: list[float] = Field(..., min_length=1, max_length=300)
    capital: float = Field(..., gt=0)
    start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")

    @field_validator("tickers", mode="before")
    @classmethod
    def validate_tickers(cls, v: list[str]) -> list[str]:
        return [_validate_ticker(t) for t in v]


class SeasonalityRequest(BaseModel):
    tickers: list[str] = Field(..., min_length=1, max_length=300)
    weights: Optional[list[float]] = Field(default=None, max_length=300)
    capital: float = Field(default=20000.0, gt=0)
    damping_factor: float = Field(default=0.75, ge=0.1, le=2.0)

    @field_validator("tickers", mode="before")
    @classmethod
    def validate_tickers(cls, v: list[str]) -> list[str]:
        return [_validate_ticker(t) for t in v]


class RebalanceSimRequest(BaseModel):
    tickers: list[str] = Field(..., min_length=1, max_length=300)
    weights: list[float] = Field(..., min_length=1, max_length=300)
    capital: float = Field(default=20000.0, gt=0)
    period: str = Field(default="3y", pattern=r"^(1y|2y|3y|5y|10y)$")
    fee_bps: float = Field(default=5.0, ge=0.0, le=100.0)

    @field_validator("tickers", mode="before")
    @classmethod
    def validate_tickers(cls, v: list[str]) -> list[str]:
        return [_validate_ticker(t) for t in v]


class IdealEntryPriceRequest(BaseModel):
    tickers: list[str] = Field(..., min_length=1, max_length=300)

    @field_validator("tickers", mode="before")
    @classmethod
    def validate_tickers(cls, v: list[str]) -> list[str]:
        return [_validate_ticker(t) for t in v]


class OrnsteinUhlenbeckRequest(BaseModel):
    portfolio_id: Optional[str] = None
    positions: Optional[list[dict]] = None
    tickers: Optional[list[str]] = None
    weights: Optional[list[float]] = None
    capital: float = Field(default=20000.0, gt=0)
    horizon_days: int = Field(default=252, ge=21, le=1260)
    n_simulations: int = Field(default=1000, ge=100, le=5000)
    model_type: str = Field(default="gbm", description="Simulation model: 'gbm', 'merton_jump', or 'ou'")


class PortfolioRoadmapRequest(BaseModel):
    portfolio_id: Optional[str] = None
    positions: Optional[list[dict]] = None
    tickers: Optional[list[str]] = None
    weights: Optional[list[float]] = None
    total_capital: float = Field(default=20000.0, gt=0)
    cash_reserve_pct: float = Field(default=10.0, ge=0, le=50)


class UpdateEntryPointsRequest(BaseModel):
    portfolio_id: str
    portfolio_name: str
    positions: list[dict]


class PortfolioComparisonRequest(BaseModel):
    portfolio_ids: Optional[list[str]] = Field(default=None, description="List of portfolio names or IDs to compare")
    benchmark: str = Field(default="SPY", description="Benchmark ticker for beta and relative performance")
    horizon_days: int = Field(default=252, ge=21, le=1260)
    n_simulations: int = Field(default=500, ge=100, le=2000)


class OpportunityGridRequest(BaseModel):
    capital: float = Field(default=20000.0, gt=0)
    force_refresh: bool = Field(default=False)


class ApplyIdealPortfoliosRequest(BaseModel):
    capital: float = Field(default=20000.0, gt=0)
    selected_tier_codes: Optional[list[str]] = None


class StressTestRequest(BaseModel):
    portfolio_id: Optional[str] = None
    positions: Optional[list[dict]] = None
    tickers: Optional[list[str]] = None
    weights: Optional[list[float]] = None
    capital: float = Field(default=20000.0, gt=0)
    scenarios: Optional[list[str]] = None
    custom_macro_shock: Optional[dict] = None
    reverse_stress_target_pct: float = Field(default=-25.0, le=-1.0, ge=-90.0)



