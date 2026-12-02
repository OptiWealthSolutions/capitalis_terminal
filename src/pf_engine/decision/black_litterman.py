"""
Black-Litterman (1992) expected returns: market equilibrium prior + investor views, Bayesian blend.

    Prior          Pi = delta * S * w_mkt                       (reverse optimisation of the market portfolio)
    Views          P mu = Q + e,  e ~ N(0, Omega)
    Posterior      mu = Pi + tau S P' (P tau S P' + Omega)^-1 (Q - P Pi)
                   S_post = S + tau S - tau S P' (P tau S P' + Omega)^-1 P tau S        (He-Litterman 1999)

Omega follows Idzorek (2005) in the closed form of Walters (2014): for a view held with confidence c in (0, 1],
Omega_kk = (1 - c) / c * p_k tau S p_k'. c = 1 moves the posterior onto the view, c -> 0 leaves the prior untouched.

Qualitative views (`qual_views`): one absolute view per researched line, alpha_i = kappa * (q_i - mean q) on top of
its equilibrium return, confidence = c_max * pillar confidence * pillar coverage. The qualitative composite is a judgment
score, not a backtested forecast: kappa is an explicit assumption and must be shown with its sensitivity.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def risk_aversion(cov: pd.DataFrame, w_mkt: pd.Series, excess_return: float) -> float:
    """delta such that the market portfolio earns `excess_return` over cash: delta = ERP / sigma_m^2."""
    w = w_mkt.reindex(cov.index).fillna(0.0).to_numpy(dtype=float)
    return float(excess_return / (w @ cov.to_numpy(dtype=float) @ w))


def implied_returns(cov: pd.DataFrame, w_mkt: pd.Series, delta: float) -> pd.Series:
    """Equilibrium excess returns Pi = delta S w_mkt."""
    w = w_mkt.reindex(cov.index).fillna(0.0).to_numpy(dtype=float)
    return pd.Series(delta * cov.to_numpy(dtype=float) @ w, index=cov.index)


def idzorek_omega(P: np.ndarray, cov: np.ndarray, tau: float, confidence: np.ndarray) -> np.ndarray:
    c = np.clip(np.asarray(confidence, dtype=float), 1e-6, 1.0)
    var = np.einsum("ki,ij,kj->k", P, tau * cov, P)
    return np.diag((1.0 - c) / c * var)


def posterior(pi: pd.Series, cov: pd.DataFrame, P: np.ndarray, Q: np.ndarray, omega: np.ndarray,
              tau: float) -> tuple[pd.Series, pd.DataFrame]:
    """Posterior excess returns and covariance. With no view (P empty) returns the prior and S (1 + tau)."""
    s = cov.to_numpy(dtype=float)
    p = pi.reindex(cov.index).to_numpy(dtype=float)
    ts = tau * s
    if P.size == 0:
        return pd.Series(p, index=cov.index), pd.DataFrame(s + ts, index=cov.index, columns=cov.columns)
    a = P @ ts @ P.T + omega
    k = ts @ P.T @ np.linalg.solve(a, np.eye(len(Q)))
    mu = p + k @ (np.asarray(Q, dtype=float) - P @ p)
    s_post = s + ts - k @ P @ ts
    s_post = (s_post + s_post.T) / 2.0
    return pd.Series(mu, index=cov.index), pd.DataFrame(s_post, index=cov.index, columns=cov.columns)


def qual_views(pi: pd.Series, composite: pd.Series, confidence: pd.Series, kappa: float,
               c_max: float = 0.5) -> tuple[np.ndarray, np.ndarray, np.ndarray, pd.DataFrame]:
    """
    Absolute views from qualitative composites (0-5): Q_i = Pi_i + kappa * (q_i - mean q), view confidence
    c_i = c_max * confidence_i (confidence_i in [0, 1] already includes pillar coverage). Lines without a composite get no view.
    Returns P, Q, the Idzorek confidences and a table of the views.
    """
    q = composite.reindex(pi.index).astype(float)
    have = q.dropna().index
    names = list(pi.index)
    P = np.zeros((len(have), len(names)))
    for k, t in enumerate(have):
        P[k, names.index(t)] = 1.0
    alpha = kappa * (q[have] - q[have].mean())
    Q = (pi[have] + alpha).to_numpy(dtype=float)
    conf = (c_max * confidence.reindex(have).fillna(0.0).clip(0.0, 1.0)).to_numpy(dtype=float)
    table = pd.DataFrame({"composite": q[have], "alpha_vue": alpha, "pi": pi[have], "vue": Q, "confiance": conf})
    return P, Q, conf, table
