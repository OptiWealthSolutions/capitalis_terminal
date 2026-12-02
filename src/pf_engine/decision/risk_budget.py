"""
Risk budget: Value at Risk limit, market beta, diversification and ex-ante alpha.

VaR convention (annual, loss as a positive fraction of portfolio value):
    VaR_c = z_c * sigma * sqrt(h) - mu * h          (include_drift=True, default)
    VaR_c = z_c * sigma * sqrt(h)                   (include_drift=False, conservative)
At a one-year horizon the Cornish-Fisher skew / kurtosis terms of daily returns shrink with
aggregation (skew / sqrt(252), excess kurtosis / 252), so the normal quantile is used for the limit and
a block-bootstrap historical VaR of the actual weights is reported next to it as a check.

A cash sleeve earning rf has no risk, so for a risky fraction r of a sleeve (sigma_s, mu_s):
    VaR(r) = r * (z sigma_s - mu_s) - (1 - r) * rf  <=  VaR_max
    r_max  = (VaR_max + rf) / (z sigma_s - mu_s + rf)          (drift)
    r_max  = VaR_max / (z sigma_s)                              (no drift)
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd
from scipy.stats import norm

TRADING_DAYS = 252


@dataclass
class VarBudget:
    limit: float
    confidence: float
    horizon_years: float
    include_drift: bool
    sigma_sleeve: float           # max(EWMA, long-run): conservative in calm regimes
    mu_sleeve: float
    rf: float
    risky_cap: float              # largest risky fraction compatible with the limit
    var_at_cap: float
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def z_score(confidence: float) -> float:
    return float(norm.ppf(confidence))


def parametric_var(sigma: float, mu: float, confidence: float = 0.95, horizon_years: float = 1.0,
                   include_drift: bool = True) -> float:
    var = z_score(confidence) * sigma * math.sqrt(horizon_years)
    if include_drift:
        var -= mu * horizon_years
    return float(var)


def parametric_cvar(sigma: float, mu: float, confidence: float = 0.95, horizon_years: float = 1.0,
                    include_drift: bool = True) -> float:
    """Expected shortfall beyond the VaR (normal)."""
    z = z_score(confidence)
    es = sigma * math.sqrt(horizon_years) * float(norm.pdf(z)) / (1.0 - confidence)
    if include_drift:
        es -= mu * horizon_years
    return float(es)


def var_risky_cap(limit: float, sigma_sleeve: float, mu_sleeve: float, rf: float, confidence: float = 0.95,
                  horizon_years: float = 1.0, include_drift: bool = True) -> VarBudget:
    z = z_score(confidence)
    h = horizon_years
    notes: list[str] = []
    if include_drift:
        denom = z * sigma_sleeve * math.sqrt(h) - (mu_sleeve - rf) * h
        cap = (limit + rf * h) / denom if denom > 0 else 1.0
    else:
        denom = z * sigma_sleeve * math.sqrt(h)
        cap = limit / denom if denom > 0 else 1.0
    cap = float(np.clip(cap, 0.0, 1.0))
    if cap >= 1.0:
        notes.append("var_limit_not_binding")
    var_at_cap = cap * (z * sigma_sleeve * math.sqrt(h) - (mu_sleeve * h if include_drift else 0.0)) \
        - ((1.0 - cap) * rf * h if include_drift else 0.0)
    return VarBudget(limit=limit, confidence=confidence, horizon_years=h, include_drift=include_drift,
                     sigma_sleeve=sigma_sleeve, mu_sleeve=mu_sleeve, rf=rf, risky_cap=cap,
                     var_at_cap=float(var_at_cap), notes=notes)


def bootstrap_var(daily_returns: pd.Series, confidence: float = 0.95, horizon_days: int = TRADING_DAYS,
                  block: int = 21, n_paths: int = 4000, seed: int = 11) -> dict[str, float]:
    """
    Historical VaR / CVaR of horizon returns built from stationary blocks of the observed daily
    log returns (keeps volatility clustering). Loss as a positive fraction.
    """
    r = daily_returns.dropna().to_numpy(dtype=float)
    if len(r) < 2 * block:
        return {"var": float("nan"), "cvar": float("nan")}
    rng = np.random.default_rng(seed)
    n_blocks = int(math.ceil(horizon_days / block))
    starts = rng.integers(0, len(r) - block, size=(n_paths, n_blocks))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(n_paths, -1)[:, :horizon_days]
    horizon = np.expm1(r[idx].sum(axis=1))
    q = np.quantile(horizon, 1.0 - confidence)
    return {"var": float(-q), "cvar": float(-horizon[horizon <= q].mean())}


def asset_betas(returns: pd.DataFrame, benchmark: pd.Series, freq: str = "W-WED") -> pd.Series:
    """
    OLS beta of each asset on the benchmark from weekly returns (weekly sampling absorbs the time-zone
    asynchronicity between European closes and a US-listed global benchmark).
    """
    px = np.exp(returns.cumsum())
    bx = np.exp(benchmark.reindex(returns.index).fillna(0.0).cumsum())
    wr = px.resample(freq).last().pct_change().iloc[1:]
    wb = bx.resample(freq).last().pct_change().iloc[1:]
    wb = wb.reindex(wr.index)
    x = wb - wb.mean()
    var = float((x ** 2).sum())
    if var <= 0:
        return pd.Series(np.nan, index=returns.columns)
    return (wr.sub(wr.mean()).mul(x, axis=0).sum() / var).rename("beta")


def jensen_alpha(portfolio: pd.Series, benchmark: pd.Series, rf_annual: float = 0.0,
                 freq: str = "W-WED") -> dict[str, float]:
    """Annualized Jensen alpha and beta of a daily log-return series vs the benchmark (weekly OLS, HAC t)."""
    from src.pf_engine.factor_pricing.ols import ols_many

    p = np.exp(portfolio.cumsum()).resample(freq).last().pct_change().iloc[1:]
    b = np.exp(benchmark.reindex(portfolio.index).fillna(0.0).cumsum()).resample(freq).last().pct_change().iloc[1:]
    rf_w = rf_annual / 52.0
    res = ols_many((p - rf_w).to_frame("P"), (b - rf_w).to_frame("B"), min_obs=26)
    if res.params.empty:
        return {"alpha_ann": float("nan"), "alpha_t": float("nan"), "beta": float("nan"), "weeks": 0}
    return {"alpha_ann": float(res.params.loc["P", "alpha"] * 52.0), "alpha_t": float(res.tstats.loc["P", "alpha"]),
            "beta": float(res.params.loc["P", "B"]), "weeks": int(res.nobs["P"])}
