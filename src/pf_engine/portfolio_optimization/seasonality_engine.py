"""
Seasonality and Volatility Budgeting Engine.
Analyzes calendar anomalies, monthly realized volatility, and adjusts portfolio weights
according to historical seasonal risk regimes.
"""

from typing import Any
import numpy as np
import pandas as pd
from datetime import datetime
import logging

from src.data_managers.data_provider import get_historical_returns

logger = logging.getLogger(__name__)

MONTH_NAMES = [
    "Janvier", "Février", "Mars", "Avril", "Mai", "Juin",
    "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"
]


def analyze_asset_seasonality(
    tickers: list[str],
    weights: list[float] | None = None,
    period: str = "10y",
    damping_factor: float = 0.75,
) -> dict[str, Any]:
    """
    Computes 12-month seasonality profile (return, realized volatility, win-rate)
    and derives seasonal volatility-adjusted weights for the current month.
    """
    if not tickers:
        return {"error": "No tickers provided"}

    # Base weights normalized
    n_assets = len(tickers)
    if weights is None or len(weights) != n_assets:
        w_base = np.array([1.0 / n_assets] * n_assets, dtype=float)
    else:
        w_base = np.array(weights, dtype=float)
        w_base /= w_base.sum() if w_base.sum() > 0 else 1.0

    raw_returns = get_historical_returns(tickers, period=period, interval="1d")
    if raw_returns is None or raw_returns.empty:
        # Fallback to equal weights
        return {
            "current_month": datetime.now().month,
            "current_month_name": MONTH_NAMES[datetime.now().month - 1],
            "assets_seasonality": {},
            "adjusted_weights": dict(zip(tickers, w_base.tolist())),
            "seasonal_bias_summary": "Données historiques insuffisantes pour le calcul de saisonnalité."
        }

    available = [t for t in tickers if t in raw_returns.columns]
    returns = raw_returns[available].dropna()

    current_month = datetime.now().month
    current_month_idx = current_month - 1
    current_month_name = MONTH_NAMES[current_month_idx]

    assets_seasonality: dict[str, Any] = {}
    current_month_vols: list[float] = []
    annual_vols: list[float] = []

    for t in tickers:
        if t not in returns.columns or len(returns[t]) < 30:
            # Fallback for asset with missing data
            assets_seasonality[t] = {
                "ticker": t,
                "annual_volatility": 0.15,
                "annual_mean_return": 0.08,
                "monthly_metrics": [
                    {
                        "month": m + 1,
                        "month_name": MONTH_NAMES[m],
                        "mean_return": 0.007,
                        "volatility": 0.15,
                        "positive_months_pct": 55.0,
                    }
                    for m in range(12)
                ],
                "current_month_vol": 0.15,
                "vol_ratio": 1.0,
                "seasonal_score": 0.0,
            }
            current_month_vols.append(0.15)
            annual_vols.append(0.15)
            continue

        s = returns[t]
        s_annual_vol = float(s.std() * np.sqrt(252))
        s_annual_ret = float(s.mean() * 252)

        # Group by calendar month
        by_month = s.groupby(s.index.month)

        monthly_metrics = []
        for m in range(1, 13):
            if m in by_month.groups:
                m_ret = by_month.get_group(m)
                mean_m_ret = float(m_ret.mean() * 21)  # ~21 trading days / month
                m_vol = float(m_ret.std() * np.sqrt(252))
                pos_pct = float((m_ret > 0).mean() * 100) if len(m_ret) > 0 else 50.0
            else:
                mean_m_ret = s_annual_ret / 12.0
                m_vol = s_annual_vol
                pos_pct = 50.0

            monthly_metrics.append({
                "month": m,
                "month_name": MONTH_NAMES[m - 1],
                "mean_return": round(mean_m_ret, 4),
                "volatility": round(m_vol, 4),
                "positive_months_pct": round(pos_pct, 1),
            })

        curr_m_vol = monthly_metrics[current_month_idx]["volatility"]
        # Volatility ratio: annual vol / current month vol
        vol_ratio = (s_annual_vol / curr_m_vol) if curr_m_vol > 0 else 1.0
        # Positive return bias
        curr_m_ret = monthly_metrics[current_month_idx]["mean_return"]
        seasonal_score = round(curr_m_ret / (curr_m_vol / np.sqrt(12) + 1e-6), 2)

        assets_seasonality[t] = {
            "ticker": t,
            "annual_volatility": round(s_annual_vol, 4),
            "annual_mean_return": round(s_annual_ret, 4),
            "monthly_metrics": monthly_metrics,
            "current_month_vol": round(curr_m_vol, 4),
            "vol_ratio": round(vol_ratio, 3),
            "seasonal_score": seasonal_score,
        }
        current_month_vols.append(curr_m_vol)
        annual_vols.append(s_annual_vol)

    # Calculate seasonal risk multiplier
    # Assets with lower seasonal vol or higher seasonal quality get higher weight
    multipliers = []
    for i, t in enumerate(tickers):
        v_curr = current_month_vols[i]
        v_ann = annual_vols[i]
        # Ratio of average vol to current month vol raised to damping factor
        # If current month vol is unusually high, ratio < 1 -> weight dampened
        # If current month vol is lower/calm, ratio > 1 -> weight increased
        ratio = (v_ann / max(v_curr, 0.05)) ** damping_factor
        # Bound multiplier to [0.5, 1.8] to prevent excessive leverage/concentration
        clipped_ratio = float(np.clip(ratio, 0.5, 1.8))
        multipliers.append(clipped_ratio)

    adj_raw = w_base * np.array(multipliers)
    adj_weights = adj_raw / adj_raw.sum()

    weight_comparisons = []
    for i, t in enumerate(tickers):
        base_w = float(w_base[i])
        adj_w = float(adj_weights[i])
        delta = adj_w - base_w
        weight_comparisons.append({
            "ticker": t,
            "base_weight": round(base_w, 4),
            "seasonal_weight": round(adj_w, 4),
            "delta_pct": round(delta * 100, 2),
            "vol_status": "Volatilité modérée (Pondération renforcée)" if delta >= 0.005 else (
                "Volatilité saisonnière élevée (Pondération allégée)" if delta <= -0.005 else "Neutre"
            ),
        })

    # Summary narrative
    top_boosted = max(weight_comparisons, key=lambda x: x["delta_pct"])
    top_reduced = min(weight_comparisons, key=lambda x: x["delta_pct"])
    summary = (
        f"Diagnostic de {current_month_name} : "
        f"{top_boosted['ticker']} bénéficie d'un profil de risque favorable (+{top_boosted['delta_pct']}%), "
        f"tandis que {top_reduced['ticker']} subit un allègement préventif ({top_reduced['delta_pct']}%) "
        f"face aux pics de volatilité historiques de la période."
    )

    return {
        "current_month": current_month,
        "current_month_name": current_month_name,
        "assets_seasonality": assets_seasonality,
        "adjusted_weights": {c["ticker"]: c["seasonal_weight"] for c in weight_comparisons},
        "weight_comparisons": weight_comparisons,
        "seasonal_bias_summary": summary,
    }
