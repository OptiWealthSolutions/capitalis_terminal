"""
Geometric Brownian motion: per-asset estimation from price history and Monte Carlo of a portfolio.

    dS/S = mu dt + sigma dW      =>  log returns over dt ~ N((mu - sigma^2 / 2) dt, sigma^2 dt)

Unbiased estimators from n log returns r_t sampled k times a year (k = observations / calendar years):
    sigma^2_hat = k * s^2   (s^2 with ddof = 1, unbiased)
    drift_hat   = k * mean(r)   (unbiased for mu - sigma^2 / 2)
    mu_hat      = drift_hat + sigma^2_hat / 2      expected simple return over T: exp(mu T) - 1
Standard error of mu_hat ~ sigma / sqrt(years): with 10 years and sigma = 30%, +/- 9.5 points a year.

A portfolio rebalanced to constant weights w is itself a GBM with mu_p = w'mu and sigma_p^2 = w' S w (S = covariance of the
instantaneous returns), so its distribution at any horizon is lognormal. The Monte Carlo below simulates every asset,
which also covers buy-and-hold, drawdowns and, optionally, the uncertainty on mu (each path draws its own mu from
N(mu_hat, S / years): the predictive distribution under a flat prior).
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def estimate(prices: pd.DataFrame, cov_years: float = 5.0) -> dict:
    """Per-asset mu, sigma (full history of each column) and the covariance of log returns (last `cov_years`, pairwise)."""
    rows = {}
    for t in prices.columns:
        s = prices[t].dropna()
        s = s[s.index.dayofweek < 5]
        r = np.log(s).diff().dropna()
        years = (s.index[-1] - s.index[0]).days / 365.25
        k = len(r) / years
        var = float(r.var(ddof=1)) * k
        drift = float(r.mean()) * k
        rows[t] = {"mu": drift + var / 2, "sigma": np.sqrt(var), "drift": drift, "years": years,
                   "se_mu": np.sqrt(var / years), "obs_per_year": k}
    est = pd.DataFrame(rows).T
    recent = prices[prices.index >= prices.index.max() - pd.Timedelta(days=int(365.25 * cov_years))]
    recent = recent[recent.index.dayofweek < 5]
    lr = np.log(recent).diff().iloc[1:]
    corr = lr.corr(min_periods=200)
    sig = est["sigma"]
    cov = corr * np.outer(sig, sig)                     # full-history volatilities, recent correlations
    return {"table": est, "cov": pd.DataFrame(cov, index=prices.columns, columns=prices.columns)}


def fit_distribution(log_returns: pd.DataFrame) -> pd.DataFrame:
    """
    Normal against Student-t on each column of (weekly) log returns, by maximum likelihood. AIC = 2k - 2 log L, lower is
    better (normal: 2 parameters, Student-t: 3). nu = fitted degrees of freedom (fat tails when small; normal as nu -> inf).
    """
    from scipy import stats
    rows = {}
    for c in log_returns.columns:
        x = log_returns[c].dropna().to_numpy(dtype=float)
        if len(x) < 100:
            continue
        mu, sd = x.mean(), x.std(ddof=1)
        ll_n = float(stats.norm.logpdf(x, mu, sd).sum())
        nu, loc, scale = stats.t.fit(x)
        ll_t = float(stats.t.logpdf(x, nu, loc, scale).sum())
        rows[c] = {"kurtosis_exces": float(stats.kurtosis(x)), "nu": float(nu), "aic_normale": 4 - 2 * ll_n, "aic_student": 6 - 2 * ll_t,
                   "meilleur": "Student-t" if 6 - 2 * ll_t < 4 - 2 * ll_n else "normale", "observations": len(x)}
    return pd.DataFrame(rows).T


def simulate(w: pd.Series, mu: pd.Series, cov: pd.DataFrame, horizons=(1, 3, 5), n_paths: int = 20_000, steps_per_year: int = 52,
             cash_weight: float = 0.0, rf: float = 0.02, rebalance: bool = True, years_obs: pd.Series | None = None,
             seed: int = 7, nu: float | None = None, keep_paths: int = 0) -> dict:
    """
    Monte Carlo of the portfolio value. w: risky weights (sum 1), scaled by (1 - cash_weight); cash earns rf.
    rebalance=True: back to w every step (constant mix); False: buy and hold. years_obs given: parameter uncertainty on mu.
    nu given: multivariate Student-t shocks with nu degrees of freedom, scaled to unit variance (one chi-square draw per path
    and step shared by all assets, so crashes hit the lines together). keep_paths > 0: also returns the yearly-scaled
    percentile bands of the portfolio value at every step and that many sample paths.
    Returns, per horizon: mean / median / quantiles of the cumulative return, probability of a loss, max drawdown quantiles.
    """
    names = list(w.index)
    a = 1.0 - cash_weight
    wv = w.to_numpy(dtype=float)
    m = mu.reindex(names).to_numpy(dtype=float)
    S = cov.loc[names, names].to_numpy(dtype=float)
    L = np.linalg.cholesky(S + 1e-12 * np.eye(len(names)))
    dt = 1.0 / steps_per_year
    T = max(horizons)
    n_steps = int(T * steps_per_year)
    rng = np.random.default_rng(seed)
    if years_obs is not None:
        yrs = years_obs.reindex(names).to_numpy(dtype=float)
        mu_paths = m + (rng.standard_normal((n_paths, len(names))) @ L.T) / np.sqrt(yrs)     # mu_i ~ N(mu_hat_i, S_ii / years_i)
    else:
        mu_paths = np.broadcast_to(m, (n_paths, len(names)))
    drift = (mu_paths - 0.5 * np.diag(S)) * dt
    value = np.ones(n_paths)
    hold = np.broadcast_to(wv * a, (n_paths, len(names))).copy()
    cash = np.full(n_paths, 1.0 - a)
    peak = np.ones(n_paths)
    mdd = np.zeros(n_paths)
    out_steps = {int(h * steps_per_year): h for h in horizons}
    res = {}
    bands, paths = [], []
    t_scale = np.sqrt((nu - 2) / nu) if nu else 1.0
    for i in range(1, n_steps + 1):
        z = rng.standard_normal((n_paths, len(names))) @ L.T
        if nu:
            z = z * (t_scale / np.sqrt(rng.chisquare(nu, size=(n_paths, 1)) / nu))
        g = np.exp(drift + np.sqrt(dt) * z)
        if rebalance:
            step = a * (g @ wv) + (1.0 - a) * np.exp(rf * dt)
            value = value * step
        else:
            hold = hold * g
            cash = cash * np.exp(rf * dt)
            value = hold.sum(axis=1) + cash
        peak = np.maximum(peak, value)
        mdd = np.minimum(mdd, value / peak - 1.0)
        if keep_paths:
            bands.append(np.quantile(value, [0.05, 0.25, 0.5, 0.75, 0.95]))
            paths.append(value[:keep_paths].copy())
        if i in out_steps:
            h = out_steps[i]
            cum = value - 1.0
            res[h] = {"moyenne": float(cum.mean()), "mediane": float(np.median(cum)), "p01": float(np.quantile(cum, 0.01)),
                      "p05": float(np.quantile(cum, 0.05)), "p95": float(np.quantile(cum, 0.95)), "prob_perte": float((cum < 0).mean()),
                      "cvar05": float(cum[cum <= np.quantile(cum, 0.05)].mean()), "cvar01": float(cum[cum <= np.quantile(cum, 0.01)].mean()),
                      "rendement_annuel_moyen": float((1 + cum.mean()) ** (1 / h) - 1),
                      "rendement_annuel_median": float((1 + np.median(cum)) ** (1 / h) - 1),
                      "perte_max_mediane": float(np.median(mdd)), "perte_max_p05": float(np.quantile(mdd, 0.05))}
    if keep_paths:
        steps = np.arange(1, n_steps + 1) / steps_per_year
        res["bandes"] = pd.DataFrame(bands, index=steps, columns=["p05", "p25", "p50", "p75", "p95"])
        res["trajectoires"] = pd.DataFrame(np.array(paths), index=steps)
    return res
