"""
Vectorized OLS for many assets sharing the same regressors, with Newey-West (HAC) standard errors.

    y_i = a_i + X b_i + e_i      for every asset i (columns of Y)

Assets with complete data on the window are solved in one matrix product; assets with gaps are solved
on their own valid rows through the same kernel. Newey-West handles the autocorrelation and
heteroskedasticity of weekly returns; the lag follows Newey-West (1994): floor(4 (T/100)^(2/9)).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class OLSResult:
    params: pd.DataFrame      # index assets, columns ["alpha", *factors] (per period units)
    stderr: pd.DataFrame      # HAC standard errors
    tstats: pd.DataFrame
    r2: pd.Series
    adj_r2: pd.Series
    bic: pd.Series
    resid_std: pd.Series      # per period
    nobs: pd.Series


def newey_west_lags(t: int) -> int:
    return max(1, int(math.floor(4.0 * (t / 100.0) ** (2.0 / 9.0))))


def _fit(x: np.ndarray, y: np.ndarray, lags: int) -> dict[str, np.ndarray]:
    """x: (T, k) with intercept column, y: (T, n) without NaN. Returns arrays per asset."""
    t, k = x.shape
    xtx_inv = np.linalg.pinv(x.T @ x)
    beta = xtx_inv @ x.T @ y                          # (k, n)
    resid = y - x @ beta                              # (T, n)
    sse = (resid ** 2).sum(axis=0)
    sst = ((y - y.mean(axis=0)) ** 2).sum(axis=0)
    r2 = np.where(sst > 0, 1.0 - sse / sst, np.nan)
    adj = 1.0 - (1.0 - r2) * (t - 1) / max(t - k, 1)
    bic = t * np.log(np.maximum(sse, 1e-300) / t) + k * np.log(t)

    u = x[:, None, :] * resid[:, :, None]             # (T, n, k)
    s = np.einsum("tnk,tnj->nkj", u, u)
    for lag in range(1, min(lags, t - 1) + 1):
        w = 1.0 - lag / (lags + 1.0)
        g = np.einsum("tnk,tnj->nkj", u[lag:], u[:-lag])
        s += w * (g + np.transpose(g, (0, 2, 1)))
    cov = xtx_inv[None, :, :] @ s @ xtx_inv[None, :, :]
    se = np.sqrt(np.clip(np.diagonal(cov, axis1=1, axis2=2), 0.0, None))   # (n, k)
    return {
        "beta": beta.T, "se": se, "r2": r2, "adj": adj, "bic": bic,
        "resid_std": resid.std(axis=0, ddof=k), "nobs": np.full(y.shape[1], t),
    }


def ols_many(y: pd.DataFrame, x: pd.DataFrame, min_obs: int = 60, lags: int | None = None) -> OLSResult:
    """Regress every column of `y` on `x` (+ intercept). Rows of x must not contain NaN."""
    x = x.dropna()
    y = y.reindex(x.index)
    cols = ["alpha"] + list(x.columns)
    xmat = np.column_stack([np.ones(len(x)), x.to_numpy(dtype=float)])
    lag = lags if lags is not None else newey_west_lags(len(x))

    out: dict[str, dict[str, np.ndarray]] = {}
    complete = [c for c in y.columns if y[c].notna().all()]
    if complete:
        fit = _fit(xmat, y[complete].to_numpy(dtype=float), lag)
        for i, c in enumerate(complete):
            out[c] = {k: v[i] for k, v in fit.items()}
    for c in y.columns:
        if c in out:
            continue
        mask = y[c].notna().to_numpy()
        if mask.sum() < max(min_obs, xmat.shape[1] + 2):
            continue
        fit = _fit(xmat[mask], y[c].to_numpy(dtype=float)[mask][:, None], newey_west_lags(int(mask.sum())))
        out[c] = {k: v[0] for k, v in fit.items()}

    names = list(out)
    if not names:
        empty = pd.DataFrame(columns=cols, dtype=float)
        s = pd.Series(dtype=float)
        return OLSResult(empty, empty, empty, s, s, s, s, s)
    params = pd.DataFrame([out[n]["beta"] for n in names], index=names, columns=cols)
    stderr = pd.DataFrame([out[n]["se"] for n in names], index=names, columns=cols)
    return OLSResult(
        params=params,
        stderr=stderr,
        tstats=params / stderr.replace(0.0, np.nan),
        r2=pd.Series({n: float(out[n]["r2"]) for n in names}),
        adj_r2=pd.Series({n: float(out[n]["adj"]) for n in names}),
        bic=pd.Series({n: float(out[n]["bic"]) for n in names}),
        resid_std=pd.Series({n: float(out[n]["resid_std"]) for n in names}),
        nobs=pd.Series({n: int(out[n]["nobs"]) for n in names}),
    )


def vif(x: pd.DataFrame) -> pd.Series:
    """Variance inflation factor of each regressor (multicollinearity check, > 5 is a warning)."""
    x = x.dropna()
    out = {}
    for c in x.columns:
        others = x.drop(columns=c)
        xm = np.column_stack([np.ones(len(x)), others.to_numpy(dtype=float)])
        yv = x[c].to_numpy(dtype=float)
        b = np.linalg.lstsq(xm, yv, rcond=None)[0]
        r2 = 1.0 - ((yv - xm @ b) ** 2).sum() / ((yv - yv.mean()) ** 2).sum()
        out[c] = float(1.0 / max(1.0 - r2, 1e-12))
    return pd.Series(out)


def benjamini_hochberg(pvalues: pd.Series) -> pd.Series:
    """BH q-values (false discovery rate) for a family of tests."""
    p = pvalues.dropna().sort_values()
    m = len(p)
    if m == 0:
        return pd.Series(dtype=float)
    ranked = p.to_numpy() * m / np.arange(1, m + 1)
    q = np.minimum.accumulate(ranked[::-1])[::-1]
    return pd.Series(np.clip(q, 0.0, 1.0), index=p.index).reindex(pvalues.index)
