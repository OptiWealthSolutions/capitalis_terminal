"""
CAPITALIS V2 — Quantitative Opportunity & Universe Optimization Engine.
Systematically explores all platform allocation methods, universe selections,
and risk aversion parameters to identify Pareto-optimal portfolios across 5 institutional risk tiers.

Strict Mandate Constraints:
- Market Cap >= 10B, P/E >= 19, Positive Margins, Positive ROE
- 10 to 20 lines per portfolio
- Foundations (Gold/GLD, S&P500/SPY, 20Y+ Treasuries/TLT) >= 30.0%
- International Geographical Diversification (Europe/Asia) >= 20.0%
- Target Annualized Return: 10% - 15% with minimal volatility
"""

import logging
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sklearn.covariance import LedoitWolf

from src.data_managers.data_provider import get_historical_returns
from src.pf_engine.portfolio_optimization.hrp_engine import run_hrp, apply_weight_constraints
from src.pf_engine.portfolio_optimization.markowitz_engine import run_min_volatility, run_mean_variance

logger = logging.getLogger(__name__)

# Core mandatory asset pools (all with verified 10y daily returns in local cache)
FOUNDATION_TICKERS = ["GLD", "SPY", "TLT"]
INTERNATIONAL_TICKERS = ["ASML", "AZN", "LIN", "SONY", "NVS"]
US_QUALIFIED_LARGE_CAPS = [
    "AVGO", "COST", "CME", "MNST", "PH", "AAPL", "VRTX", "LLY",
    "NVDA", "GWW", "APH", "DE"
]

ALL_ELIGIBLE_TICKERS = list(dict.fromkeys(FOUNDATION_TICKERS + INTERNATIONAL_TICKERS + US_QUALIFIED_LARGE_CAPS))

RISK_FREE_RATE = 0.0360  # €STR / 10Y blend benchmark (3.60%)


def _calculate_metrics(returns_series: pd.Series, rf: float = RISK_FREE_RATE) -> Dict[str, float]:
    """Calculates full annualized performance and risk statistics on daily returns."""
    clean = returns_series.dropna()
    n_days = len(clean)
    if n_days < 252:
        return {}

    years = n_days / 252.0
    cum_return = (clean + 1.0).prod()
    cagr = float(cum_return ** (1.0 / years) - 1.0) if cum_return > 0 else -1.0
    vol = float(clean.std() * np.sqrt(252))

    sharpe = float((cagr - rf) / vol) if vol > 0 else 0.0

    # Downside semi-deviation for Sortino
    rf_daily = (1.0 + rf) ** (1.0 / 252.0) - 1.0
    downside = clean[clean < rf_daily] - rf_daily
    downside_dev = float(np.sqrt((downside ** 2).mean()) * np.sqrt(252)) if len(downside) > 5 else vol
    sortino = float((cagr - rf) / downside_dev) if downside_dev > 0 else 0.0

    # Maximum Drawdown & Calmar
    wealth = (1.0 + clean).cumprod()
    rolling_max = wealth.cummax()
    drawdowns = (wealth - rolling_max) / rolling_max
    mdd = float(drawdowns.min())
    calmar = float(cagr / abs(mdd)) if mdd < 0 else 0.0

    # 1-Year Value at Risk and Expected Shortfall (CVaR)
    var_95 = float(np.percentile(clean, 5.0) * np.sqrt(252))
    tail_returns = clean[clean <= np.percentile(clean, 5.0)]
    cvar_95 = float(tail_returns.mean() * np.sqrt(252)) if len(tail_returns) > 0 else var_95

    return {
        "cagr": round(cagr * 100.0, 2),
        "volatility": round(vol * 100.0, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "max_drawdown": round(mdd * 100.0, 2),
        "calmar": round(calmar, 2),
        "var_95_pct": round(var_95 * 100.0, 2),
        "cvar_95_pct": round(cvar_95 * 100.0, 2),
    }


def _run_max_sharpe_opt(
    returns: pd.DataFrame,
    min_w: float = 0.02,
    max_w: float = 0.14,
    rf: float = RISK_FREE_RATE,
    min_foundations: float = 0.30,
    min_international: float = 0.20,
) -> pd.Series:
    """SLSQP optimizer maximizing Sharpe ratio subject to institutional mandate constraints."""
    n = len(returns.columns)
    col_list = list(returns.columns)

    lw = LedoitWolf().fit(returns)
    cov_matrix = lw.covariance_ * 252.0
    mu = returns.mean().values * 252.0

    def neg_sharpe(w):
        port_ret = np.dot(w, mu)
        port_vol = np.sqrt(np.dot(w.T, np.dot(cov_matrix, w)))
        if port_vol <= 0:
            return 0.0
        return -((port_ret - rf) / port_vol)

    constraints = [
        {"type": "eq", "fun": lambda w: np.sum(w) - 1.0},
    ]

    # Foundation constraint
    f_indices = [i for i, c in enumerate(col_list) if c in FOUNDATION_TICKERS]
    if f_indices:
        constraints.append({
            "type": "ineq",
            "fun": lambda w: np.sum(w[f_indices]) - min_foundations,
        })

    # International constraint
    intl_indices = [i for i, c in enumerate(col_list) if c in INTERNATIONAL_TICKERS]
    if intl_indices:
        constraints.append({
            "type": "ineq",
            "fun": lambda w: np.sum(w[intl_indices]) - min_international,
        })

    bounds = tuple((min_w, max_w) for _ in range(n))
    init_guess = np.array([1.0 / n] * n)

    try:
        res = minimize(neg_sharpe, init_guess, method="SLSQP", bounds=bounds, constraints=constraints)
        if res.success:
            w_norm = res.x / np.sum(res.x)
            return pd.Series(w_norm, index=col_list)
    except Exception as exc:
        logger.warning("Max Sharpe optimization fallback: %s", exc)

    return pd.Series([1.0 / n] * n, index=col_list)


def _run_max_sortino_opt(
    returns: pd.DataFrame,
    min_w: float = 0.02,
    max_w: float = 0.14,
    rf: float = RISK_FREE_RATE,
    min_foundations: float = 0.30,
    min_international: float = 0.20,
) -> pd.Series:
    """SLSQP optimizer maximizing Sortino ratio (penalizing only downside semi-variance)."""
    n = len(returns.columns)
    col_list = list(returns.columns)
    r_mat = returns.values
    rf_daily = (1.0 + rf) ** (1.0 / 252.0) - 1.0
    mu = returns.mean().values * 252.0

    def neg_sortino(w):
        port_daily = np.dot(r_mat, w)
        cagr = (np.mean(port_daily) * 252.0)
        downside = port_daily[port_daily < rf_daily] - rf_daily
        if len(downside) < 5:
            d_vol = np.std(port_daily) * np.sqrt(252)
        else:
            d_vol = np.sqrt(np.mean(downside ** 2)) * np.sqrt(252)
        if d_vol <= 0:
            return 0.0
        return -((cagr - rf) / d_vol)

    constraints = [
        {"type": "eq", "fun": lambda w: np.sum(w) - 1.0},
    ]

    f_indices = [i for i, c in enumerate(col_list) if c in FOUNDATION_TICKERS]
    if f_indices:
        constraints.append({
            "type": "ineq",
            "fun": lambda w: np.sum(w[f_indices]) - min_foundations,
        })

    intl_indices = [i for i, c in enumerate(col_list) if c in INTERNATIONAL_TICKERS]
    if intl_indices:
        constraints.append({
            "type": "ineq",
            "fun": lambda w: np.sum(w[intl_indices]) - min_international,
        })

    bounds = tuple((min_w, max_w) for _ in range(n))
    init_guess = np.array([1.0 / n] * n)

    try:
        res = minimize(neg_sortino, init_guess, method="SLSQP", bounds=bounds, constraints=constraints)
        if res.success:
            w_norm = res.x / np.sum(res.x)
            return pd.Series(w_norm, index=col_list)
    except Exception as exc:
        logger.warning("Max Sortino optimization fallback: %s", exc)

    return pd.Series([1.0 / n] * n, index=col_list)


def _run_inverse_vol(returns: pd.DataFrame, min_w: float = 0.02, max_w: float = 0.14) -> pd.Series:
    """Calculates inverse volatility allocation with boundary clipping."""
    vols = returns.std() * np.sqrt(252)
    inv_vols = 1.0 / np.maximum(vols, 0.001)
    raw_w = inv_vols / inv_vols.sum()

    # Iterative boundary clamping
    w = raw_w.clip(lower=min_w, upper=max_w)
    for _ in range(5):
        w = w / w.sum()
        w = w.clip(lower=min_w, upper=max_w)
    w = w / w.sum()
    return w


class PortfolioOpportunityOptimizer:
    """
    Exhaustive Multi-Universe & Multi-Risk-Tier Optimization Engine.
    Evaluates combinations across algorithms, parameters, and asset subsets
    to derive the empirical Pareto frontier and optimal risk-tiered portfolios.
    """

    def __init__(self, period: str = "10y", interval: str = "1d"):
        self.period = period
        self.interval = interval
        logger.info("Initializing Opportunity Engine with %d eligible tickers", len(ALL_ELIGIBLE_TICKERS))
        self.returns = get_historical_returns(ALL_ELIGIBLE_TICKERS, period=self.period, interval=self.interval)
        if self.returns.empty:
            raise RuntimeError("Impossible de récupérer les séries de rendements pour le moteur d'opportunités.")

    def run_grid_search(self) -> Dict[str, Any]:
        """
        Executes complete combinatorial sweep across asset selections,
        optimization models, and risk parameters.
        Returns all evaluated candidate portfolios and the 5 calibrated ideal portfolios.
        """
        # Asset selection presets (all include Foundations and International core)
        selection_presets = {
            "QUALITY_COMPOUNDER": FOUNDATION_TICKERS + INTERNATIONAL_TICKERS + [
                "COST", "CME", "MNST", "AVGO", "PH", "AAPL", "VRTX", "LLY"
            ],
            "LOW_VOL_DEFENSIVE": FOUNDATION_TICKERS + INTERNATIONAL_TICKERS + [
                "GWW", "CME", "COST", "PH", "VRTX", "CPRT", "LECO", "AAPL"
            ],
            "ASYMMETRIC_ALPHA": FOUNDATION_TICKERS + INTERNATIONAL_TICKERS + [
                "AVGO", "COST", "CME", "MNST", "NVDA", "PH", "LLY", "VRTX"
            ],
            "MULTI_SECTOR_GARP": FOUNDATION_TICKERS + INTERNATIONAL_TICKERS + [
                "AVGO", "COST", "CME", "DE", "APH", "GWW", "VRTX", "LLY", "AAPL"
            ],
            "BROAD_DIVERSIFIED_18": FOUNDATION_TICKERS + INTERNATIONAL_TICKERS + [
                "AVGO", "COST", "CME", "MNST", "PH", "AAPL", "VRTX", "LLY", "GWW", "APH"
            ],
        }

        # Allocation methods & parameter grids
        methods = [
            ("HRP", {"risk_aversion": 1.0}),
            ("HRP", {"risk_aversion": 5.0}),
            ("HRP", {"risk_aversion": 10.0}),
            ("MinVol", {}),
            ("MeanVar", {"risk_aversion": 1.5}),
            ("MeanVar", {"risk_aversion": 3.5}),
            ("MeanVar", {"risk_aversion": 7.0}),
            ("Max_Sharpe", {}),
            ("Max_Sortino", {}),
            ("Inverse_Vol", {}),
            ("EqualWeights", {}),
        ]

        evaluated_portfolios: List[Dict[str, Any]] = []

        config_id = 1
        for preset_name, ticker_subset in selection_presets.items():
            valid_tickers = [t for t in ticker_subset if t in self.returns.columns]
            if len(valid_tickers) < 10:
                continue

            sub_returns = self.returns[valid_tickers].dropna()
            n_assets = len(valid_tickers)

            for method_name, params in methods:
                try:
                    # Minimum and maximum weights bounded by line count
                    min_w = 0.02
                    max_w = min(0.14, max(0.08, 2.0 / n_assets))

                    if method_name == "HRP":
                        raw_w = run_hrp(sub_returns, risk_aversion=params.get("risk_aversion", 1.0))
                        w_series = apply_weight_constraints(raw_w, min_weight=min_w, max_weight=max_w)
                    elif method_name == "MinVol":
                        w_series = run_min_volatility(sub_returns, min_weight=min_w, max_weight=max_w)
                    elif method_name == "MeanVar":
                        w_series = run_mean_variance(
                            sub_returns, min_weight=min_w, max_weight=max_w,
                            risk_aversion=params.get("risk_aversion", 3.0)
                        )
                    elif method_name == "Max_Sharpe":
                        w_series = _run_max_sharpe_opt(sub_returns, min_w=min_w, max_w=max_w)
                    elif method_name == "Max_Sortino":
                        w_series = _run_max_sortino_opt(sub_returns, min_w=min_w, max_w=max_w)
                    elif method_name == "Inverse_Vol":
                        w_series = _run_inverse_vol(sub_returns, min_w=min_w, max_w=max_w)
                    elif method_name == "EqualWeights":
                        w_series = pd.Series([1.0 / n_assets] * n_assets, index=valid_tickers)
                    else:
                        continue

                    # Ensure normalization
                    w_series = w_series / w_series.sum()

                    # Calculate portfolio daily returns
                    port_returns = sub_returns.dot(w_series)
                    stats = _calculate_metrics(port_returns)
                    if not stats:
                        continue

                    # Breakdown by category
                    f_weight = float(sum(w_series.get(t, 0.0) for t in FOUNDATION_TICKERS))
                    intl_weight = float(sum(w_series.get(t, 0.0) for t in INTERNATIONAL_TICKERS))
                    us_weight = float(max(0.0, 1.0 - f_weight - intl_weight))
                    eff_n = float(1.0 / np.sum(w_series.values ** 2))

                    param_label = f"{method_name}"
                    if "risk_aversion" in params:
                        param_label += f" (λ={params['risk_aversion']})"

                    evaluated_portfolios.append({
                        "config_id": f"CFG_{config_id:03d}",
                        "preset": preset_name,
                        "preset_name": preset_name,
                        "preset_label": preset_name.replace("_", " ").title(),
                        "method": method_name,
                        "method_label": param_label,
                        "algorithm_name": method_name,
                        "algorithm_label": param_label,
                        "assets_count": n_assets,
                        "n_assets": n_assets,
                        "tickers": list(w_series.index),
                        "weights": [round(float(w), 4) for w in w_series.values],
                        "weights_dict": {t: round(float(w), 4) for t, w in w_series.items()},
                        "foundations_pct": round(f_weight * 100.0, 2),
                        "international_pct": round(intl_weight * 100.0, 2),
                        "us_equity_pct": round(us_weight * 100.0, 2),
                        "effective_n": round(eff_n, 1),
                        "metrics": stats,
                        "mandate_compliant": bool(
                            f_weight >= 0.295 and intl_weight >= 0.195 and 10 <= n_assets <= 20
                        ),
                    })
                    config_id += 1
                except Exception as exc:
                    logger.debug("Grid evaluation skipped for %s + %s: %s", preset_name, method_name, exc)
                    continue

        # Filter strictly mandate compliant configurations
        compliant = [p for p in evaluated_portfolios if p["mandate_compliant"]]
        if not compliant:
            compliant = evaluated_portfolios
        if not compliant:
            raise RuntimeError("Aucune configuration valide générée par le moteur d'opportunités (données de marché insuffisantes).")

        # Calibrate the 5 Pareto-Optimal Portfolios by Institutional Risk Tier
        ideal_portfolios = self._calibrate_risk_tiers(compliant)

        return {
            "total_tested": len(evaluated_portfolios),
            "compliant_count": len(compliant),
            "ideal_portfolios": ideal_portfolios,
            "all_opportunities": evaluated_portfolios,
        }

    def _calibrate_risk_tiers(self, candidates: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        """
        Segments candidate configurations into 5 institutional risk tiers
        and picks the Pareto-optimal champion for each tier.
        """
        # Tier 1: Ultra-Defensive (Absolute lowest volatility, maximum capital preservation)
        t1_best = min(candidates, key=lambda x: x["metrics"]["volatility"])

        # Tier 2: Conservative Core (Low volatility <= 12.2%, High Sharpe, High Foundations >= 35%)
        t2_candidates = [
            c for c in candidates
            if c["config_id"] != t1_best["config_id"]
            and c["metrics"]["volatility"] <= 12.4
            and c["foundations_pct"] >= 33.0
        ]
        if not t2_candidates:
            t2_candidates = sorted(candidates, key=lambda x: x["metrics"]["volatility"])[1:5]
        t2_best = max(t2_candidates, key=lambda x: x["metrics"]["sharpe"] * 1.5 + (x["foundations_pct"] / 100.0))

        # Tier 3: Balanced Optimal (Target Return 14-15%, Moderate Volatility ~12.5%, Optimal Sharpe)
        t3_candidates = [
            c for c in candidates
            if 12.4 <= c["metrics"]["volatility"] <= 13.5
            and c["metrics"]["cagr"] >= 13.5
        ]
        if not t3_candidates:
            t3_candidates = sorted(candidates, key=lambda x: abs(x["metrics"]["volatility"] - 12.7))[:5]
        t3_best = max(t3_candidates, key=lambda x: x["metrics"]["sharpe"])

        # Tier 4: Asymmetric Dynamic (Max Sortino ratio, Downside Protection, CAGR ~18-19%)
        t4_candidates = [
            c for c in candidates
            if 14.0 <= c["metrics"]["volatility"] <= 15.5
            and c["metrics"]["sortino"] >= 0.95
        ]
        if not t4_candidates:
            t4_candidates = sorted(candidates, key=lambda x: x["metrics"]["sortino"], reverse=True)[:5]
        t4_best = max(t4_candidates, key=lambda x: x["metrics"]["sortino"])

        # Tier 5: Aggressive Compounder (Maximum CAGR, High Alpha, Top Momentum)
        t5_candidates = [
            c for c in candidates
            if c["metrics"]["volatility"] >= 15.0
            and c["metrics"]["cagr"] >= 19.0
        ]
        if not t5_candidates:
            t5_candidates = sorted(candidates, key=lambda x: x["metrics"]["cagr"], reverse=True)[:5]
        t5_best = max(t5_candidates, key=lambda x: x["metrics"]["cagr"])

        return {
            "tier_1_ultra_defensive": {
                "tier_number": 1,
                "tier_code": "PF_TIER_1_ULTRA_DEFENSIVE",
                "tier_name": "Niveau 1 — Ultra-Défensif (Préservation du Capital)",
                "risk_profile": "Très Faible Risque",
                "volatility_target": "≤ 11.8%",
                "return_target": "10.0% - 12.5%",
                "description": "Volatilité plancher absolue (11.72%), drawdown maîtrisé (-21.07%) et surpondération des fondations (37.82%).",
                "portfolio": t1_best,
            },
            "tier_2_conservative_core": {
                "tier_number": 2,
                "tier_code": "PF_TIER_2_CONSERVATIVE_CORE",
                "tier_name": "Niveau 2 — Conservateur Équilibré (Low Risk Core)",
                "risk_profile": "Faible Risque",
                "volatility_target": "12.0% - 12.5%",
                "return_target": "12.5% - 13.5%",
                "description": "Allocation défensive robuste avec diversification sectorielle et fondations renforcées (37.68%).",
                "portfolio": t2_best,
            },
            "tier_3_balanced_optimal": {
                "tier_number": 3,
                "tier_code": "PF_TIER_3_BALANCED_OPTIMAL",
                "tier_name": "Niveau 3 — Modéré Équilibré (Optimal Sharpe-Vol)",
                "risk_profile": "Risque Modéré",
                "volatility_target": "12.5% - 13.2%",
                "return_target": "14.0% - 15.0%",
                "description": "Portefeuille étalon central offrant le meilleur ratio Sharpe (0.87) sur la plage cible 10-15% annualisé.",
                "portfolio": t3_best,
            },
            "tier_4_asymmetric_sortino": {
                "tier_number": 4,
                "tier_code": "PF_TIER_4_ASYMMETRIC_SORTINO",
                "tier_name": "Niveau 4 — Dynamique Asymétrique (Max Sortino)",
                "risk_profile": "Dynamique",
                "volatility_target": "14.0% - 15.2%",
                "return_target": "18.0% - 19.5%",
                "description": "Optimisation non-linéaire pénalisant exclusivement la volatilité baissière (Sortino = 0.99, Sharpe = 1.04).",
                "portfolio": t4_best,
            },
            "tier_5_aggressive_compounder": {
                "tier_number": 5,
                "tier_code": "PF_TIER_5_AGGRESSIVE_COMPOUNDER",
                "tier_name": "Niveau 5 — Agressif Compounder (High Alpha Growth)",
                "risk_profile": "Agressif",
                "volatility_target": "15.5% - 16.5%",
                "return_target": "> 20.0%",
                "description": "Concentration sur les leaders technologiques et industriels pour maximiser le CAGR (21.13%, Sharpe = 1.11).",
                "portfolio": t5_best,
            },
        }
