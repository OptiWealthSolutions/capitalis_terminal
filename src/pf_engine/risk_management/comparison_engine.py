"""
Portfolio Multi-Comparison Engine for CAPITALIS V2.
Computes vectorized risk-return metrics, downside tail risk, Monte Carlo simulation
distributions, and Ornstein-Uhlenbeck mean-reversion parameters across multiple portfolios.
"""

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.core import config as settings
from src.data_managers.data_provider import get_historical_returns
from src.pf_engine.risk_management.monte_carlo_simulation import (
    calculate_var_cvar_simple,
    run_monte_carlo_portfolio,
)
from src.pf_engine.risk_management.ornstein_uhlenbeck import calibrate_ornstein_uhlenbeck

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent.parent
_MARKET_DB_PATH = ROOT / "data" / "data_base_MarketData.db"
_TRACKER_DB_PATH = ROOT / "data" / "tracker_v2.db"
_PF_DB_PATH = ROOT / "data" / "portfolios_v2.db"


_TICKER_ALIAS_MAP = {
    "BRK.B": "BRK-B",
    "BRK B": "BRK-B",
    "BRK.A": "BRK-A",
    "BF.B": "BF-B",
    "VUAA": "VUAA.DE",
    "SGLD": "SGLD.L",
    "DTLE": "2B78.DE",
    "RMS": "RMS.PA",
    "ASML": "ASML.AS",
}


def _norm_cmp_ticker(t: str) -> str:
    s = str(t or "").upper().strip()
    return _TICKER_ALIAS_MAP.get(s, s)


def _get_available_portfolios(user_ids: List[str]) -> List[Dict[str, Any]]:
    """Retrieves the distinct portfolios owned by `user_ids` across tracker and optimizer databases."""
    available = {}
    if not user_ids:
        return []
    owner_sql = f"user_id IN ({','.join('?' * len(user_ids))})"

    # 1. First read metadata & methods from portfolios_v2.db
    methods_map = {}
    weights_map = {}
    if _PF_DB_PATH.exists():
        try:
            with sqlite3.connect(str(_PF_DB_PATH)) as conn:
                rows = conn.execute(
                    f"SELECT DISTINCT name, tickers, weights, capital, method FROM portfolios WHERE {owner_sql}",
                    user_ids,
                ).fetchall()
                for name, t_str, w_str, cap, meth in rows:
                    methods_map[name] = meth or "EqualWeights"
                    try:
                        weights_map[name] = (json.loads(t_str), json.loads(w_str))
                    except Exception:
                        pass
        except Exception as exc:
            logger.warning("Error reading portfolios_v2.db: %s", exc)

    # 2. From tracker_v2.db
    if _TRACKER_DB_PATH.exists():
        try:
            with sqlite3.connect(str(_TRACKER_DB_PATH)) as conn:
                rows = conn.execute(
                    f"SELECT DISTINCT name, data FROM tracker_portfolios WHERE {owner_sql}", user_ids
                ).fetchall()
                for name, data_str in rows:
                    if name not in available:
                        try:
                            d = json.loads(data_str)
                            meth = methods_map.get(name, "EqualWeights")
                            available[name] = {
                                "id": d.get("portfolio_id", name),
                                "name": name,
                                "source": "tracker",
                                "capital": float(d.get("capital", 20000.0)),
                                "positions": d.get("positions", []),
                                "method": meth,
                            }
                            if name in weights_map:
                                available[name]["tickers"] = weights_map[name][0]
                                available[name]["weights"] = weights_map[name][1]
                        except Exception:
                            pass
        except Exception as exc:
            logger.warning("Error reading tracker_v2.db: %s", exc)

    # 3. Add any portfolios only in portfolios_v2.db
    if _PF_DB_PATH.exists():
        try:
            with sqlite3.connect(str(_PF_DB_PATH)) as conn:
                rows = conn.execute(
                    f"SELECT DISTINCT name, tickers, weights, capital, method FROM portfolios WHERE {owner_sql}",
                    user_ids,
                ).fetchall()
                for name, t_str, w_str, cap, meth in rows:
                    if name not in available:
                        try:
                            available[name] = {
                                "id": name,
                                "name": name,
                                "source": "optimizer",
                                "capital": float(cap or 20000.0),
                                "tickers": json.loads(t_str),
                                "weights": json.loads(w_str),
                                "method": meth or "EqualWeights",
                            }
                        except Exception:
                            pass
        except Exception as exc:
            logger.warning("Error reading portfolios_v2.db: %s", exc)

    return list(available.values())


def _load_prices_from_db(tickers: List[str]) -> pd.DataFrame:
    """Loads clean closing prices from local market data DB with fallback."""
    if not _MARKET_DB_PATH.exists() or len(tickers) == 0:
        return pd.DataFrame()

    try:
        with sqlite3.connect(str(_MARKET_DB_PATH)) as conn:
            placeholders = ",".join(["?"] * len(tickers))
            q = f"""
                SELECT ticker, timestamp, close, adj_close 
                FROM market_data 
                WHERE ticker IN ({placeholders})
                  AND (close > 0 OR adj_close > 0)
                ORDER BY timestamp ASC
            """
            df_raw = pd.read_sql_query(q, conn, params=tickers)
        if df_raw.empty:
            return pd.DataFrame()

        df_raw["price"] = np.where(
            df_raw["adj_close"] > 0, df_raw["adj_close"], df_raw["close"]
        )
        piv = df_raw.pivot(index="timestamp", columns="ticker", values="price").ffill().dropna()
        return piv
    except Exception as exc:
        logger.warning("Local market data load failed: %s", exc)
        return pd.DataFrame()


def build_portfolio_comparison(
    user_ids: List[str],
    portfolio_ids: Optional[List[str]] = None,
    benchmark_symbol: str = "SPY",
    horizon_days: int = 252,
    n_simulations: int = 500,
    risk_free_rate: float = 0.035,
) -> Dict[str, Any]:
    """
    Computes synchronized comparison matrix across requested portfolios.
    Returns:
    - portfolios: list of detailed metrics, simulation quantiles, and equity curves.
    - available_portfolios: list of all selectable portfolio IDs/names.
    """
    all_pfs = _get_available_portfolios(user_ids)
    avail_summary = [{"id": p["name"], "name": p["name"]} for p in all_pfs]

    if portfolio_ids and len(portfolio_ids) > 0:
        target_names = set(str(pid).strip() for pid in portfolio_ids)
        selected_pfs = [p for p in all_pfs if p["name"] in target_names or p["id"] in target_names]
    else:
        # Default: select all non-import portfolios or top 6
        selected_pfs = [p for p in all_pfs if "import" not in p["name"].lower() and p["name"] != "test"]
        if not selected_pfs:
            selected_pfs = all_pfs[:6]

    if not selected_pfs:
        return {"portfolios": [], "available_portfolios": avail_summary}

    # 1. Collect all tickers needed across selected portfolios + benchmark
    needed_tickers = set()
    needed_tickers.add(benchmark_symbol)

    pf_configs = []
    for p in selected_pfs:
        name = p["name"]
        capital = float(p.get("capital", 20000.0))
        t_list = []
        w_list = []
        method = p.get("method", "EqualWeights")

        if "positions" in p and len(p["positions"]) > 0:
            for pos in p["positions"]:
                t = _norm_cmp_ticker(pos.get("ticker", ""))
                if t and "/" not in t:
                    t_list.append(t)
                    w = float(pos.get("weight") or 0.0)
                    if w <= 0:
                        sh = float(pos.get("shares") or 0.0)
                        ep = float(pos.get("entry_price") or 0.0)
                        w = max(sh * ep, 1e-4)
                    w_list.append(w)
            w_sum = sum(w_list)
            if w_sum > 0:
                w_list = [w / w_sum for w in w_list]
            elif t_list:
                w_list = [1.0 / len(t_list)] * len(t_list)
        elif "tickers" in p:
            t_list = [_norm_cmp_ticker(t) for t in p["tickers"] if t and "/" not in str(t)]
            raw_w = p.get("weights", [])
            if len(raw_w) == len(p["tickers"]) and sum(raw_w) > 0:
                kept_w = [w for t, w in zip(p["tickers"], raw_w) if t and "/" not in str(t)]
                w_sum = sum(kept_w)
                w_list = [w / w_sum for w in kept_w] if w_sum > 0 else [1.0 / len(t_list)] * len(t_list)
            elif t_list:
                w_list = [1.0 / len(t_list)] * len(t_list)

        if len(t_list) > 0:
            needed_tickers.update(t_list)
            pf_configs.append({
                "id": p.get("id", name),
                "name": name,
                "capital": capital,
                "tickers": t_list,
                "weights": w_list,
                "method": method,
            })

    # 2. Extract price history (primary provider chain: LSE -> Yahoo -> DB, with DB fallback for gaps)
    all_tickers_list = list(needed_tickers)
    prices_df = pd.DataFrame()
    try:
        from backend.price_history import download as download_history
        raw = download_history(all_tickers_list, period="5y", interval="1d", total_return=True)
        if raw is not None and not raw.empty:
            prices_df = raw["Close"].copy() if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]].copy()
            if len(all_tickers_list) == 1 and "Close" in prices_df.columns:
                prices_df.columns = all_tickers_list
    except Exception as exc:
        logger.warning("Comparison price_history fetch failed (%s), falling back to DB", exc)

    missing_px = [t for t in all_tickers_list if t not in prices_df.columns or prices_df[t].dropna().shape[0] < 30]
    if missing_px:
        db_df = _load_prices_from_db(missing_px)
        if not db_df.empty:
            db_df.index = pd.to_datetime(db_df.index)
            prices_df = prices_df.join(db_df[[c for c in db_df.columns if c not in prices_df.columns]], how="outer")

    if prices_df.empty:
        return {"portfolios": [], "available_portfolios": avail_summary, "n_trading_days": 0, "benchmark": benchmark_symbol}

    prices_df.index = pd.to_datetime(prices_df.index)
    prices_df = prices_df.sort_index().ffill()

    # Benchmark return series for beta
    bench_rets_series = pd.Series(dtype=float)
    if benchmark_symbol in prices_df.columns:
        b_px = prices_df[benchmark_symbol].dropna()
        if len(b_px) >= 2:
            bench_rets_series = b_px.pct_change().dropna()

    comparison_results = []
    max_n_days = 0

    for cfg in pf_configs:
        t_sub = cfg["tickers"]
        w_sub = cfg["weights"]
        cap = cfg["capital"]

        # Intersect with available columns and compute returns for this portfolio's own valid window
        avail = [t for t in t_sub if t in prices_df.columns and prices_df[t].dropna().shape[0] >= 20]
        if not avail:
            continue

        sub_px = prices_df[avail].dropna(how="any")
        if len(sub_px) < 20:
            sub_px = prices_df[avail].ffill().bfill().dropna(how="any")
        rets_sub = sub_px.pct_change().dropna()
        n_days = len(rets_sub)
        if n_days < 5:
            continue
        max_n_days = max(max_n_days, n_days)

        w_aligned = np.array([w_sub[t_sub.index(t)] for t in avail], dtype=float)
        w_tot = w_aligned.sum()
        if w_tot <= 0:
            w_aligned = np.ones(len(avail)) / len(avail)
        else:
            w_aligned /= w_tot

        # Portfolio daily return series
        sub_rets_matrix = rets_sub.values
        port_daily = sub_rets_matrix @ w_aligned

        # Realized performance metrics
        cum_growth = np.cumprod(1 + port_daily)
        total_ret = float(cum_growth[-1] - 1.0)
        cagr = float((1 + total_ret) ** (252.0 / max(n_days, 1)) - 1.0)
        vol = float(np.std(port_daily) * np.sqrt(252.0))
        sharpe = (cagr - risk_free_rate) / vol if vol > 0 else 0.0

        cum_max = np.maximum.accumulate(cum_growth)
        drawdowns = (cum_growth - cum_max) / cum_max
        max_dd = float(np.min(drawdowns))
        calmar = cagr / abs(max_dd) if abs(max_dd) > 0 else 0.0

        neg_daily = port_daily[port_daily < 0]
        down_vol = float(np.std(neg_daily) * np.sqrt(252.0)) if len(neg_daily) > 0 else vol
        sortino = (cagr - risk_free_rate) / down_vol if down_vol > 0 else 0.0

        # Beta vs benchmark (aligned on common dates)
        common_idx = rets_sub.index.intersection(bench_rets_series.index)
        if len(common_idx) >= 20:
            p_al = rets_sub.loc[common_idx].values @ w_aligned
            b_al = bench_rets_series.loc[common_idx].values
            var_b = float(np.var(b_al))
            cov_pb = float(np.cov(p_al, b_al)[0, 1])
            beta = float(cov_pb / var_b) if var_b > 0 else 1.0
        else:
            beta = 1.0

        # Downside Risk: Historical 1-day VaR/CVaR 95% scaled to 1Y
        var_1d_pct = float(np.percentile(port_daily, 5))
        tail_losses = port_daily[port_daily <= var_1d_pct]
        cvar_1d_pct = float(np.mean(tail_losses)) if len(tail_losses) > 0 else var_1d_pct

        var_95_pct = float(abs(var_1d_pct) * np.sqrt(252.0))
        cvar_95_pct = float(abs(cvar_1d_pct) * np.sqrt(252.0))
        var_95_eur = round(cap * var_95_pct, 2)
        cvar_95_eur = round(cap * cvar_95_pct, 2)

        # Monte Carlo 252-day Simulation
        mu_vec = rets_sub.mean().values * 252.0
        cov_mat = rets_sub.cov().values * 252.0
        try:
            mc_df = run_monte_carlo_portfolio(
                initial_capital=cap,
                weights=w_aligned,
                mu_vec=mu_vec,
                cov_matrix=cov_mat,
                horizon_days=horizon_days,
                n_simulations=n_simulations,
            )
            final_vals = mc_df.iloc[-1].values
            mc_expected = round(float(np.mean(final_vals)), 2)
            mc_p5 = round(float(np.percentile(final_vals, 5)), 2)
            mc_p50 = round(float(np.percentile(final_vals, 50)), 2)
            mc_p95 = round(float(np.percentile(final_vals, 95)), 2)
        except Exception as mc_err:
            logger.warning("Monte Carlo failed for %s: %s", cfg["name"], mc_err)
            mc_expected = round(cap * (1 + cagr), 2)
            mc_p5 = round(cap * (1 + cagr - 1.645 * vol), 2)
            mc_p50 = round(cap * (1 + cagr), 2)
            mc_p95 = round(cap * (1 + cagr + 1.645 * vol), 2)

        # Ornstein-Uhlenbeck calibration
        ou_params = calibrate_ornstein_uhlenbeck(port_daily)
        ou_half_life = round(float(ou_params.get("half_life_days", 50.0)), 1)
        ou_theta = round(float(ou_params.get("theta", 2.0)), 4)
        ou_g = round(float(ou_params.get("g", cagr)), 4)

        # Equity curve sampling (normalize base 100.0, sample max 80 points)
        sample_step = max(1, len(cum_growth) // 80)
        dates_list = [str(d)[:10] for d in rets_sub.index]
        curve = [
            {"date": dates_list[i], "value": round(float(cum_growth[i]) * 100.0, 2)}
            for i in range(0, len(cum_growth), sample_step)
        ]
        if curve[-1]["date"] != dates_list[-1]:
            curve.append({"date": dates_list[-1], "value": round(float(cum_growth[-1]) * 100.0, 2)})

        comparison_results.append({
            "id": cfg["id"],
            "name": cfg["name"],
            "method": cfg["method"],
            "asset_count": len(avail),
            "capital": cap,
            "cash_reserve_eur": round(cap * 0.10, 2),
            "invested_capital_eur": round(cap * 0.90, 2),
            "metrics": {
                "cagr_pct": round(cagr * 100.0, 2),
                "volatility_pct": round(vol * 100.0, 2),
                "sharpe_ratio": round(sharpe, 3),
                "sortino_ratio": round(sortino, 3),
                "max_drawdown_pct": round(max_dd * 100.0, 2),
                "calmar_ratio": round(calmar, 3),
                "beta": round(beta, 3),
                "var_95_pct": round(var_95_pct * 100.0, 2),
                "var_95_eur": var_95_eur,
                "cvar_95_pct": round(cvar_95_pct * 100.0, 2),
                "cvar_95_eur": cvar_95_eur,
            },
            "simulations": {
                "mc_expected_value": mc_expected,
                "mc_p5": mc_p5,
                "mc_p50": mc_p50,
                "mc_p95": mc_p95,
                "ou_half_life_days": ou_half_life,
                "ou_theta": ou_theta,
                "ou_drift_g": round(ou_g * 100.0, 2),
            },
            "equity_curve": curve,
        })

    return {
        "portfolios": comparison_results,
        "available_portfolios": avail_summary,
        "n_trading_days": max_n_days,
        "benchmark": benchmark_symbol,
    }
