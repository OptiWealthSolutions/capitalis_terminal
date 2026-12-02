"""
Black-Litterman unit tests: synthetic, deterministic, no network.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.pf_engine.decision.black_litterman import (idzorek_omega, implied_returns, posterior, qual_views,
                                                     risk_aversion)

NAMES = ["A", "B", "C"]
COV = pd.DataFrame([[0.04, 0.012, 0.006], [0.012, 0.09, 0.018], [0.006, 0.018, 0.0625]], index=NAMES, columns=NAMES)
W = pd.Series([0.5, 0.3, 0.2], index=NAMES)
TAU = 0.05


def test_prior_prices_the_market_at_the_target_premium():
    delta = risk_aversion(COV, W, 0.05)
    pi = implied_returns(COV, W, delta)
    assert abs(float(W @ pi) - 0.05) < 1e-12


def test_no_view_returns_the_prior():
    pi = implied_returns(COV, W, 2.5)
    mu, s = posterior(pi, COV, np.zeros((0, 3)), np.zeros(0), np.zeros((0, 0)), TAU)
    assert np.allclose(mu, pi)
    assert np.allclose(s, COV * (1 + TAU))


def test_full_confidence_lands_on_the_view_and_zero_confidence_stays_on_the_prior():
    pi = implied_returns(COV, W, 2.5)
    P = np.array([[1.0, 0.0, 0.0]])
    Q = np.array([pi["A"] + 0.03])
    full, _ = posterior(pi, COV, P, Q, idzorek_omega(P, COV.to_numpy(), TAU, np.array([1.0])), TAU)
    none, _ = posterior(pi, COV, P, Q, idzorek_omega(P, COV.to_numpy(), TAU, np.array([1e-6])), TAU)
    half, _ = posterior(pi, COV, P, Q, idzorek_omega(P, COV.to_numpy(), TAU, np.array([0.5])), TAU)
    assert abs(full["A"] - Q[0]) < 1e-6
    assert np.allclose(none, pi, atol=1e-6)
    assert abs(half["A"] - (pi["A"] + 0.015)) < 1e-9          # single view, c = 0.5: half way
    assert half["B"] > pi["B"] and half["C"] > pi["C"]         # correlated names move with the view


def test_qual_views_are_centred_and_skip_unresearched_lines():
    pi = implied_returns(COV, W, 2.5)
    q = pd.Series({"A": 4.0, "B": 2.0})
    conf = pd.Series({"A": 0.8, "B": 0.6})
    P, Q, c, table = qual_views(pi, q, conf, kappa=0.01, c_max=0.5)
    assert P.shape == (2, 3) and P[:, 2].sum() == 0
    assert np.allclose(table["alpha_vue"].to_numpy(), [0.01, -0.01])
    assert np.allclose(c, [0.4, 0.3])


def test_gbm_estimates_recover_known_parameters_and_simulation_matches_lognormal():
    from src.pf_engine.decision.gbm import estimate, simulate
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2006-01-02", periods=252 * 20)
    mu, sig = np.array([0.10, 0.06]), np.array([0.25, 0.15])
    lr = (mu - sig ** 2 / 2) / 252 + rng.standard_normal((len(idx), 2)) * sig / np.sqrt(252)
    px = pd.DataFrame(np.exp(np.cumsum(lr, axis=0)), index=idx, columns=["X", "Y"])
    e = estimate(px, cov_years=20)
    t = e["table"]
    assert abs(t.loc["X", "sigma"] - 0.25) < 0.01 and abs(t.loc["Y", "sigma"] - 0.15) < 0.01
    assert abs(t.loc["X", "mu"] - 0.10) < 2.5 * t.loc["X", "se_mu"]
    w = pd.Series([0.5, 0.5], index=["X", "Y"])
    m = pd.Series(mu, index=["X", "Y"])
    cov = pd.DataFrame(np.diag(sig ** 2), index=["X", "Y"], columns=["X", "Y"])
    r = simulate(w, m, cov, horizons=(1, 5), n_paths=40_000)
    assert abs(r[5]["moyenne"] - (np.exp(0.08 * 5) - 1)) < 0.02          # constant mix: E = exp(w'mu T) - 1
    assert r[5]["p05"] < r[5]["mediane"] < r[5]["moyenne"] < r[5]["p95"]


def test_student_t_is_preferred_on_fat_tails_and_keeps_the_volatility():
    from src.pf_engine.decision.gbm import fit_distribution, simulate
    rng = np.random.default_rng(1)
    x = pd.DataFrame({"t": rng.standard_t(4, 3000) * 0.03, "n": rng.standard_normal(3000) * 0.03})
    f = fit_distribution(x)
    assert f.loc["t", "meilleur"] == "Student-t" and f.loc["t", "nu"] < 8
    w = pd.Series([1.0], index=["X"])
    r = simulate(w, pd.Series({"X": 0.0}), pd.DataFrame([[0.04]], index=["X"], columns=["X"]), horizons=(1,), n_paths=40_000, nu=4)
    # yearly spread of log value close to sigma = 20% whatever the tails
    assert abs((np.log1p(r[1]["p95"]) - np.log1p(r[1]["p05"])) / (2 * 1.645) - 0.20) < 0.02
