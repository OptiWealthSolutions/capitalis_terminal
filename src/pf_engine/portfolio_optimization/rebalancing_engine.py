"""
Quarterly Rebalancing Simulation and Drift Monitoring Engine.
Compares Buy & Hold performance against systematic quarterly rebalancing.
Provides drift detection, turnover accounting, and actionable rebalancing trade lists.
"""

from typing import Any
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
import logging

from backend.price_history import download as download_history

logger = logging.getLogger(__name__)


def simulate_quarterly_rebalancing(
    tickers: list[str],
    weights: list[float],
    capital: float = 20000.0,
    period: str = "3y",
    fee_bps: float = 5.0,  # 5 basis points (0.05%) transaction cost per rebalance turnover
) -> dict[str, Any]:
    """
    Backtests Buy & Hold vs Systematic Quarterly Rebalancing over historical data.
    Returns daily equity curves, comparative metrics, historical rebalance logs,
    and current drift status with actionable orders.
    """
    if not tickers or not weights or len(tickers) != len(weights):
        raise ValueError("Tickers and weights must be non-empty and of equal length.")

    w_target = np.array(weights, dtype=float)
    w_target /= w_target.sum()

    # 1. Fetch historical prices
    def _download(syms: list[str], p: str) -> pd.DataFrame:
        return download_history(syms, period=p, interval="1d", total_return=True)  # LSE -> yfinance -> DB, never raises

    raw = _download(tickers, period)
    if raw is None or raw.empty:
        raise ValueError("No historical price data returned.")

    if isinstance(raw.columns, pd.MultiIndex):
        closes = raw["Close"].copy()
    else:
        closes = raw[["Close"]].copy() if "Close" in raw else raw
        if len(tickers) == 1:
            closes.columns = tickers

    closes = closes.ffill().dropna(how="all")
    available = [t for t in tickers if t in closes.columns]
    if not available:
        raise ValueError("None of the requested tickers have valid price data.")

    # Realign weights to available tickers
    w_aligned = pd.Series(dict(zip(tickers, w_target))).reindex(available).fillna(0.0)
    w_aligned /= w_aligned.sum()
    closes = closes[available].dropna()

    if len(closes) < 10:
        raise ValueError("Insufficient trading days in historical window.")

    n_days = len(closes)
    dates = [d.strftime("%Y-%m-%d") for d in closes.index]

    # 2. Buy & Hold Simulation
    # At t=0, buy shares = (capital * w_i) / P_{0, i}
    p0 = closes.iloc[0].values
    shares_bh = (capital * w_aligned.values) / p0
    bh_values = (closes.values * shares_bh).sum(axis=1)

    # 3. Quarterly Rebalancing Simulation
    # Detect quarter-end boundary dates
    # A day is a rebalance day if next day is in a different calendar quarter
    quarter_series = closes.index.to_period("Q")
    rebal_indices = []
    for i in range(len(quarter_series) - 1):
        if quarter_series[i] != quarter_series[i + 1]:
            rebal_indices.append(i)

    rebal_values = np.zeros(n_days)
    rebal_values[0] = capital
    current_shares = (capital * w_aligned.values) / p0

    rebalance_events = []
    fee_rate = fee_bps / 10000.0

    for i in range(1, n_days):
        px_i = closes.iloc[i].values
        day_value = float(np.sum(current_shares * px_i))

        if (i - 1) in rebal_indices:
            # Rebalance triggered at close of previous day
            # Target values = day_value * target_weights
            # Calculate turnover
            current_weights = (current_shares * px_i) / day_value if day_value > 0 else w_aligned.values
            turnover = 0.5 * float(np.sum(np.abs(current_weights - w_aligned.values)))
            cost = day_value * turnover * fee_rate
            post_fee_value = max(0.0, day_value - cost)

            # Reallocate
            current_shares = (post_fee_value * w_aligned.values) / px_i
            day_value = post_fee_value

            rebalance_events.append({
                "date": closes.index[i].strftime("%Y-%m-%d"),
                "portfolio_value": round(day_value, 2),
                "turnover_pct": round(turnover * 100, 2),
                "rebalanced_amount": round(day_value * turnover, 2),
                "fee_incurred": round(cost, 2),
            })

        rebal_values[i] = day_value

    # 4. Metrics calculation
    def _metrics(vals: np.ndarray, dates_arr: list[str]) -> dict[str, float]:
        cum = vals / vals[0]
        tot_ret = float(cum[-1] - 1.0)
        ann_ret = float((1.0 + tot_ret) ** (252.0 / len(vals)) - 1.0) if len(vals) >= 20 else tot_ret
        daily_ret = np.diff(vals) / vals[:-1]
        vol = float(np.std(daily_ret) * np.sqrt(252)) if len(daily_ret) > 1 else 0.0
        sharpe = round((ann_ret - 0.035) / vol, 2) if vol > 0 else 0.0
        roll_max = np.maximum.accumulate(vals)
        dd = (vals - roll_max) / roll_max
        max_dd = float(np.min(dd))
        return {
            "total_return_pct": round(tot_ret * 100, 2),
            "annualized_return_pct": round(ann_ret * 100, 2),
            "annualized_volatility_pct": round(vol * 100, 2),
            "sharpe_ratio": sharpe,
            "max_drawdown_pct": round(max_dd * 100, 2),
            "final_value": round(vals[-1], 2),
        }

    bh_metrics = _metrics(bh_values, dates)
    rebal_metrics = _metrics(rebal_values, dates)

    # 5. Current Drift Monitor & Next Rebalance Plan
    # Latest prices and current weights
    latest_px = closes.iloc[-1].values
    curr_portfolio_val = float(np.sum(current_shares * latest_px))
    curr_weights = (current_shares * latest_px) / curr_portfolio_val if curr_portfolio_val > 0 else w_aligned.values

    drift_monitor = []
    total_drift_abs = 0.0
    for idx, t in enumerate(available):
        tgt_w = float(w_aligned.values[idx])
        cur_w = float(curr_weights[idx])
        drift = cur_w - tgt_w
        total_drift_abs += abs(drift)

        target_val = curr_portfolio_val * tgt_w
        current_val = curr_portfolio_val * cur_w
        rebal_diff_val = target_val - current_val
        shares_diff = rebal_diff_val / latest_px[idx] if latest_px[idx] > 0 else 0.0

        drift_monitor.append({
            "ticker": t,
            "current_price": round(float(latest_px[idx]), 2),
            "target_weight_pct": round(tgt_w * 100, 2),
            "current_weight_pct": round(cur_w * 100, 2),
            "drift_pct": round(drift * 100, 2),
            "action": "Acheter" if rebal_diff_val > 10 else ("Vendre" if rebal_diff_val < -10 else "Aligné"),
            "amount_eur": round(abs(rebal_diff_val), 2),
            "shares_adjustment": round(shares_diff, 2),
        })

    # Next quarterly rebalance date calculation
    now = datetime.now()
    curr_q = (now.month - 1) // 3 + 1
    if curr_q == 1:
        next_q_date = datetime(now.year, 3, 31)
    elif curr_q == 2:
        next_q_date = datetime(now.year, 6, 30)
    elif curr_q == 3:
        next_q_date = datetime(now.year, 9, 30)
    else:
        next_q_date = datetime(now.year, 12, 31)

    if next_q_date < now:
        # roll to next quarter
        next_q_date = datetime(now.year + 1, 3, 31) if curr_q == 4 else datetime(now.year, curr_q * 3 + 1, 1)

    days_until_rebalance = max(0, (next_q_date - now).days)

    return {
        "dates": dates,
        "buy_and_hold_values": [round(v, 2) for v in bh_values.tolist()],
        "rebalanced_values": [round(v, 2) for v in rebal_values.tolist()],
        "buy_and_hold_metrics": bh_metrics,
        "rebalanced_metrics": rebal_metrics,
        "rebalance_events": rebalance_events,
        "drift_monitor": drift_monitor,
        "total_drift_pct": round((total_drift_abs / 2.0) * 100, 2),
        "next_rebalance_date": next_q_date.strftime("%Y-%m-%d"),
        "days_until_next_rebalance": days_until_rebalance,
        "rebalancing_benefit_pct": round(rebal_metrics["total_return_pct"] - bh_metrics["total_return_pct"], 2),
        "volatility_reduction_pct": round(bh_metrics["annualized_volatility_pct"] - rebal_metrics["annualized_volatility_pct"], 2),
    }
