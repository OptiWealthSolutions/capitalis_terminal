"""
Asset selection, HRP weighting, feasible caps and bounded qualitative conviction tilt.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from src.pf_engine.portfolio_optimization.hrp_engine import run_hrp


def select_assets(
    ranked_candidates: list[str],
    returns: pd.DataFrame,
    n_target: int,
    keep: list[str],
    excluded: set[str],
    rho_max: float = 0.85,
) -> tuple[list[str], list[dict]]:
    """
    Holdings first (no forced sale to hit N*), then candidates by descending score,
    skipping near-duplicates (|rho| >= rho_max, e.g. GOOG/GOOGL, share classes, clone ETFs).
    """
    available = set(returns.columns)
    corr = returns.corr().abs().fillna(0.0)
    selected: list[str] = [t for t in keep if t in available and t not in excluded]
    skipped: list[dict] = []
    for t in ranked_candidates:
        if len(selected) >= n_target:
            break
        if t in selected or t not in available:
            continue
        if t in excluded:
            skipped.append({"ticker": t, "reason": "excluded"})
            continue
        if selected:
            twin = corr.loc[t, selected].idxmax()
            rho = float(corr.loc[t, twin])
            if rho >= rho_max:
                skipped.append({"ticker": t, "reason": f"near_duplicate:{twin}:{rho:.2f}"})
                continue
        selected.append(t)
    return selected, skipped


def hrp_weights(returns: pd.DataFrame) -> pd.Series:
    cols = list(returns.columns)
    if len(cols) == 1:
        return pd.Series(1.0, index=cols)
    if len(cols) == 2:
        inv_var = 1.0 / returns.var().clip(lower=1e-12)
        return inv_var / inv_var.sum()
    w = run_hrp(returns)
    w = pd.Series(w, dtype=float).reindex(cols).fillna(0.0).clip(lower=0.0)
    return w / w.sum()


def _water_fill(w: pd.Series, cap: float) -> pd.Series:
    w = w.copy()
    locked = pd.Series(False, index=w.index)
    for _ in range(len(w) + 1):
        over = (w > cap + 1e-12) & ~locked
        if not over.any():
            break
        excess = float((w[over] - cap).sum())
        w[over] = cap
        locked |= over
        free = ~locked
        base = w[free].sum()
        if base <= 0:
            break
        w[free] += excess * w[free] / base
    return w


def cap_weights(
    w: pd.Series,
    max_weight: float,
    sector_map: pd.Series | None = None,
    max_sector_weight: float | None = None,
    iterations: int = 50,
) -> tuple[pd.Series, list[str]]:
    """
    Asset and sector caps with excess redistributed proportionally.
    Caps are relaxed to the feasibility bound (1/N, 1/n_sectors) and the relaxation is reported.
    """
    notes: list[str] = []
    n = len(w)
    w = (w.clip(lower=0.0) / w.clip(lower=0.0).sum()).astype(float)
    eff_cap = max(max_weight, 1.0 / n)
    if eff_cap > max_weight + 1e-12:
        notes.append(f"asset_cap_relaxed:{max_weight:.3f}->{eff_cap:.3f}")

    sectors = None
    eff_sector_cap = None
    if sector_map is not None and max_sector_weight is not None:
        sectors = sector_map.reindex(w.index).fillna("Unknown")
        n_sectors = sectors.nunique()
        eff_sector_cap = max(max_sector_weight, 1.0 / n_sectors)
        if eff_sector_cap > max_sector_weight + 1e-12:
            notes.append(f"sector_cap_relaxed:{max_sector_weight:.3f}->{eff_sector_cap:.3f}")

    for _ in range(iterations):
        w = _water_fill(w, eff_cap)
        if sectors is None:
            break
        sector_w = w.groupby(sectors).sum()
        over = sector_w[sector_w > eff_sector_cap + 1e-9]
        if over.empty:
            break
        for sec, val in over.items():
            in_sec = sectors == sec
            excess = val - eff_sector_cap
            w[in_sec] *= eff_sector_cap / val
            out_sec = ~sectors.isin(sector_w[sector_w >= eff_sector_cap - 1e-9].index)
            base = w[out_sec].sum()
            if base > 0:
                w[out_sec] += excess * w[out_sec] / base
        w /= w.sum()
    return w / w.sum(), notes


def conviction_tilt(w: pd.Series, qual_composite: pd.Series, kappa: float) -> pd.Series:
    """
    w_i <- w_i * (1 + kappa * d_i), d_i = (q_i - mean q) / max|q - mean q| in [-1, 1].
    Lines without a qualitative report get d_i = 0. Bounded: multiplier in [1-kappa, 1+kappa].
    Never a return forecast: LLM scores are not backtestable (training-data look-ahead).
    """
    kappa = float(np.clip(kappa, 0.0, 0.5))
    q = qual_composite.reindex(w.index).astype(float)
    have = q.notna()
    if kappa == 0 or have.sum() < 2:
        return w
    dev = q[have] - q[have].mean()
    span = float(dev.abs().max())
    if span <= 0:
        return w
    d = pd.Series(0.0, index=w.index)
    d[have] = dev / span
    tilted = w * (1.0 + kappa * d)
    return tilted / tilted.sum()


def max_diversification_weights(
    cov: pd.DataFrame,
    max_weight: float,
    betas: pd.Series | None = None,
    beta_max: float | None = None,
    sector_map: pd.Series | None = None,
    max_sector_weight: float | None = None,
) -> tuple[pd.Series, dict]:
    """
    Maximum Diversification Portfolio (Choueifaty & Coignard 2008) with a market-beta ceiling.

        max  DR(w) = sigma'w / sqrt(w' S w)
    <=> min  y' S y   s.t.  sigma'y = 1,  y >= 0,  then  w = y / 1'y          (convex QP)

    Asset caps, sector caps and the beta ceiling are homogeneous linear constraints in y
    (y_i <= cap * 1'y, beta'y <= beta_max * 1'y), so the problem stays convex. When the ceiling is below
    the lowest beta reachable under the caps (checked by LP), it is relaxed to that floor and reported.
    """
    from scipy.optimize import linprog, minimize

    names = list(cov.index)
    n = len(names)
    s = cov.to_numpy(dtype=float)
    sig = np.sqrt(np.clip(np.diag(s), 1e-12, None))
    cap = max(max_weight, 1.0 / n)
    info: dict = {"method": "max_diversification", "asset_cap": cap}

    groups: list[np.ndarray] = []
    sec_cap = None
    if sector_map is not None and max_sector_weight is not None:
        sec = sector_map.reindex(names).fillna("Unknown").to_numpy()
        uniq = pd.unique(sec)
        sec_cap = max(max_sector_weight, 1.0 / len(uniq))
        groups = [(sec == u).astype(float) for u in uniq]

    b = None
    if betas is not None and beta_max is not None:
        b = betas.reindex(names).fillna(betas.median() if betas.notna().any() else 1.0).to_numpy(dtype=float)
        # Lowest reachable beta under the caps (LP over the capped simplex)
        a_ub = [g for g in groups]
        b_ub = [sec_cap] * len(groups)
        lp = linprog(b, A_ub=np.array(a_ub) if a_ub else None, b_ub=np.array(b_ub) if b_ub else None,
                     A_eq=np.ones((1, n)), b_eq=[1.0], bounds=[(0.0, cap)] * n, method="highs")
        beta_floor = float(lp.fun) if lp.success else float(b.min())
        info["beta_floor"] = round(beta_floor, 4)
        if beta_floor > beta_max:
            info["beta_cap_relaxed"] = f"{beta_max:.2f}->{beta_floor + 0.01:.2f}"
            beta_max = beta_floor + 0.01
        info["beta_cap"] = round(beta_max, 4)

    cons = [{"type": "eq", "fun": lambda y: sig @ y - 1.0, "jac": lambda y: sig}]
    ones = np.ones(n)
    for i in range(n):
        e = np.zeros(n); e[i] = 1.0
        cons.append({"type": "ineq", "fun": (lambda y, e=e: cap * y.sum() - e @ y), "jac": (lambda y, e=e: cap * ones - e)})
    for g in groups:
        cons.append({"type": "ineq", "fun": (lambda y, g=g: sec_cap * y.sum() - g @ y), "jac": (lambda y, g=g: sec_cap * ones - g)})
    if b is not None:
        cons.append({"type": "ineq", "fun": lambda y: beta_max * y.sum() - b @ y, "jac": lambda y: beta_max * ones - b})

    y0 = np.full(n, 1.0 / sig.sum())
    res = minimize(lambda y: y @ s @ y, y0, jac=lambda y: 2.0 * s @ y, constraints=cons,
                   bounds=[(0.0, None)] * n, method="SLSQP", options={"maxiter": 500, "ftol": 1e-12})
    y = np.clip(res.x, 0.0, None)
    if not res.success or y.sum() <= 0:
        info["solver"] = f"failed:{res.message}"
        w = pd.Series(1.0 / sig, index=names)
        w = w / w.sum()
    else:
        info["solver"] = "ok"
        w = pd.Series(y / y.sum(), index=names)
    w[w < 1e-6] = 0.0
    w = w / w.sum()
    wv = w.to_numpy()
    info["diversification_ratio"] = round(float(sig @ wv / math.sqrt(max(wv @ s @ wv, 1e-18))), 4)
    if b is not None:
        info["beta"] = round(float(b @ wv), 4)
    return w, info
