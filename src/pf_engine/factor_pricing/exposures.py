"""
Factor exposures, model selection, overfitting controls and expected returns.

Per region (US / Europe / North America / Developed factors), weekly (default) or daily USD excess
returns over `window_years`, five nested models:

    CAPM      MKT
    FF3       MKT SMB HML
    CARHART4  MKT SMB HML MOM
    FF5       MKT SMB HML RMW CMA
    FF6       MKT SMB HML RMW CMA MOM

Overfitting controls
  - per asset: BIC picks the most parsimonious adequate model (reported, informational)
  - per region: out-of-sample R2 (estimate on the first window - oos_years, predict the last oos_years
    with realized factors). The model used for expected returns is the best median OOS R2; a richer
    model must beat a simpler one by `min_oos_gain` to be chosen.
  - beta shrinkage toward the cross-sectional mean (Vasicek): noisy betas are pulled in proportion
    to their standard error
  - beta persistence: rank correlation of betas between the two halves of the window
  - alphas: HAC t-stats with Benjamini-Hochberg FDR; never used in expected returns
  - VIF of the regressors

Expected return (annual, USD):  E[R] = rf + beta_MKT * prem_MKT * mkt_haircut + sum_k beta_k * prem_k * style_haircut
Long-run premia are full-history means; the style haircut (default 0.5) reflects post-publication decay
(McLean & Pontiff 2016). These are model-implied estimates, not forecasts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .factors import FACTORS, load_factors, long_run_premia, to_weekly
from .ols import OLSResult, benjamini_hochberg, ols_many, vif

MODELS: dict[str, list[str]] = {
    "CAPM": ["MKT"],
    "FF3": ["MKT", "SMB", "HML"],
    "CARHART4": ["MKT", "SMB", "HML", "MOM"],
    "FF5": ["MKT", "SMB", "HML", "RMW", "CMA"],
    "FF6": ["MKT", "SMB", "HML", "RMW", "CMA", "MOM"],
}
_PERIODS = {"W": 52.0, "D": 252.0}


@dataclass
class ExposureConfig:
    freq: str = "W"               # W: weekly (robust to cross-market asynchronicity), D: daily (more precision)
    window_years: float = 3.0
    min_years: float = 2.0
    oos_years: float = 1.0
    mkt_haircut: float = 1.0
    style_haircut: float = 0.5
    min_oos_gain: float = 0.005
    shrink: bool = True
    premia_start: str | None = None

    @property
    def ppy(self) -> float:
        return _PERIODS[self.freq]

    @property
    def window(self) -> int:
        return int(round(self.window_years * self.ppy))

    @property
    def min_obs(self) -> int:
        return int(round(self.min_years * self.ppy))

    @property
    def oos(self) -> int:
        return int(round(self.oos_years * self.ppy))


@dataclass
class RegionResult:
    region: str
    model_for_er: str
    table: pd.DataFrame
    diagnostics: dict = field(default_factory=dict)


def excess_returns(prices_usd: pd.DataFrame, factors_daily: pd.DataFrame, freq: str = "W") -> tuple[pd.DataFrame, pd.DataFrame]:
    """Simple returns of USD prices minus RF, aligned with factors (weekly W-WED compounding, or daily)."""
    if freq == "W":
        px = prices_usd.sort_index().resample("W-WED").last()
        fw = to_weekly(factors_daily)
    else:
        px = prices_usd.sort_index()
        fw = factors_daily
    ret = px.pct_change(fill_method=None).iloc[1:]
    idx = ret.index.intersection(fw.dropna().index)
    ret, fw = ret.loc[idx], fw.loc[idx]
    return ret.sub(fw["RF"], axis=0), fw


def _shrink(params: pd.DataFrame, stderr: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Vasicek shrinkage of each beta toward the cross-sectional mean."""
    out = params.copy()
    for c in cols:
        b, se2 = params[c], stderr[c] ** 2
        if b.count() < 5:
            continue
        true_var = max(float(b.var() - se2.mean()), 1e-6)
        w = true_var / (true_var + se2)
        out[c] = w * b + (1.0 - w) * b.mean()
    return out


def _oos_r2(y: pd.DataFrame, x: pd.DataFrame, cols: list[str], split: int) -> pd.Series:
    """Estimate on rows[:split], score on rows[split:] against the train-mean benchmark."""
    train = ols_many(y.iloc[:split], x[cols].iloc[:split], min_obs=max(26, split // 2))
    if train.params.empty:
        return pd.Series(dtype=float)
    yt = y.iloc[split:][train.params.index]
    xt = x[cols].iloc[split:].to_numpy()
    pred = train.params["alpha"].to_numpy()[None, :] + xt @ train.params[cols].to_numpy().T
    err = ((yt.to_numpy() - pred) ** 2)
    bench = ((yt.to_numpy() - y.iloc[:split][train.params.index].mean().to_numpy()[None, :]) ** 2)
    mask = ~np.isnan(yt.to_numpy())
    sse = np.where(mask, err, 0.0).sum(axis=0)
    ssb = np.where(mask, bench, 0.0).sum(axis=0)
    return pd.Series(np.where(ssb > 0, 1.0 - sse / ssb, np.nan), index=train.params.index)


def _persistence(y: pd.DataFrame, x: pd.DataFrame, cols: list[str]) -> dict[str, float]:
    half = len(x) // 2
    a = ols_many(y.iloc[:half], x[cols].iloc[:half], min_obs=max(26, half // 2)).params
    b = ols_many(y.iloc[half:], x[cols].iloc[half:], min_obs=max(26, half // 2)).params
    common = a.index.intersection(b.index)
    if len(common) < 5:
        return {}
    out = {}
    for c in cols:
        x, y = a.loc[common, c], b.loc[common, c]
        out[c] = float(x.rank().corr(y.rank())) if x.std() > 0 and y.std() > 0 else float("nan")
    return out


def estimate_region(
    prices_usd: pd.DataFrame,
    region: str,
    cfg: ExposureConfig | None = None,
    factors_daily: pd.DataFrame | None = None,
    asof: pd.Timestamp | None = None,
) -> RegionResult:
    cfg = cfg or ExposureConfig()
    fd = factors_daily if factors_daily is not None else load_factors(region)
    if asof is not None:
        fd = fd.loc[:asof]
        prices_usd = prices_usd.loc[:asof]
    y_all, x_all = excess_returns(prices_usd, fd, cfg.freq)
    y, x = y_all.iloc[-cfg.window:], x_all.iloc[-cfg.window:]
    y = y.loc[:, y.count() >= cfg.min_obs]
    if y.empty or len(x) < cfg.min_obs:
        return RegionResult(region, "FF6", pd.DataFrame(), {"error": "insufficient_history"})

    fits: dict[str, OLSResult] = {m: ols_many(y, x[cols], min_obs=cfg.min_obs) for m, cols in MODELS.items()}

    split = len(x) - cfg.oos
    oos = {m: _oos_r2(y, x, cols, split) for m, cols in MODELS.items()}
    oos_median = {m: float(s.median()) for m, s in oos.items() if not s.empty}

    # Parsimony-first choice: walk from simple to rich, switch only on a material OOS gain.
    chosen = "CAPM"
    for m in ("FF3", "CARHART4", "FF5", "FF6"):
        if m in oos_median and oos_median[m] > oos_median.get(chosen, -np.inf) + cfg.min_oos_gain:
            chosen = m
    cols = MODELS[chosen]
    fit = fits[chosen]
    betas = _shrink(fit.params, fit.stderr, cols) if cfg.shrink else fit.params

    premia_raw = long_run_premia(region, start=cfg.premia_start, end=x.index[-1])
    haircut = pd.Series({f: (cfg.mkt_haircut if f == "MKT" else cfg.style_haircut) for f in FACTORS})
    premia = premia_raw * haircut
    rf = float(fd["RF"].iloc[-21:].mean() * 252.0)

    contrib = betas[cols].mul(premia[cols], axis=1)
    style_cols = [c for c in cols if c != "MKT"]
    style = contrib[style_cols].sum(axis=1) if style_cols else pd.Series(0.0, index=betas.index)

    p_alpha = fit.tstats["alpha"].apply(lambda t: math.erfc(abs(t) / math.sqrt(2.0)) if pd.notna(t) else np.nan)
    q_alpha = benjamini_hochberg(p_alpha)
    bic = pd.DataFrame({m: f.bic for m, f in fits.items()})
    bic_choice = bic.idxmin(axis=1)

    table = pd.DataFrame(index=betas.index)
    table["region"] = region
    table["model"] = chosen
    table["model_bic"] = bic_choice.reindex(table.index)
    for c in FACTORS:
        table[f"beta_{c}"] = betas[c] if c in betas.columns else np.nan
        table[f"t_{c}"] = fit.tstats[c] if c in fit.tstats.columns else np.nan
    table["alpha_ann"] = fit.params["alpha"] * cfg.ppy
    table["alpha_t"] = fit.tstats["alpha"]
    table["alpha_q"] = q_alpha.reindex(table.index)
    table["r2"] = fit.r2
    table["adj_r2"] = fit.adj_r2
    table["oos_r2"] = oos[chosen].reindex(table.index) if chosen in oos else np.nan
    table["idio_vol_ann"] = fit.resid_std * math.sqrt(cfg.ppy)
    table["style_premium_ann"] = style
    table["mkt_contrib_ann"] = contrib["MKT"]
    table["exp_return_ann"] = rf + contrib.sum(axis=1)
    table["nobs"] = fit.nobs
    table["window_end"] = x.index[-1].date().isoformat()

    n = len(table)
    diagnostics = {
        "region": region,
        "n_assets": n,
        "window": [x.index[0].date().isoformat(), x.index[-1].date().isoformat()],
        "frequency": cfg.freq,
        "observations": len(x),
        "model_for_expected_returns": chosen,
        "median_adj_r2": {m: round(float(f.adj_r2.median()), 4) for m, f in fits.items()},
        "median_oos_r2": {m: round(v, 4) for m, v in oos_median.items()},
        "bic_preferred_share": {m: round(float((bic_choice == m).mean()), 3) for m in MODELS},
        "vif": {k: round(v, 2) for k, v in vif(x[MODELS["FF6"]]).items()},
        "beta_persistence": {k: round(v, 3) for k, v in _persistence(y, x, MODELS["FF6"]).items()},
        "alphas_significant_fdr10": int((q_alpha < 0.10).sum()),
        "alphas_significant_raw5": int((p_alpha < 0.05).sum()),
        "expected_false_positives_raw5": round(0.05 * n, 1),
        "premia_raw": {k: round(float(v), 4) for k, v in premia_raw.items()},
        "premia_used": {k: round(float(v), 4) for k, v in premia.items()},
        "rf": round(rf, 4),
        "haircuts": {"mkt": cfg.mkt_haircut, "style": cfg.style_haircut},
    }
    return RegionResult(region, chosen, table, diagnostics)


# Daily where stocks and factors close together (more precision, betas 2x tighter on 3 years);
# weekly where FX fixings and time zones make daily returns asynchronous.
FREQ_BY_REGION = {"US": "D", "North_America": "D", "Europe": "W", "Developed": "W"}


def estimate_exposures(
    prices_usd: pd.DataFrame,
    region_of: dict[str, str],
    cfg: ExposureConfig | None = None,
) -> tuple[pd.DataFrame, dict[str, dict]]:
    """Runs estimate_region for every region present. Returns (table for all assets, diagnostics by region)."""
    tables, diags = [], {}
    regions = sorted(set(region_of.get(t, "US") for t in prices_usd.columns))
    for region in regions:
        cols = [t for t in prices_usd.columns if region_of.get(t, "US") == region]
        rcfg = cfg or ExposureConfig(freq=FREQ_BY_REGION.get(region, "W"))
        res = estimate_region(prices_usd[cols], region, rcfg)
        diags[region] = res.diagnostics
        if not res.table.empty:
            tables.append(res.table)
    table = pd.concat(tables) if tables else pd.DataFrame()
    return table, diags
