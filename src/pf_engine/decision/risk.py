"""
Covariance estimators and diversification diagnostics (annualized, base currency).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.covariance import LedoitWolf

TRADING_DAYS = 252


def ledoit_wolf_cov(returns: pd.DataFrame) -> pd.DataFrame:
    """Long-run structural covariance (shrunk). Used for N* and HRP."""
    x = returns.to_numpy(dtype=float)
    cov = LedoitWolf().fit(x).covariance_ * TRADING_DAYS
    return pd.DataFrame(cov, index=returns.columns, columns=returns.columns)


def ewma_cov(returns: pd.DataFrame, lam: float = 0.97) -> pd.DataFrame:
    """
    RiskMetrics EWMA covariance (zero-mean). lam=0.97 (~33d half-life) trades
    reactivity for lower turnover in the vol-targeting overlay.
    """
    x = returns.to_numpy(dtype=float)
    t = x.shape[0]
    w = (1.0 - lam) * lam ** np.arange(t - 1, -1, -1, dtype=float)
    w /= w.sum()
    cov = (x * w[:, None]).T @ x * TRADING_DAYS
    cov = (cov + cov.T) / 2.0
    return pd.DataFrame(cov, index=returns.columns, columns=returns.columns)


def portfolio_vol(w: np.ndarray, cov: np.ndarray) -> float:
    var = float(w @ cov @ w)
    return float(np.sqrt(max(var, 0.0)))


def risk_contributions(w: pd.Series, cov: pd.DataFrame) -> pd.Series:
    """Euler decomposition: share of portfolio variance carried by each line (sums to 1)."""
    c = cov.loc[w.index, w.index].to_numpy()
    wv = w.to_numpy()
    var = float(wv @ c @ wv)
    if var <= 0:
        return pd.Series(0.0, index=w.index)
    return pd.Series(wv * (c @ wv) / var, index=w.index)


def diversification_ratio(w: np.ndarray, cov: np.ndarray) -> float:
    """Choueifaty DR = weighted avg vol / portfolio vol. 1 = no diversification."""
    sigma_p = portfolio_vol(w, cov)
    if sigma_p <= 0:
        return 1.0
    return float(w @ np.sqrt(np.clip(np.diag(cov), 0.0, None)) / sigma_p)


def effective_number_of_bets(w: np.ndarray, cov: np.ndarray) -> float:
    """
    Meucci ENB on principal components: exp(entropy of PC risk contributions).
    20 tech names typically collapse to ~3 bets.
    """
    eigval, eigvec = np.linalg.eigh(cov)
    eigval = np.clip(eigval, 0.0, None)
    exposure = eigvec.T @ w
    contrib = exposure ** 2 * eigval
    total = contrib.sum()
    if total <= 0:
        return 1.0
    p = contrib / total
    p = p[p > 1e-12]
    return float(np.exp(-(p * np.log(p)).sum()))


def average_pairwise(cov: np.ndarray) -> tuple[float, float, float]:
    """Returns (avg variance, avg off-diagonal covariance, avg correlation)."""
    n = cov.shape[0]
    var = np.diag(cov)
    var_bar = float(var.mean())
    if n < 2:
        return var_bar, 0.0, 0.0
    off = ~np.eye(n, dtype=bool)
    cov_bar = float(cov[off].mean())
    sd = np.sqrt(np.clip(var, 1e-18, None))
    corr = cov / np.outer(sd, sd)
    return var_bar, cov_bar, float(corr[off].mean())
