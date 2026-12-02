"""
Ornstein-Uhlenbeck (O-U) Mean-Reverting Monte Carlo Simulation Engine.

Models portfolio valuation dynamics as a fundamental growth trend plus a
continuous-time Ornstein-Uhlenbeck stochastic mean-reverting process:
    ln(V_t) = ln(V_0) + g * t + s_t
    ds_t = -theta * s_t * dt + sigma * dW_t

Where:
    g      : Annualized fundamental economic growth drift (CAGR)
    theta  : Speed of mean reversion toward equilibrium trend
    sigma  : Diffusion / volatility of valuation spread
    s_t    : Detrended valuation spread (overbought when > 0, oversold when < 0)
    tau_1/2: Half-life of mean reversion = ln(2) / theta
"""

from typing import Any, Dict, List
import numpy as np


def calibrate_ornstein_uhlenbeck(
    portfolio_returns: np.ndarray,
    dt: float = 1.0 / 252.0
) -> Dict[str, Any]:
    """
    Calibrates O-U mean reversion parameters from daily log returns.
    Decomposes cumulative returns into a secular growth trend and an AR(1) mean-reverting spread.
    """
    clean_rets = np.nan_to_num(portfolio_returns, nan=0.0, posinf=0.0, neginf=0.0)
    cum_log = np.cumsum(clean_rets)
    n_bars = len(cum_log)
    
    if n_bars < 10:
        # Default fallback for very short histories
        return {
            "g": 0.10,
            "theta": 2.5,
            "sigma": 0.15,
            "phi": 0.95,
            "half_life_days": 70.0,
            "s_current": 0.0,
        }

    # 1. Linear OLS fit on cumulative returns to isolate fundamental trend g
    t_axis = np.arange(n_bars) * dt
    A = np.vstack([t_axis, np.ones(n_bars)]).T
    try:
        g, intercept = np.linalg.lstsq(A, cum_log, rcond=None)[0]
    except Exception:
        g, intercept = float(np.mean(clean_rets) * 252.0), 0.0

    # Bound trend g to reasonable annual boundaries [-20%, +30%]
    g = float(np.clip(g, -0.20, 0.30))

    # 2. Detrended valuation spread: s_t = cum_log_t - (intercept + g * t)
    s = cum_log - (intercept + g * t_axis)
    s_prev = s[:-1]
    s_curr = s[1:]

    # 3. Fit AR(1) on detrended spread: s_t = phi * s_{t-1} + eps_t
    denom = float(np.sum(s_prev ** 2))
    if denom > 1e-12:
        phi = float(np.sum(s_prev * s_curr) / denom)
    else:
        phi = 0.95

    # Enforce stationarity: 0.05 <= phi <= 0.999
    phi = float(np.clip(phi, 0.05, 0.999))
    eps = s_curr - phi * s_prev
    sigma_eps = float(np.std(eps)) if len(eps) > 1 else 0.01

    # 4. Continuous-time Ornstein-Uhlenbeck parameters
    theta = float(-np.log(phi) / dt)
    # Clip theta between 0.10 (slow reversion) and 50.0 (fast reversion)
    theta = float(np.clip(theta, 0.10, 50.0))

    exp_term = float(np.exp(-2.0 * theta * dt))
    if 1.0 - exp_term > 1e-8:
        sigma_ou = float(sigma_eps * np.sqrt(2.0 * theta / (1.0 - exp_term)))
    else:
        sigma_ou = float(sigma_eps * np.sqrt(252.0))

    # Bound sigma between 3% and 60%
    sigma_ou = float(np.clip(sigma_ou, 0.03, 0.60))
    half_life_days = float(np.log(2.0) / theta * 252.0)

    return {
        "g": g,
        "theta": theta,
        "sigma": sigma_ou,
        "phi": phi,
        "half_life_days": half_life_days,
        "s_current": float(s[-1]),
    }


def simulate_ou_paths(
    initial_capital: float,
    g: float,
    theta: float,
    sigma: float,
    s_0: float = 0.0,
    horizon_days: int = 252,
    n_sims: int = 1000,
    dt: float = 1.0 / 252.0
) -> np.ndarray:
    """
    Exact discrete-time Monte Carlo simulation of the Ornstein-Uhlenbeck process.
    Returns: Array of shape (horizon_days + 1, n_sims) of portfolio values in €.
    """
    decay = float(np.exp(-theta * dt))
    diff_var = float((1.0 - np.exp(-2.0 * theta * dt)) / (2.0 * theta))
    diff_std = float(sigma * np.sqrt(max(diff_var, 1e-12)))

    # Simulate detrended spread paths s_t (exact discrete transition density)
    s_paths = np.zeros((horizon_days + 1, n_sims), dtype=float)
    s_paths[0] = s_0

    Z = np.random.normal(0.0, 1.0, size=(horizon_days, n_sims))
    for t in range(1, horizon_days + 1):
        s_paths[t] = s_paths[t - 1] * decay + diff_std * Z[t - 1]

    # Combine deterministic fundamental trend + stochastic O-U spread
    fwd_t = np.arange(horizon_days + 1, dtype=float).reshape(-1, 1) * dt
    trend = np.log(max(initial_capital, 1.0)) + g * fwd_t
    log_val_paths = trend + s_paths

    # Protect against extreme overflow
    log_val_paths = np.clip(log_val_paths, 0.0, np.log(1e9))
    v_paths = np.exp(log_val_paths)

    return v_paths


def compute_ou_kpis(
    initial_capital: float,
    v_paths: np.ndarray,
    ou_params: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Computes rigorous risk & distribution KPIs from O-U simulation paths.
    """
    final_vals = v_paths[-1]
    n_sims = len(final_vals)

    expected_final = float(np.mean(final_vals))
    median_final = float(np.median(final_vals))
    expected_return_pct = float((expected_final / initial_capital - 1.0) * 100.0)
    median_return_pct = float((median_final / initial_capital - 1.0) * 100.0)

    # Value at Risk (VaR 95%) and Conditional VaR (CVaR / Expected Shortfall)
    p05 = float(np.percentile(final_vals, 5))
    p25 = float(np.percentile(final_vals, 25))
    p50 = median_final
    p75 = float(np.percentile(final_vals, 75))
    p95 = float(np.percentile(final_vals, 95))

    var_95_eur = float(max(0.0, initial_capital - p05))
    var_95_pct = float(max(0.0, (1.0 - p05 / initial_capital) * 100.0))

    tail_losses = final_vals[final_vals <= p05]
    cvar_val = float(np.mean(tail_losses)) if len(tail_losses) > 0 else p05
    cvar_95_eur = float(max(0.0, initial_capital - cvar_val))
    cvar_95_pct = float(max(0.0, (1.0 - cvar_val / initial_capital) * 100.0))

    # Probabilities
    prob_profit = float(np.mean(final_vals >= initial_capital) * 100.0)
    prob_loss_5 = float(np.mean(final_vals <= initial_capital * 0.95) * 100.0)
    prob_loss_10 = float(np.mean(final_vals <= initial_capital * 0.90) * 100.0)

    # Maximum Drawdown across paths: compute peak-to-trough for each trajectory
    cum_max = np.maximum.accumulate(v_paths, axis=0)
    drawdowns = (v_paths - cum_max) / np.maximum(cum_max, 1e-6)
    max_dds = np.min(drawdowns, axis=0)  # negative values
    worst_sim_dd_pct = float(abs(np.min(max_dds)) * 100.0)
    median_sim_dd_pct = float(abs(np.median(max_dds)) * 100.0)

    # Equilibrium long-term attractor
    horizon_years = (len(v_paths) - 1) / 252.0
    equilibrium_final = float(initial_capital * np.exp(ou_params["g"] * horizon_years))

    return {
        "initial_capital": round(initial_capital, 2),
        "expected_final_value": round(expected_final, 2),
        "median_final_value": round(median_final, 2),
        "expected_return_pct": round(expected_return_pct, 2),
        "median_return_pct": round(median_return_pct, 2),
        "var_95_eur": round(var_95_eur, 2),
        "var_95_pct": round(var_95_pct, 2),
        "cvar_95_eur": round(cvar_95_eur, 2),
        "cvar_95_pct": round(cvar_95_pct, 2),
        "prob_profit_pct": round(prob_profit, 1),
        "prob_loss_5_pct": round(prob_loss_5, 1),
        "prob_loss_10_pct": round(prob_loss_10, 1),
        "worst_sim_dd_pct": round(worst_sim_dd_pct, 2),
        "median_sim_dd_pct": round(median_sim_dd_pct, 2),
        "worst_case_p05": round(p05, 2),
        "conservative_p25": round(p25, 2),
        "optimistic_p75": round(p75, 2),
        "best_case_p95": round(p95, 2),
        "equilibrium_final": round(equilibrium_final, 2),
    }


def calibrate_gbm(
    portfolio_returns: np.ndarray,
    dt: float = 1.0 / 252.0
) -> Dict[str, Any]:
    """
    Calibrates Geometric Brownian Motion (GBM) parameters from daily log returns.
    Computes annualized drift mu, annual volatility sigma, and Ito-adjusted log drift.
    """
    clean_rets = np.nan_to_num(portfolio_returns, nan=0.0, posinf=0.0, neginf=0.0)
    n_bars = len(clean_rets)
    if n_bars < 10:
        return {
            "mu": 0.08,
            "sigma": 0.16,
            "ito_drift": 0.08 - 0.5 * (0.16 ** 2),
            "g": 0.08,
        }

    sigma_daily = float(np.std(clean_rets, ddof=1)) if n_bars > 1 else 0.01
    sigma = float(sigma_daily * np.sqrt(252.0))
    sigma = float(np.clip(sigma, 0.03, 0.70))

    mean_daily = float(np.mean(clean_rets))
    mu = float(mean_daily * 252.0 + 0.5 * (sigma ** 2))
    mu = float(np.clip(mu, -0.15, 0.30))
    ito_drift = float(mu - 0.5 * (sigma ** 2))

    return {
        "mu": mu,
        "sigma": sigma,
        "ito_drift": ito_drift,
        "g": mu,
    }


def simulate_gbm_paths(
    initial_capital: float,
    mu: float,
    sigma: float,
    horizon_days: int = 252,
    n_sims: int = 1000,
    dt: float = 1.0 / 252.0
) -> np.ndarray:
    """
    Exact discrete-time Monte Carlo simulation of Geometric Brownian Motion (GBM).
    Vectorized NumPy implementation (Zero loops).
    Returns: Array of shape (horizon_days + 1, n_sims) of portfolio values in €.
    """
    alpha = mu - 0.5 * (sigma ** 2)
    Z = np.random.normal(0.0, 1.0, size=(horizon_days, n_sims))
    daily_log = alpha * dt + sigma * np.sqrt(dt) * Z

    cum_log = np.vstack([np.zeros((1, n_sims), dtype=float), np.cumsum(daily_log, axis=0)])
    cum_log = np.clip(cum_log, -10.0, 10.0)

    v_paths = float(initial_capital) * np.exp(cum_log)
    return v_paths


def calibrate_merton_jump(
    portfolio_returns: np.ndarray,
    dt: float = 1.0 / 252.0
) -> Dict[str, Any]:
    """
    Calibrates Merton Jump-Diffusion parameters:
    Continuous diffusion (mu, sigma) + Poisson jump process (lambda, mu_j, sigma_j).
    """
    clean_rets = np.nan_to_num(portfolio_returns, nan=0.0, posinf=0.0, neginf=0.0)
    n_bars = len(clean_rets)
    if n_bars < 20:
        return {
            "mu": 0.08,
            "sigma": 0.14,
            "lam": 3.0,
            "mu_j": -0.035,
            "sigma_j": 0.06,
            "ito_drift": 0.08 - 0.5 * (0.14 ** 2),
            "g": 0.08,
        }

    daily_std = float(np.std(clean_rets, ddof=1)) if n_bars > 1 else 0.01
    jump_threshold = 2.5 * daily_std
    jump_mask = np.abs(clean_rets - np.median(clean_rets)) > jump_threshold

    jumps = clean_rets[jump_mask]
    non_jumps = clean_rets[~jump_mask]

    n_years = max(0.1, n_bars / 252.0)
    lam = float(np.clip(len(jumps) / n_years, 1.0, 8.0))

    if len(jumps) >= 3:
        mu_j = float(np.clip(np.mean(jumps), -0.10, 0.02))
        sigma_j = float(np.clip(np.std(jumps), 0.02, 0.12))
    else:
        mu_j = -0.035
        sigma_j = 0.06

    base_std = float(np.std(non_jumps)) if len(non_jumps) > 5 else daily_std
    sigma = float(np.clip(base_std * np.sqrt(252.0), 0.03, 0.60))

    mean_daily = float(np.mean(clean_rets))
    mu = float(np.clip(mean_daily * 252.0 + 0.5 * (sigma ** 2), -0.15, 0.30))
    ito_drift = float(mu - 0.5 * (sigma ** 2))

    return {
        "mu": mu,
        "sigma": sigma,
        "lam": lam,
        "mu_j": mu_j,
        "sigma_j": sigma_j,
        "ito_drift": ito_drift,
        "g": mu,
    }


def simulate_merton_jump_paths(
    initial_capital: float,
    mu: float,
    sigma: float,
    lam: float = 3.0,
    mu_j: float = -0.035,
    sigma_j: float = 0.06,
    horizon_days: int = 252,
    n_sims: int = 1000,
    dt: float = 1.0 / 252.0
) -> np.ndarray:
    """
    Vectorized Monte Carlo simulation of Merton (1976) Jump-Diffusion.
    Compensates Poisson jump expectations to ensure martingale drift integrity.
    Returns: Array of shape (horizon_days + 1, n_sims) of portfolio values in €.
    """
    k = float(np.exp(mu_j + 0.5 * (sigma_j ** 2)) - 1.0)
    alpha = float(mu - 0.5 * (sigma ** 2) - lam * k)

    # Continuous diffusion
    Z = np.random.normal(0.0, 1.0, size=(horizon_days, n_sims))
    diff = alpha * dt + sigma * np.sqrt(dt) * Z

    # Discrete Poisson jump arrivals
    num_jumps = np.random.poisson(lam * dt, size=(horizon_days, n_sims))
    jump_noise = np.random.normal(0.0, 1.0, size=(horizon_days, n_sims))
    jump_comp = num_jumps * mu_j + np.sqrt(np.maximum(num_jumps, 0)) * sigma_j * jump_noise

    daily_log = diff + jump_comp
    cum_log = np.vstack([np.zeros((1, n_sims), dtype=float), np.cumsum(daily_log, axis=0)])
    cum_log = np.clip(cum_log, -10.0, 10.0)

    v_paths = float(initial_capital) * np.exp(cum_log)
    return v_paths


def calibrate_heston(
    portfolio_returns: np.ndarray,
    dt: float = 1.0 / 252.0
) -> Dict[str, Any]:
    """
    Calibrates Heston (1993) Stochastic Volatility parameters:
    dv_t = kappa * (v_bar - v_t) * dt + xi * sqrt(v_t) * dW_t^v, with Corr(dW^S, dW^v) = rho.
    """
    clean_rets = np.nan_to_num(portfolio_returns, nan=0.0, posinf=0.0, neginf=0.0)
    n_bars = len(clean_rets)
    if n_bars < 20:
        return {
            "mu": 0.08,
            "v0": 0.04,
            "v_bar": 0.04,
            "kappa": 3.0,
            "xi": 0.30,
            "rho": -0.65,
            "g": 0.08,
        }

    sample_var = float(np.var(clean_rets, ddof=1) * 252.0) if n_bars > 1 else 0.04
    v0 = float(np.clip(sample_var, 0.005, 0.36))
    v_bar = v0

    roll_len = 21
    if n_bars >= roll_len * 2:
        roll_var = np.array([
            np.var(clean_rets[i : i + roll_len]) * 252.0
            for i in range(0, n_bars - roll_len, 5)
        ])
        diff_var = np.diff(roll_var)
        sub_rets = clean_rets[roll_len : roll_len + len(diff_var)]
        if len(sub_rets) > 5 and np.std(sub_rets) > 1e-6 and np.std(diff_var) > 1e-6:
            rho = float(np.corrcoef(sub_rets, diff_var)[0, 1])
        else:
            rho = -0.65
    else:
        rho = -0.65

    rho = float(np.clip(rho, -0.85, -0.25))
    kappa = 3.0
    xi = 0.35

    feller_limit = float(np.sqrt(max(1e-4, 1.95 * kappa * v_bar)))
    xi = float(min(xi, feller_limit))

    mean_daily = float(np.mean(clean_rets))
    mu = float(np.clip(mean_daily * 252.0 + 0.5 * v_bar, -0.15, 0.30))

    return {
        "mu": mu,
        "v0": v0,
        "v_bar": v_bar,
        "kappa": kappa,
        "xi": xi,
        "rho": rho,
        "g": mu,
    }


def simulate_heston_paths(
    initial_capital: float,
    mu: float,
    v0: float,
    v_bar: float,
    kappa: float = 3.0,
    xi: float = 0.30,
    rho: float = -0.65,
    horizon_days: int = 252,
    n_sims: int = 1000,
    dt: float = 1.0 / 252.0
) -> np.ndarray:
    """
    Simulation of Heston (1993) Stochastic Volatility with Euler full-truncation.
    Vectorized across n_sims paths.
    """
    Z1 = np.random.normal(0.0, 1.0, size=(horizon_days, n_sims))
    Z2 = np.random.normal(0.0, 1.0, size=(horizon_days, n_sims))
    Zv = rho * Z1 + np.sqrt(max(0.0, 1.0 - rho ** 2)) * Z2
    ZS = Z1

    v_t = np.full(n_sims, max(v0, 1e-4), dtype=float)
    daily_log = np.zeros((horizon_days, n_sims), dtype=float)
    sqrt_dt = np.sqrt(dt)

    for t in range(horizon_days):
        v_pos = np.maximum(v_t, 1e-4)
        sqrt_v = np.sqrt(v_pos)
        daily_log[t] = (mu - 0.5 * v_pos) * dt + sqrt_v * sqrt_dt * ZS[t]
        v_t = v_t + kappa * (v_bar - v_pos) * dt + xi * sqrt_v * sqrt_dt * Zv[t]
        v_t = np.maximum(v_t, 1e-4)

    cum_log = np.vstack([np.zeros((1, n_sims), dtype=float), np.cumsum(daily_log, axis=0)])
    cum_log = np.clip(cum_log, -10.0, 10.0)
    return float(initial_capital) * np.exp(cum_log)


def calibrate_fhs(
    portfolio_returns: np.ndarray,
    dt: float = 1.0 / 252.0
) -> Dict[str, Any]:
    """
    Calibrates Filtered Historical Simulation (FHS / GARCH(1,1)) on daily returns.
    Extracts empirical standardized residuals z_t = (r_t - mu) / sigma_t.
    """
    clean_rets = np.nan_to_num(portfolio_returns, nan=0.0, posinf=0.0, neginf=0.0)
    n_bars = len(clean_rets)
    if n_bars < 20:
        return {
            "mu": 0.08,
            "mean_daily": 0.08 / 252.0,
            "sigma": 0.16,
            "omega": 0.000002,
            "alpha": 0.08,
            "beta": 0.88,
            "latest_sig2": 0.0001,
            "kurtosis": 3.0,
            "residuals": np.random.normal(0.0, 1.0, 100),
            "g": 0.08,
        }

    sample_var = float(np.var(clean_rets, ddof=1)) if n_bars > 1 else 0.0001
    alpha_g = 0.08
    beta_g = 0.88
    omega = float(sample_var * (1.0 - alpha_g - beta_g))
    mean_daily = float(np.mean(clean_rets))

    sig2_t = sample_var
    sigma_series = np.zeros(n_bars, dtype=float)
    for i, r in enumerate(clean_rets):
        sig2_t = omega + alpha_g * ((r - mean_daily) ** 2) + beta_g * sig2_t
        sigma_series[i] = np.sqrt(max(sig2_t, 1e-8))

    residuals = (clean_rets - mean_daily) / np.maximum(sigma_series, 1e-6)
    kurtosis = float(np.mean(residuals ** 4)) if len(residuals) > 5 else 3.0

    sigma_ann = float(np.sqrt(sample_var * 252.0))
    mu_ann = float(np.clip(mean_daily * 252.0 + 0.5 * (sigma_ann ** 2), -0.15, 0.30))

    return {
        "mu": mu_ann,
        "mean_daily": mean_daily,
        "sigma": sigma_ann,
        "omega": omega,
        "alpha": alpha_g,
        "beta": beta_g,
        "latest_sig2": float(sig2_t),
        "residuals": residuals,
        "kurtosis": round(kurtosis, 2),
        "g": mu_ann,
    }


def simulate_fhs_paths(
    initial_capital: float,
    mean_daily: float,
    omega: float,
    alpha_g: float,
    beta_g: float,
    latest_sig2: float,
    residuals: np.ndarray,
    horizon_days: int = 252,
    n_sims: int = 1000,
    dt: float = 1.0 / 252.0
) -> np.ndarray:
    """
    Filtered Historical Simulation (Barone-Adesi, Giannopoulos, Vosper).
    Bootstrap sampling from actual empirical standardized residuals.
    """
    clean_res = np.nan_to_num(residuals, nan=0.0, posinf=0.0, neginf=0.0)
    if len(clean_res) == 0:
        clean_res = np.random.normal(0.0, 1.0, 100)

    daily_log = np.zeros((horizon_days, n_sims), dtype=float)
    sig2_sim = np.full(n_sims, max(latest_sig2, 1e-8), dtype=float)

    for t in range(horizon_days):
        sampled_z = np.random.choice(clean_res, size=n_sims, replace=True)
        sig_sim = np.sqrt(sig2_sim)
        ret_t = mean_daily + sig_sim * sampled_z
        daily_log[t] = ret_t
        sig2_sim = omega + alpha_g * ((ret_t - mean_daily) ** 2) + beta_g * sig2_sim
        sig2_sim = np.maximum(sig2_sim, 1e-8)

    cum_log = np.vstack([np.zeros((1, n_sims), dtype=float), np.cumsum(daily_log, axis=0)])
    cum_log = np.clip(cum_log, -10.0, 10.0)
    return float(initial_capital) * np.exp(cum_log)


def calibrate_regime_switching(
    portfolio_returns: np.ndarray,
    dt: float = 1.0 / 252.0
) -> Dict[str, Any]:
    """
    Calibrates a 2-State Markov Regime-Switching model (Hamilton 1989):
    - State 0 (Bull): High return, low volatility
    - State 1 (Bear): Negative drift, elevated volatility
    """
    clean_rets = np.nan_to_num(portfolio_returns, nan=0.0, posinf=0.0, neginf=0.0)
    n_bars = len(clean_rets)
    if n_bars < 30:
        return {
            "mu_bull": 0.14,
            "sigma_bull": 0.12,
            "mu_bear": -0.16,
            "sigma_bear": 0.30,
            "p00": 0.96,
            "p11": 0.88,
            "pi_bull": 75.0,
            "pi_bear": 25.0,
            "g": 0.08,
        }

    roll_len = min(21, n_bars // 3)
    roll_std = np.array([
        np.std(clean_rets[max(0, i - roll_len) : i + 1])
        for i in range(n_bars)
    ])
    threshold = float(np.percentile(roll_std, 72))

    bear_mask = roll_std > threshold
    bull_mask = ~bear_mask

    bull_rets = clean_rets[bull_mask]
    bear_rets = clean_rets[bear_mask]

    sigma_bull = float(np.std(bull_rets) * np.sqrt(252.0)) if len(bull_rets) > 5 else 0.12
    sigma_bull = float(np.clip(sigma_bull, 0.05, 0.22))

    sigma_bear = float(np.std(bear_rets) * np.sqrt(252.0)) if len(bear_rets) > 5 else 0.30
    sigma_bear = float(np.clip(sigma_bear, 0.20, 0.65))

    mu_bull = float(np.mean(bull_rets) * 252.0 + 0.5 * (sigma_bull ** 2)) if len(bull_rets) > 5 else 0.14
    mu_bull = float(np.clip(mu_bull, 0.05, 0.28))

    mu_bear = float(np.mean(bear_rets) * 252.0) if len(bear_rets) > 5 else -0.16
    mu_bear = float(np.clip(mu_bear, -0.35, -0.05))

    p00 = 0.96
    p11 = 0.88

    denom = (1.0 - p00) + (1.0 - p11)
    pi_0 = (1.0 - p11) / denom if denom > 0 else 0.75
    pi_1 = 1.0 - pi_0
    g_unconditional = float(pi_0 * mu_bull + pi_1 * mu_bear)

    return {
        "mu_bull": mu_bull,
        "sigma_bull": sigma_bull,
        "mu_bear": mu_bear,
        "sigma_bear": sigma_bear,
        "p00": p00,
        "p11": p11,
        "pi_bull": round(pi_0 * 100.0, 1),
        "pi_bear": round(pi_1 * 100.0, 1),
        "g": g_unconditional,
    }


def simulate_regime_switching_paths(
    initial_capital: float,
    mu_bull: float,
    sigma_bull: float,
    mu_bear: float,
    sigma_bear: float,
    p00: float = 0.96,
    p11: float = 0.88,
    horizon_days: int = 252,
    n_sims: int = 1000,
    dt: float = 1.0 / 252.0
) -> np.ndarray:
    """
    Simulation of Markov Regime-Switching model across n_sims paths.
    """
    states = np.zeros(n_sims, dtype=int)
    daily_log = np.zeros((horizon_days, n_sims), dtype=float)
    sqrt_dt = np.sqrt(dt)

    for t in range(horizon_days):
        draw = np.random.rand(n_sims)
        states = np.where(states == 0, np.where(draw < p00, 0, 1), np.where(draw < p11, 1, 0))

        mu_st = np.where(states == 0, mu_bull, mu_bear)
        sig_st = np.where(states == 0, sigma_bull, sigma_bear)
        Z = np.random.normal(0.0, 1.0, size=n_sims)
        daily_log[t] = (mu_st - 0.5 * (sig_st ** 2)) * dt + sig_st * sqrt_dt * Z

    cum_log = np.vstack([np.zeros((1, n_sims), dtype=float), np.cumsum(daily_log, axis=0)])
    cum_log = np.clip(cum_log, -10.0, 10.0)
    return float(initial_capital) * np.exp(cum_log)


def run_ornstein_uhlenbeck_simulation(
    initial_capital: float,
    portfolio_returns: np.ndarray,
    horizon_days: int = 252,
    n_simulations: int = 1000,
    model_type: str = "gbm",
) -> Dict[str, Any]:
    """
    Main orchestrator for Portfolio Stochastic Simulations:
    - 'gbm': Geometric Brownian Motion (default for equities)
    - 'merton_jump': Merton Jump-Diffusion (continuous diffusion + Poisson crash shocks)
    - 'heston': Heston (1993) Stochastic Volatility (leverage effect & vol clustering)
    - 'fhs': Filtered Historical Simulation (GARCH(1,1) + empirical residual bootstrap)
    - 'regime_switching': Markov Regime-Switching (Bull vs Bear states)
    - 'ou': Ornstein-Uhlenbeck (mean-reverting spread for stationary pairs / arbitrage)
    """
    model_key = str(model_type or "gbm").lower().strip()

    # 1. Calibration & Path Generation based on model
    if model_key == "ou":
        params = calibrate_ornstein_uhlenbeck(portfolio_returns)
        v_paths = simulate_ou_paths(
            initial_capital=initial_capital,
            g=params["g"],
            theta=params["theta"],
            sigma=params["sigma"],
            s_0=params["s_current"],
            horizon_days=horizon_days,
            n_sims=n_simulations,
        )
        ou_params = {
            "trend_annual_pct": round(params["g"] * 100.0, 2),
            "theta": round(params["theta"], 2),
            "half_life_days": round(params["half_life_days"], 1),
            "volatility_annual_pct": round(params["sigma"] * 100.0, 2),
            "phi": round(params["phi"], 4),
            "is_mean_reverting": bool(params["theta"] > 0.15),
            "current_spread_pct": round(float(params["s_current"] * 100.0), 2),
            "mu_annual_pct": round(params["g"] * 100.0, 2),
            "sigma_annual_pct": round(params["sigma"] * 100.0, 2),
        }
        model_label = "Ornstein-Uhlenbeck (O-U) Mean-Reverting Diffusion"

    elif model_key in ("merton", "merton_jump", "jump_diffusion"):
        params = calibrate_merton_jump(portfolio_returns)
        v_paths = simulate_merton_jump_paths(
            initial_capital=initial_capital,
            mu=params["mu"],
            sigma=params["sigma"],
            lam=params["lam"],
            mu_j=params["mu_j"],
            sigma_j=params["sigma_j"],
            horizon_days=horizon_days,
            n_sims=n_simulations,
        )
        ou_params = {
            "trend_annual_pct": round(params["mu"] * 100.0, 2),
            "theta": 0.0,
            "half_life_days": 0.0,
            "volatility_annual_pct": round(params["sigma"] * 100.0, 2),
            "phi": 1.0,
            "is_mean_reverting": False,
            "current_spread_pct": 0.0,
            "mu_annual_pct": round(params["mu"] * 100.0, 2),
            "sigma_annual_pct": round(params["sigma"] * 100.0, 2),
            "ito_drift_pct": round(params["ito_drift"] * 100.0, 2),
            "jump_intensity_lambda": round(params["lam"], 1),
            "jump_mean_pct": round(params["mu_j"] * 100.0, 2),
            "jump_volatility_pct": round(params["sigma_j"] * 100.0, 2),
        }
        model_label = "Merton Jump-Diffusion (MJD Sauts & Queues Épaisses)"

    elif model_key in ("heston", "heston_sv", "stochastic_vol"):
        params = calibrate_heston(portfolio_returns)
        v_paths = simulate_heston_paths(
            initial_capital=initial_capital,
            mu=params["mu"],
            v0=params["v0"],
            v_bar=params["v_bar"],
            kappa=params["kappa"],
            xi=params["xi"],
            rho=params["rho"],
            horizon_days=horizon_days,
            n_sims=n_simulations,
        )
        ou_params = {
            "trend_annual_pct": round(params["mu"] * 100.0, 2),
            "theta": round(params["kappa"], 2),
            "half_life_days": round(float(np.log(2.0) / params["kappa"] * 252.0), 1),
            "volatility_annual_pct": round(float(np.sqrt(params["v_bar"]) * 100.0), 2),
            "phi": 1.0,
            "is_mean_reverting": True,
            "current_spread_pct": 0.0,
            "mu_annual_pct": round(params["mu"] * 100.0, 2),
            "v0_annual_pct": round(float(np.sqrt(params["v0"]) * 100.0), 2),
            "v_bar_annual_pct": round(float(np.sqrt(params["v_bar"]) * 100.0), 2),
            "kappa_speed": round(params["kappa"], 2),
            "vol_of_vol_xi": round(params["xi"], 2),
            "correlation_rho": round(params["rho"], 2),
        }
        model_label = "Heston (1993) Stochastic Volatility"

    elif model_key in ("fhs", "filtered_historical", "garch"):
        params = calibrate_fhs(portfolio_returns)
        v_paths = simulate_fhs_paths(
            initial_capital=initial_capital,
            mean_daily=params["mean_daily"],
            omega=params["omega"],
            alpha_g=params["alpha"],
            beta_g=params["beta"],
            latest_sig2=params["latest_sig2"],
            residuals=params["residuals"],
            horizon_days=horizon_days,
            n_sims=n_simulations,
        )
        ou_params = {
            "trend_annual_pct": round(params["mu"] * 100.0, 2),
            "theta": 0.0,
            "half_life_days": 0.0,
            "volatility_annual_pct": round(params["sigma"] * 100.0, 2),
            "phi": 1.0,
            "is_mean_reverting": False,
            "current_spread_pct": 0.0,
            "mu_annual_pct": round(params["mu"] * 100.0, 2),
            "sigma_annual_pct": round(params["sigma"] * 100.0, 2),
            "garch_alpha": round(params["alpha"], 2),
            "garch_beta": round(params["beta"], 2),
            "kurtosis_residuals": params["kurtosis"],
        }
        model_label = "Filtered Historical Simulation (FHS Bâle III)"

    elif model_key in ("regime", "regime_switching", "hmm", "markov"):
        params = calibrate_regime_switching(portfolio_returns)
        v_paths = simulate_regime_switching_paths(
            initial_capital=initial_capital,
            mu_bull=params["mu_bull"],
            sigma_bull=params["sigma_bull"],
            mu_bear=params["mu_bear"],
            sigma_bear=params["sigma_bear"],
            p00=params["p00"],
            p11=params["p11"],
            horizon_days=horizon_days,
            n_sims=n_simulations,
        )
        ou_params = {
            "trend_annual_pct": round(params["g"] * 100.0, 2),
            "theta": 0.0,
            "half_life_days": 0.0,
            "volatility_annual_pct": round(params["sigma_bull"] * 100.0, 2),
            "phi": 1.0,
            "is_mean_reverting": False,
            "current_spread_pct": 0.0,
            "mu_bull_pct": round(params["mu_bull"] * 100.0, 2),
            "sigma_bull_pct": round(params["sigma_bull"] * 100.0, 2),
            "mu_bear_pct": round(params["mu_bear"] * 100.0, 2),
            "sigma_bear_pct": round(params["sigma_bear"] * 100.0, 2),
            "prob_bull_regime": params["pi_bull"],
            "prob_bear_regime": params["pi_bear"],
        }
        model_label = "Markov Regime-Switching (HMM Bull/Bear)"

    else:
        # Default: Geometric Brownian Motion (GBM)
        model_key = "gbm"
        params = calibrate_gbm(portfolio_returns)
        v_paths = simulate_gbm_paths(
            initial_capital=initial_capital,
            mu=params["mu"],
            sigma=params["sigma"],
            horizon_days=horizon_days,
            n_sims=n_simulations,
        )
        ou_params = {
            "trend_annual_pct": round(params["mu"] * 100.0, 2),
            "theta": 0.0,
            "half_life_days": 0.0,
            "volatility_annual_pct": round(params["sigma"] * 100.0, 2),
            "phi": 1.0,
            "is_mean_reverting": False,
            "current_spread_pct": 0.0,
            "mu_annual_pct": round(params["mu"] * 100.0, 2),
            "sigma_annual_pct": round(params["sigma"] * 100.0, 2),
            "ito_drift_pct": round(params["ito_drift"] * 100.0, 2),
        }
        model_label = "Geometric Brownian Motion (GBM Standard Action)"

    # 2. KPIs
    kpis = compute_ou_kpis(initial_capital, v_paths, params)

    # 3. Trajectory subsampling for fast UI rendering (~50 timepoints)
    total_steps = horizon_days + 1
    sample_stride = max(1, horizon_days // 50)
    sub_indices = list(range(0, total_steps, sample_stride))
    if sub_indices[-1] != total_steps - 1:
        sub_indices.append(total_steps - 1)

    dt = 1.0 / 252.0
    sub_v = v_paths[sub_indices, :]

    p05_series = np.percentile(sub_v, 5, axis=1).tolist()
    p25_series = np.percentile(sub_v, 25, axis=1).tolist()
    p50_series = np.percentile(sub_v, 50, axis=1).tolist()
    p75_series = np.percentile(sub_v, 75, axis=1).tolist()
    p95_series = np.percentile(sub_v, 95, axis=1).tolist()

    # Fundamental trend path
    trend_series = [
        round(float(initial_capital * np.exp(params["g"] * (idx * dt))), 2)
        for idx in sub_indices
    ]

    # Select 5 sample stochastic paths for visual texture
    sample_path_indices = [0, n_simulations // 4, n_simulations // 2, 3 * n_simulations // 4, n_simulations - 1]
    sample_paths = [
        [round(float(val), 2) for val in sub_v[:, p_idx]]
        for p_idx in sample_path_indices
    ]

    # 4. Terminal value distribution histogram (25 bins)
    final_vals = v_paths[-1]
    hist_counts, bin_edges = np.histogram(final_vals, bins=25)
    distribution = [
        {
            "bin_start": round(float(bin_edges[i]), 2),
            "bin_end": round(float(bin_edges[i + 1]), 2),
            "bin_center": round(float((bin_edges[i] + bin_edges[i + 1]) / 2.0), 2),
            "count": int(hist_counts[i]),
            "pct": round(float(hist_counts[i] / n_simulations * 100.0), 1),
        }
        for i in range(len(hist_counts))
    ]

    return {
        "model": model_label,
        "model_type": model_key,
        "horizon_days": horizon_days,
        "n_simulations": n_simulations,
        "ou_params": ou_params,
        "kpis": kpis,
        "trajectory": {
            "steps": sub_indices,
            "time_steps": sub_indices,
            "days": sub_indices,
            "p05": [round(float(x), 2) for x in p05_series],
            "p25": [round(float(x), 2) for x in p25_series],
            "p50": [round(float(x), 2) for x in p50_series],
            "p75": [round(float(x), 2) for x in p75_series],
            "p95": [round(float(x), 2) for x in p95_series],
            "trend": trend_series,
            "sample_paths": sample_paths,
        },
        "distribution": distribution,
    }


run_portfolio_simulation = run_ornstein_uhlenbeck_simulation
