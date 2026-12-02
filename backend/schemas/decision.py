"""
Pydantic V2 contracts for the decision engine API.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_TICKER = r"^[A-Za-z0-9][A-Za-z0-9.\-=^]{0,14}$"


class Mandate(BaseModel):
    """Investment policy for one portfolio. Every downstream decision derives from it."""
    model_config = ConfigDict(extra="forbid")

    target_vol: float = Field(default=0.12, gt=0.01, le=0.60, description="Annualized portfolio volatility target")
    envelope: Literal["PEA", "PEA_PME", "CTO", "AV"] = "CTO"
    base_currency: Literal["EUR", "USD", "GBP", "CHF"] = "EUR"
    cash_balance: float = Field(default=0.0, ge=0, le=1e9, description="Uninvested cash currently in the account")
    monthly_contribution: float = Field(default=0.0, ge=0, le=1e8)
    fee_per_order: float = Field(default=2.0, ge=0, le=100)
    fee_bps: float = Field(default=0.0, ge=0, le=0.02, description="Proportional fee as a fraction (0.001 = 10 bps)")
    max_fee_drag: float = Field(default=0.005, gt=0, le=0.05)
    eps_convergence: float = Field(default=0.10, gt=0.01, lt=0.5)
    max_weight: float = Field(default=0.12, gt=0.01, le=1.0)
    max_sector_weight: float = Field(default=0.30, gt=0.05, le=1.0)
    drift_abs: float = Field(default=0.05, gt=0, le=0.5)
    drift_rel: float = Field(default=0.33, gt=0, le=1.0)
    vol_band: float = Field(default=0.05, ge=0, le=0.5)
    max_tranches: int = Field(default=3, ge=1, le=6)
    tranche_vol_ref: float = Field(default=0.20, gt=0.02, le=1.0)
    time_stop_days: int = Field(default=28, ge=1, le=180)
    ladder_atr: float = Field(default=1.0, gt=0, le=5)
    allow_sells: bool = False
    allow_fractional: bool = False
    conviction_kappa: float = Field(default=0.25, ge=0, le=0.5)
    qual_veto: bool = True
    qual_max_age_days: int = Field(default=120, ge=7, le=730)
    rho_duplicate: float = Field(default=0.85, gt=0.5, le=1.0)
    max_drawdown_tolerance: float | None = Field(default=None, gt=0, le=1.0)
    candidates: list[str] = Field(default_factory=list, max_length=150)
    use_scorer_universe: bool = True
    scorer_top_k: int = Field(default=40, ge=0, le=200)
    pea_whitelist: list[str] = Field(default_factory=list, max_length=100)
    currency_overrides: dict[str, str] = Field(default_factory=dict)
    # Risk budget, beta ceiling, diversification, broker
    weighting: Literal["max_diversification", "hrp", "fixed"] = "max_diversification"
    target_weights: dict[str, float] = Field(default_factory=dict, description="weighting=fixed: ticker -> target weight")
    max_var: float = Field(default=1.0, gt=0.0, le=1.0, description="Annual VaR limit (loss fraction); 1.0 = no cap")
    var_confidence: float = Field(default=0.95, ge=0.90, le=0.995)
    var_include_drift: bool = True
    max_beta: float = Field(default=0.85, gt=0.0, le=2.0, description="Risky sleeve beta ceiling vs benchmark")
    min_diversification_ratio: float = Field(default=1.5, ge=1.0, le=5.0)
    cash_yield: float = Field(default=0.02, ge=0.0, le=0.15)
    equity_premium: float = Field(default=0.05, ge=0.0, le=0.15)
    benchmark: str = Field(default="ACWI", pattern=r"^[A-Z0-9.\-^=]{1,15}$")
    require_ibkr: bool = True
    cash_min: float = Field(default=0.0, ge=0.0, le=0.5, description="Cash reserve band, lower bound (fraction)")
    cash_max: float = Field(default=0.0, ge=0.0, le=0.5, description="Cash reserve band, upper bound; 0 disables the band")
    # Exit discipline: review trigger, ruin stop sized on a per-line loss budget
    stop_exits: bool = True
    exit_review_drawdown: float = Field(default=0.20, gt=0.02, le=0.9)
    exit_loss_budget: float = Field(default=0.03, gt=0.002, le=0.2, description="Max loss of one line, fraction of portfolio")
    exit_stop_min: float = Field(default=0.25, gt=0.02, le=0.9)
    exit_stop_max: float = Field(default=0.50, gt=0.05, le=0.95)

    @field_validator("target_weights")
    @classmethod
    def _weights(cls, v: dict[str, float]) -> dict[str, float]:
        out = {}
        for t, x in v.items():
            t = t.strip().upper()
            if not re.match(_TICKER, t):
                raise ValueError(f"invalid ticker: {t!r}")
            if not 0 <= float(x) <= 1:
                raise ValueError(f"weight out of [0, 1]: {t}")
            out[t] = float(x)
        if out and abs(sum(out.values()) - 1.0) > 0.02:
            raise ValueError("target weights must sum to 1 (+/- 2%)")
        return out

    @field_validator("candidates", "pea_whitelist")
    @classmethod
    def _tickers(cls, v: list[str]) -> list[str]:
        out = []
        for t in v:
            t = t.strip().upper()
            if not re.match(_TICKER, t):
                raise ValueError(f"invalid ticker: {t!r}")
            out.append(t)
        return list(dict.fromkeys(out))


class ActionPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    commit: bool = Field(default=False, description="Persist tranche anchors + vol target + journal entry")
    cash_override: float | None = Field(default=None, ge=0, le=1e9)
    add_contribution: bool = Field(default=False, description="Add mandate.monthly_contribution to cash")


class DiversificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tickers: list[str] = Field(..., min_length=2, max_length=200)
    eps: float = Field(default=0.10, gt=0.01, lt=0.5)
    capital: float = Field(default=20000.0, gt=0, le=1e9)
    fee_per_order: float = Field(default=2.0, ge=0, le=100)
    n_tranches: int = Field(default=3, ge=1, le=6)
    max_fee_drag: float = Field(default=0.005, gt=0, le=0.05)
    target_vol: float | None = Field(default=None, gt=0.01, le=0.6)
    base_currency: Literal["EUR", "USD", "GBP", "CHF"] = "EUR"


class AgentKeyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=2, max_length=60)
    scopes: list[Literal["read", "research:write"]] = Field(default_factory=lambda: ["read", "research:write"])


class QualRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_name: str | None = Field(default=None, max_length=200)


class PortfolioRef(BaseModel):
    ref: str
    id: str
    name: str
    kind: Literal["tracker", "saved"]
    n_positions: int
    has_mandate: bool
    mandate: dict[str, Any] | None = None
    last_committed_at: str | None = None
