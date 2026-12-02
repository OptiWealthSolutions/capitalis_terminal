"""
Portfolio optimization and risk management router.
Endpoints: optimize, monte-carlo, stress-test, portfolio CRUD.
"""

import json
import sys
import logging
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf
from fastapi import APIRouter, HTTPException, Depends
from ..auth.jwt_handler import get_current_user, owner_ids
from ..plan_gate import check_optimization_method, check_portfolio_count
from ..database import db_context
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.pf_engine.portfolio_optimization.portfolio_optimizer import Portfolio
from src.pf_engine.portfolio_optimization.hrp_engine import post_process_weights
from src.pf_engine.portfolio_optimization.seasonality_engine import analyze_asset_seasonality
from src.pf_engine.portfolio_optimization.rebalancing_engine import simulate_quarterly_rebalancing
from src.pf_engine.portfolio_optimization.entry_price_engine import find_ideal_entry_prices
from src.pf_engine.risk_management.monte_carlo_simulation import (
    run_monte_carlo_portfolio,
    calculate_var_cvar_simple,
)
from src.pf_engine.risk_management.ornstein_uhlenbeck import run_ornstein_uhlenbeck_simulation
from src.pf_engine.risk_management.roadmap_engine import build_portfolio_roadmap
from src.pf_engine.risk_management.comparison_engine import build_portfolio_comparison
from src.pf_engine.risk_management.stress_tester import run_comprehensive_stress_test, get_predefined_scenarios
from ..schemas.portfolio import (
    OptimizationRequest, MonteCarloRequest, PerformanceRequest,
    SeasonalityRequest, RebalanceSimRequest, IdealEntryPriceRequest,
    OrnsteinUhlenbeckRequest, PortfolioRoadmapRequest, UpdateEntryPointsRequest,
    PortfolioComparisonRequest, OpportunityGridRequest, ApplyIdealPortfoliosRequest,
    StressTestRequest
)
from ..cache.memory_cache import cache
from ..price_history import download as download_history
from .. import lse_client

# ---------------------------------------------------------------------------
# DB paths (SQLite dev mode) — ignored when DATABASE_URL is set
# ---------------------------------------------------------------------------
_PF_DB_PATH      = ROOT / "data" / "portfolios_v2.db"
_TRACKER_DB_PATH = ROOT / "data" / "tracker_v2.db"


def _init_pf_db() -> None:
    with db_context(_PF_DB_PATH) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS portfolios (
                id         TEXT PRIMARY KEY,
                user_id    TEXT NOT NULL DEFAULT '',
                name       TEXT NOT NULL,
                tickers    TEXT NOT NULL,
                weights    TEXT NOT NULL,
                capital    REAL NOT NULL,
                method     TEXT NOT NULL DEFAULT 'EqualWeights',
                created_at TEXT DEFAULT (datetime('now')),
                UNIQUE(user_id, name)
            )
        """)


def _init_tracker_db() -> None:
    with db_context(_TRACKER_DB_PATH) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS tracker_portfolios (
                id         TEXT PRIMARY KEY,
                user_id    TEXT NOT NULL,
                name       TEXT NOT NULL,
                data       TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now')),
                UNIQUE(user_id, name)
            )
        """)


_init_pf_db()
_init_tracker_db()

logger = logging.getLogger(__name__)
router = APIRouter()

_YFINANCE_TICKER_MAP = {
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

# Maps frontend method names to Portfolio.Optimize() accepted values
_METHOD_MAP: dict[str, str] = {
    "HRP": "HRP",
    "MeanVar": "MeanVar",
    "MinVol": "MinVol",
    "EqualWeights": "EqualWeights",
    # Legacy aliases
    "Markowitz": "MeanVar",
    "Max_Sharpe": "HRP",
    "Min_Vol": "MinVol",
    "Risk_Parity": "EqualWeights",
}


def _sanitize_tickers(tickers: list[str]) -> list[str]:
    return [_YFINANCE_TICKER_MAP.get(t, t) for t in tickers]


def _in_clause(ids: list[str]) -> str:
    return ",".join("?" * len(ids))


def _find_owned(conn, table: str, cols: str, ref: str, ids: list[str]):
    """Resolve a portfolio by id or name, restricted to rows owned by `ids`."""
    return conn.execute(
        f"SELECT {cols} FROM {table} WHERE (id = ? OR name = ?) AND user_id IN ({_in_clause(ids)})",
        (ref, ref, *ids),
    ).fetchone()


def _assert_tracker_id_free(conn, portfolio_id: str, ids: list[str]) -> None:
    """Tracker ids are global primary keys: refuse writes that target another tenant's row."""
    row = conn.execute(
        f"SELECT 1 FROM tracker_portfolios WHERE id = ? AND user_id NOT IN ({_in_clause(ids)})",
        (portfolio_id, *ids),
    ).fetchone()
    if row:
        raise HTTPException(status_code=404, detail="Portfolio not found.")


# ---------------------------------------------------------------------------
# POST /portfolio/optimize
# ---------------------------------------------------------------------------
@router.post("/optimize")
def optimize_portfolio(req: OptimizationRequest, current_user: dict = Depends(get_current_user)) -> Any:
    """
    Runs portfolio optimization (HRP, Markowitz, Max Sharpe, Min Vol, Risk Parity).
    Returns weights, allocation in base currency, and key risk metrics.
    """
    engine_method = _METHOD_MAP.get(req.method, req.method)
    # Enforce plan-level method access (raises 402 if not allowed)
    check_optimization_method(current_user["sub"], engine_method)

    tickers = _sanitize_tickers(req.tickers)

    # Expand TOP20 placeholder using configurable top_scored_pct
    if "TOP20" in tickers or "TOP_20_SCORED" in tickers:
        tickers = [t for t in tickers if t not in ("TOP20", "TOP_20_SCORED")]
        try:
            from src.core.config import FINAL_SCORED_PATH
            df_scored = pd.read_csv(FINAL_SCORED_PATH)
            if not df_scored.empty and "Ticker" in df_scored.columns:
                df_scored = df_scored.sort_values(by="Total_Score", ascending=False)
                n = max(2, int(len(df_scored) * req.top_scored_pct / 100))
                tickers = tickers + df_scored.head(n)["Ticker"].tolist()
        except Exception as e:
            logger.warning("TOP scored expansion failed: %s", e)

    tickers = list(dict.fromkeys(tickers))  # deduplicate, preserve order
    if len(tickers) < 2:
        raise HTTPException(status_code=422, detail="Need at least 2 valid tickers after scorer expansion.")

    cache_key = f"pf_opt_{'-'.join(sorted(tickers))}_{req.method}_{req.capital}_{req.min_weight}_{req.max_weight}_{req.risk_aversion}_{req.max_assets}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    try:
        portfolio = Portfolio(
            tickers=tickers,
            capital=req.capital,
            min_weight=req.min_weight,
            max_weight=req.max_weight,
            risk_aversion=req.risk_aversion,
            max_assets=req.max_assets,
        )
        weights = portfolio.Optimize(method=engine_method)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.error("Portfolio optimization error: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Optimization engine failed.")

    if weights is None or len(weights) == 0:
        raise HTTPException(status_code=422, detail="Optimizer returned empty weights. Check ticker validity.")

    processed = post_process_weights(
        weights,
        None,  # no sector constraints in this context
        max_asset_weight=req.max_weight,
        min_weight=req.min_weight,
    )

    # Use the actual tickers from the portfolio (TOP20 may have been expanded,
    # and some tickers may have been dropped due to missing price data).
    # req.tickers / tickers still contains the literal "TOP20" placeholder —
    # never use it to build the response after this point.
    effective_tickers = processed.index.tolist()

    allocation = {t: round(w * req.capital, 2) for t, w in processed.items()}
    weights_dict = {t: round(w, 6) for t, w in processed.items()}

    # Portfolio-level metrics
    # Align weights with the returns columns — processed is indexed by
    # effective_tickers which matches portfolio.returns columns exactly.
    daily_rets: pd.DataFrame = portfolio.returns
    # Reindex processed to match returns columns in case order differs
    processed_aligned = processed.reindex(daily_rets.columns).fillna(0.0)
    processed_aligned /= processed_aligned.sum()
    w_arr = processed_aligned.values
    mu_vec = portfolio.mu.reindex(daily_rets.columns).fillna(0.0).values
    cov = daily_rets.cov().values * 252
    port_ret = float(np.dot(w_arr, mu_vec))
    port_vol = float(np.sqrt(w_arr @ cov @ w_arr))
    sharpe = (port_ret - 0.04) / port_vol if port_vol > 0 else 0.0

    # Portfolio daily returns series
    port_daily = daily_rets.values @ w_arr
    ann_factor = np.sqrt(252)

    # Sortino — downside deviation only
    downside = port_daily[port_daily < 0]
    downside_dev = float(np.std(downside) * ann_factor) if len(downside) > 5 else port_vol
    sortino = (port_ret - 0.04) / downside_dev if downside_dev > 0 else 0.0

    # Calmar — annual return / max drawdown (absolute)
    cum = (1 + pd.Series(port_daily)).cumprod()
    rolling_max = cum.cummax()
    max_dd = float(((cum - rolling_max) / rolling_max).min())
    calmar = (port_ret / abs(max_dd)) if max_dd < 0 else 0.0

    # Beta vs S&P 500: estimate from cached portfolio returns against SP500 proxy
    # Avoid live yfinance call here — it blocks under rate limiting.
    beta = 0.0
    try:
        # Use the SP500 cached file if it exists
        import glob as _glob
        sp_files = sorted(_glob.glob(str(ROOT / "data" / "cache" / "logreturns_*GSPC*")))
        if sp_files:
            sp_rets = pd.read_csv(sp_files[-1], index_col="Date", parse_dates=True).iloc[:, 0]
            common = daily_rets.index.intersection(sp_rets.index)
            if len(common) > 30:
                p_aligned = daily_rets.loc[common].values @ w_arr
                m_aligned = sp_rets.loc[common].values
                cov_pm = float(np.cov(p_aligned, m_aligned)[0, 1])
                var_m = float(np.var(m_aligned))
                beta = cov_pm / var_m if var_m > 0 else 0.0
    except Exception:
        pass

    # Sector / country diversification
    # Step 1: load from CSV cache (final_scored_assets > screened_assets)
    sectors: dict[str, float] = {}
    countries: dict[str, float] = {}
    _meta: dict[str, dict] = {}
    for _meta_path in [ROOT / "data" / "equity_scored.csv",
                       ROOT / "data" / "final_scored_assets.csv",
                       ROOT / "data" / "screened_assets.csv"]:
        if _meta_path.exists():
            try:
                _raw_meta = pd.read_csv(_meta_path)
                _wanted = ["Ticker", "Sector", "Country"]
                _cols = [c for c in _wanted if c in _raw_meta.columns]
                _df_meta = _raw_meta[_cols].dropna(subset=["Ticker"])
                for _, row in _df_meta.iterrows():
                    t = str(row["Ticker"]).strip()
                    if t and t not in _meta:
                        _meta[t] = row.to_dict()
            except Exception:
                pass

    # Step 2: identify tickers with missing sector/country — fetch via yfinance
    import concurrent.futures as _cf

    _unknown_syms = [
        str(sym) for sym in processed.index
        if not (_meta.get(str(sym), {}).get("Sector") or "").strip()
        or not (_meta.get(str(sym), {}).get("Country") or "").strip()
        or (_meta.get(str(sym), {}).get("Sector") or "").strip() in ("Unknown", "nan")
        or (_meta.get(str(sym), {}).get("Country") or "").strip() in ("Unknown", "nan")
    ]

    _ETF_MAP: dict[str, tuple[str, str]] = {
        "GLD": ("Matières Premières (Or)", "Global"),
        "IAU": ("Matières Premières (Or)", "Global"),
        "SPY": ("ETF Actions (S&P 500)", "United States"),
        "QQQ": ("ETF Actions (Nasdaq 100)", "United States"),
        "VTI": ("ETF Actions (Total US)", "United States"),
        "VEA": ("ETF Actions (Monde Développé)", "International"),
        "IWM": ("ETF Actions (Small-Caps US)", "United States"),
        "BND": ("ETF Obligations (Total US Bond)", "United States"),
        "TLT": ("ETF Obligations (Trésor US 20Y+)", "United States"),
        "IEF": ("ETF Obligations (Trésor US 7-10Y)", "United States"),
        "SHY": ("ETF Obligations (Trésor US 1-3Y)", "United States"),
    }

    if _unknown_syms:
        def _lookup_yf(sym: str) -> tuple[str, str, str]:
            if sym in _ETF_MAP:
                return sym, _ETF_MAP[sym][0], _ETF_MAP[sym][1]
            prof = lse_client.company_profile(sym)  # LSE first, {} when unset / not covered
            if prof.get("sector") and prof.get("country"):
                return sym, prof["sector"], prof["country"]
            try:
                from ..yf_safe import safe_ticker_info
                info = safe_ticker_info(sym, cache_fallback=True) or {}
                if info.get("quoteType") == "ETF":
                    cat = info.get("category") or "Index"
                    return sym, f"ETF {cat}", (info.get("country") or "Global")
                return sym, (info.get("sector") or "Unknown"), (info.get("country") or "Unknown")
            except Exception:
                return sym, "Unknown", "Unknown"
        with _cf.ThreadPoolExecutor(max_workers=10) as _pool:
            for sym, sec, cty in _pool.map(_lookup_yf, _unknown_syms):
                if sym not in _meta:
                    _meta[sym] = {}
                if not (_meta[sym].get("Sector") or "").strip() or (_meta[sym].get("Sector") or "Unknown") in ("Unknown", "nan"):
                    _meta[sym]["Sector"] = sec
                if not (_meta[sym].get("Country") or "").strip() or (_meta[sym].get("Country") or "Unknown") in ("Unknown", "nan"):
                    _meta[sym]["Country"] = cty

    # Step 3: aggregate weighted sector/country
    for sym, weight in processed.items():
        info = _meta.get(sym, {})
        sector  = (str(info.get("Sector",  "") or "")).strip() or "Unknown"
        country = (str(info.get("Country", "") or "")).strip() or "Unknown"
        if sector  == "nan": sector  = "Unknown"
        if country == "nan": country = "Unknown"
        sectors[sector]    = sectors.get(sector, 0.0)   + weight
        countries[country] = countries.get(country, 0.0) + weight

    result = {
        "method": req.method,
        "tickers": effective_tickers,
        "weights": weights_dict,
        "allocation_eur": allocation,
        "metrics": {
            "expected_annual_return": round(port_ret, 4),
            "annual_volatility": round(port_vol, 4),
            "sharpe_ratio": round(sharpe, 4),
            "sortino_ratio": round(sortino, 4),
            "calmar_ratio": round(calmar, 4),
            "max_drawdown": round(max_dd, 4),
            "beta": round(beta, 4),
        },
        "diversification": {
            "sectors":   {k: round(v, 4) for k, v in sectors.items()},
            "countries": {k: round(v, 4) for k, v in countries.items()},
        },
    }
    cache.set(cache_key, result, ttl=600)
    return result


# ---------------------------------------------------------------------------
# POST /portfolio/monte-carlo
# ---------------------------------------------------------------------------
@router.post("/monte-carlo")
def run_monte_carlo(req: MonteCarloRequest, current_user: dict = Depends(get_current_user)) -> Any:
    """
    Monte Carlo simulation with Cholesky decomposition on correlated GBM paths.
    Returns percentile paths (P5, P25, P50, P75, P95) and VaR/CVaR metrics.
    """
    from ..plan_gate import get_limits, get_plan_for_user
    plan = get_plan_for_user(current_user["sub"])
    if not get_limits(plan).get("monte_carlo", False):
        raise HTTPException(status_code=402, detail=f"Monte Carlo requires Pro or higher (current plan: {plan}).")
    tickers = _sanitize_tickers(req.tickers)
    if len(tickers) != len(req.weights):
        raise HTTPException(status_code=422, detail="tickers and weights must have equal length.")

    w_arr = np.array(req.weights, dtype=float)
    if not np.isclose(w_arr.sum(), 1.0, atol=1e-3):
        raise HTTPException(status_code=422, detail=f"Weights must sum to 1.0 (got {w_arr.sum():.4f}).")

    try:
        from src.data_managers.data_provider import get_historical_returns
        returns_raw = get_historical_returns(tickers, period="10y", interval="1d")
        if returns_raw is None or returns_raw.empty:
            raise ValueError("No returns data available for the requested tickers.")

        available = [t for t in tickers if t in returns_raw.columns]
        valid_cols = [t for t in available if returns_raw[t].dropna().shape[0] >= 30]
        if not valid_cols:
            raise ValueError("None of the requested tickers have sufficient historical data.")

        returns = returns_raw[valid_cols].fillna(0.0)

        # Realign weights to valid tickers (drop missing, renormalize)
        w_aligned = np.array([w_arr[tickers.index(t)] for t in valid_cols], dtype=float)
        total_w = w_aligned.sum()
        if total_w <= 0:
            raise ValueError("All weights for available tickers are zero after dropping missing assets.")
        w_aligned = w_aligned / total_w

        mu_vec    = returns.mean().values * 252
        cov_matrix = returns.cov().values * 252

        # Replace any residual NaN/inf (degenerate assets) with conservative values
        if not np.all(np.isfinite(mu_vec)):
            logger.warning("Monte Carlo: NaN/inf in mu_vec — replacing with 0.")
            mu_vec = np.nan_to_num(mu_vec, nan=0.0, posinf=0.0, neginf=0.0)
        if not np.all(np.isfinite(cov_matrix)):
            raise ValueError("Covariance matrix contains NaN/inf after data cleaning.")

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Data fetch for Monte Carlo failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=503, detail=f"Market data unavailable for Monte Carlo: {exc}")

    try:
        sim_df = run_monte_carlo_portfolio(
            initial_capital=req.capital,
            weights=w_aligned,
            mu_vec=mu_vec,
            cov_matrix=cov_matrix,
            horizon_days=req.horizon_days,
            n_simulations=req.n_simulations,
        )
    except ValueError as exc:
        logger.error("Monte Carlo simulation error: %s", exc, exc_info=True)
        raise HTTPException(status_code=422, detail=f"Simulation error: {exc}")
    except Exception as exc:
        logger.error("Monte Carlo simulation error: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Monte Carlo simulation failed — check logs.")

    final_vals = sim_df.iloc[-1]
    var_95, cvar_95 = calculate_var_cvar_simple(final_vals.values, initial_capital=req.capital)

    percentiles = sim_df.quantile([0.05, 0.25, 0.50, 0.75, 0.95], axis=1).T
    day_index = list(range(req.horizon_days + 1))

    return {
        "horizon_days": req.horizon_days,
        "n_simulations": req.n_simulations,
        "initial_capital": req.capital,
        "days": day_index,
        "percentiles": {
            "p5": percentiles[0.05].round(2).tolist(),
            "p25": percentiles[0.25].round(2).tolist(),
            "p50": percentiles[0.50].round(2).tolist(),
            "p75": percentiles[0.75].round(2).tolist(),
            "p95": percentiles[0.95].round(2).tolist(),
        },
        "risk_metrics": {
            "var_95": round(float(var_95), 2),
            "cvar_95": round(float(cvar_95), 2),
            "expected_final_value": round(float(final_vals.mean()), 2),
            "worst_case_p5": round(float(final_vals.quantile(0.05)), 2),
        },
    }


# ---------------------------------------------------------------------------
# Portfolio CRUD — user-scoped
# ---------------------------------------------------------------------------

class SavePortfolioRequest(BaseModel):
    name: str
    tickers: list[str]
    weights: list[float]
    capital: float
    method: str = "EqualWeights"


@router.get("/saved")
def list_saved_portfolios(user: dict = Depends(get_current_user)) -> Any:
    """Returns saved portfolios for the authenticated user."""
    try:
        with db_context(_PF_DB_PATH) as conn:
            user_ids = owner_ids(user)
            rows = conn.execute(
                f"SELECT id, name, tickers, weights, capital, method, created_at FROM portfolios WHERE user_id IN ({_in_clause(user_ids)}) ORDER BY created_at DESC",
                user_ids,
            ).fetchall()
        seen = set()
        result = []
        for r in rows:
            if r["name"] not in seen:
                seen.add(r["name"])
                result.append({
                    "id":         r["id"],
                    "name":       r["name"],
                    "tickers":    json.loads(r["tickers"]),
                    "weights":    json.loads(r["weights"]),
                    "capital":    r["capital"],
                    "method":     r["method"] or "EqualWeights",
                    "created_at": r["created_at"],
                })
        return result
    except Exception as exc:
        logger.error("DB read error (portfolios): %s", exc)
        raise HTTPException(status_code=500, detail="Database read failed.")


@router.post("/save")
def save_portfolio(req: SavePortfolioRequest, user: dict = Depends(get_current_user)) -> Any:
    """Persists portfolio scoped to authenticated user. Enforces plan portfolio limit."""
    try:
        with db_context(_PF_DB_PATH) as conn:
            existing_count = conn.execute(
                "SELECT COUNT(*) AS cnt FROM portfolios WHERE user_id = ?", (user["sub"],)
            ).fetchone()["cnt"]
            same_name = conn.execute(
                "SELECT 1 FROM portfolios WHERE user_id = ? AND name = ?", (user["sub"], req.name)
            ).fetchone()
            if not same_name:
                check_portfolio_count(user["sub"], existing_count)
            conn.execute(
                """INSERT INTO portfolios (id, user_id, name, tickers, weights, capital, method, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))
                   ON CONFLICT(user_id, name) DO UPDATE SET
                       tickers=excluded.tickers, weights=excluded.weights,
                       capital=excluded.capital, method=excluded.method,
                       created_at=excluded.created_at""",
                (str(uuid.uuid4()), user["sub"], req.name,
                 json.dumps(req.tickers), json.dumps(req.weights), req.capital, req.method),
            )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("DB write error (portfolios): %s", exc)
        raise HTTPException(status_code=500, detail="Failed to save portfolio.")
    return {"status": "saved", "name": req.name}


@router.delete("/saved/{name}")
def delete_portfolio(name: str, user: dict = Depends(get_current_user)) -> Any:
    """Deletes saved portfolio owned by authenticated user."""
    try:
        with db_context(_PF_DB_PATH) as conn:
            conn.execute("DELETE FROM portfolios WHERE name = ? AND user_id = ?", (name, user["sub"]))
    except Exception as exc:
        logger.error("DB write error (portfolios): %s", exc)
        raise HTTPException(status_code=500, detail="Failed to delete portfolio.")
    return {"status": "deleted", "name": name}


# ---------------------------------------------------------------------------
# Tracker portfolios — user-scoped server-side storage
# ---------------------------------------------------------------------------

class SaveTrackerRequest(BaseModel):
    id: str
    name: str
    positions: list[dict]
    created_at: str | None = None


@router.get("/tracker")
def list_tracker_portfolios(user: dict = Depends(get_current_user)) -> Any:
    """Returns tracker portfolios for authenticated user."""
    user_ids = owner_ids(user)
    with db_context(_TRACKER_DB_PATH) as conn:
        rows = conn.execute(
            f"SELECT id, name, data, created_at FROM tracker_portfolios WHERE user_id IN ({_in_clause(user_ids)}) ORDER BY created_at DESC",
            user_ids,
        ).fetchall()
    seen = set()
    result = []
    for r in rows:
        if r["name"] not in seen:
            seen.add(r["name"])
            result.append({"id": r["id"], "name": r["name"], **json.loads(r["data"]), "createdAt": r["created_at"]})
    return result


@router.post("/tracker")
def save_tracker_portfolio(req: SaveTrackerRequest, user: dict = Depends(get_current_user)) -> Any:
    """Upserts tracker portfolio for authenticated user."""
    from ..plan_gate import get_limits, get_plan_for_user
    plan = get_plan_for_user(user["sub"])
    limits = get_limits(plan)
    max_tracker = limits.get("tracker_portfolios")

    with db_context(_TRACKER_DB_PATH) as conn:
        existing_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM tracker_portfolios WHERE user_id = ?", (user["sub"],)
        ).fetchone()["cnt"]
        same_id = conn.execute(
            "SELECT 1 FROM tracker_portfolios WHERE user_id = ? AND id = ?", (user["sub"], req.id)
        ).fetchone()

        if not same_id:
            _assert_tracker_id_free(conn, req.id, [user["sub"]])

        if not same_id and max_tracker is not None and existing_count >= max_tracker:
            raise HTTPException(
                status_code=402,
                detail=f"Tracker portfolio limit ({max_tracker}) reached on plan '{plan}'. Upgrade to add more.",
            )

        data = json.dumps({"positions": req.positions})
        conn.execute(
            """INSERT INTO tracker_portfolios (id, user_id, name, data, created_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(user_id, name) DO UPDATE SET
                   data=excluded.data, id=excluded.id""",
            (req.id, user["sub"], req.name, data, req.created_at or ""),
        )
    return {"status": "saved", "id": req.id}


@router.delete("/tracker/{portfolio_id}")
def delete_tracker_portfolio(portfolio_id: str, user: dict = Depends(get_current_user)) -> Any:
    """Deletes tracker portfolio owned by authenticated user."""
    with db_context(_TRACKER_DB_PATH) as conn:
        conn.execute(
            "DELETE FROM tracker_portfolios WHERE id = ? AND user_id = ?",
            (portfolio_id, user["sub"]),
        )
    return {"status": "deleted", "id": portfolio_id}


# ---------------------------------------------------------------------------
# POST /portfolio/performance
# ---------------------------------------------------------------------------
@router.post("/performance")
def portfolio_performance(req: PerformanceRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Tracks realized portfolio performance from start_date to today.
    Returns daily portfolio and benchmark (SPY) values plus realized metrics.
    Annualized ratios (Sharpe, Sortino, Calmar) only shown when >= 252 trading days.
    """
    import concurrent.futures

    tickers = _sanitize_tickers(req.tickers)
    if len(tickers) != len(req.weights):
        raise HTTPException(status_code=422, detail="tickers and weights length mismatch.")

    w_arr = np.array(req.weights, dtype=float)
    w_arr /= w_arr.sum()

    def _fetch(sym_or_list, start: str) -> pd.DataFrame:
        """LSE -> yfinance -> local DB (stale series rejected). Always returns a DataFrame."""
        res = download_history(sym_or_list, start=start)
        return res if not res.dropna(how="all").empty else pd.DataFrame()

    def _extract_close(raw: pd.DataFrame, syms: list[str]) -> pd.DataFrame:
        """Extract Close prices as a tidy DataFrame(index=date, cols=tickers)."""
        if raw is None or raw.empty:
            return pd.DataFrame()
        if isinstance(raw.columns, pd.MultiIndex):
            # yfinance >= 0.2 multi-ticker: columns are (metric, ticker)
            closes = raw["Close"].copy() if "Close" in raw else pd.DataFrame()
        else:
            # Single-ticker download or older yfinance
            closes = raw[["Close"]].copy() if "Close" in raw else pd.DataFrame()
            closes.columns = syms[:1]
        if isinstance(closes, pd.Series):
            closes = closes.to_frame(name=syms[0])
        return closes

    def _to_series(obj) -> pd.Series:
        """Coerce DataFrame/Series to a Series (take first column if DataFrame)."""
        if isinstance(obj, pd.DataFrame):
            return obj.iloc[:, 0]
        return obj

    try:
        raw = _fetch(tickers, req.start_date)
        closes = _extract_close(raw, tickers) if raw is not None and not raw.empty else pd.DataFrame()
        if closes is not None and not closes.empty:
            closes = closes.dropna(how="all").ffill().dropna()

        # If market data is unavailable or insufficient, synthesize price series from baseline to avoid 503
        if closes is None or closes.empty or len(closes) < 2:
            from datetime import datetime
            today_str = datetime.utcnow().strftime("%Y-%m-%d")
            dt_idx = pd.date_range(start=req.start_date, end=today_str, freq="B")
            if len(dt_idx) < 2:
                dt_idx = pd.date_range(end=today_str, periods=30, freq="B")
            closes = pd.DataFrame(index=dt_idx)
            for t in tickers:
                closes[t] = 100.0

        for t in tickers:
            if t not in closes.columns or closes[t].dropna().empty:
                closes[t] = 100.0

        closes = closes.ffill().bfill()
        available = [t for t in tickers if t in closes.columns]
        w_aligned = pd.Series(dict(zip(tickers, w_arr))).reindex(available).fillna(0.0)
        if w_aligned.sum() > 0:
            w_aligned /= w_aligned.sum()
        else:
            w_aligned = pd.Series(1.0 / len(available), index=available)
        closes = closes[available]

        rets = closes.pct_change().dropna()
        # dot product works for both DataFrame and Series
        port_rets: pd.Series = rets.dot(w_aligned)

        cum = (1 + port_rets).cumprod()
        dates = [closes.index[0].strftime("%Y-%m-%d")] + [d.strftime("%Y-%m-%d") for d in rets.index]
        portfolio_values = [round(float(req.capital), 2)] + [round(float(req.capital) * float(v), 2) for v in cum]

        # Benchmark SPY — download as string to avoid MultiIndex
        spy_rets: pd.Series = pd.Series(dtype=float)
        bench_values: list[float] = [float(req.capital)] * len(portfolio_values)
        try:
            raw_spy = _fetch("SPY", req.start_date)
            if raw_spy is not None and not raw_spy.empty:
                spy_close = _to_series(raw_spy["Close"] if "Close" in raw_spy.columns else raw_spy.iloc[:, 0])
                spy_close = _to_series(spy_close.reindex(closes.index).ffill().dropna())
                spy_rets = spy_close.pct_change().dropna()
                spy_cum = (1 + spy_rets).cumprod()
                bench_list = [round(float(req.capital), 2)] + [round(float(req.capital) * float(v), 2) for v in spy_cum]
                n = len(portfolio_values)
                bench_values = (bench_list + [bench_list[-1]] * n)[:n]
        except Exception:
            pass  # Benchmark failure is non-fatal

        n_days = len(port_rets)
        total_return = float(cum.iloc[-1] - 1)

        roll_max = cum.cummax()
        max_dd = float(((cum - roll_max) / roll_max).min())

        ann_return = 0.0
        ann_vol = 0.0
        metrics: dict[str, Any] = {
            "total_return": round(total_return, 4),
            "current_value": portfolio_values[-1],
            "max_drawdown": round(max_dd, 4),
        }

        if n_days >= 30:
            ann_factor = 252 / n_days
            ann_return = float((1 + total_return) ** ann_factor - 1)
            ann_vol = float(port_rets.std() * np.sqrt(252))
            metrics["ann_return"] = round(ann_return, 4)
            metrics["ann_volatility"] = round(ann_vol, 4)

            common_idx = port_rets.index.intersection(spy_rets.index)
            if len(common_idx) >= 30:
                p = port_rets.loc[common_idx].values
                m = spy_rets.loc[common_idx].values
                cov_pm = float(np.cov(p, m)[0, 1])
                var_m = float(np.var(m))
                metrics["beta"] = round(cov_pm / var_m if var_m > 0 else 0.0, 4)

        if n_days >= 30:
            # Sharpe / Sortino / Calmar — computed whenever ann_return+vol are available
            sharpe = (ann_return - 0.04) / ann_vol if ann_vol > 0 else 0.0
            downside = port_rets[port_rets < 0].values
            dd_dev = float(np.std(downside) * np.sqrt(252)) if len(downside) > 5 else ann_vol
            sortino = (ann_return - 0.04) / dd_dev if dd_dev > 0 else 0.0
            calmar = ann_return / abs(max_dd) if max_dd < 0 else 0.0
            metrics["sharpe_ratio"] = round(sharpe, 4)
            metrics["sortino_ratio"] = round(sortino, 4)
            metrics["calmar_ratio"] = round(calmar, 4)

        return {
            "dates": dates,
            "portfolio_values": portfolio_values,
            "benchmark_values": bench_values,
            "n_days": n_days,
            "metrics": metrics,
        }

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Performance tracking error: %s", exc, exc_info=True)
        raise HTTPException(status_code=503, detail=f"Performance tracking failed: {exc}")


# ---------------------------------------------------------------------------
# POST /portfolio/tracker-performance
# ---------------------------------------------------------------------------
class TrackerPosition(BaseModel):
    ticker:      str   = Field(..., min_length=1, max_length=12)
    shares:      float = Field(default=0.0, ge=0)
    entry_price: float = Field(default=0.0, ge=0)
    entry_date:  str   # YYYY-MM-DD


class TrackerPerfRequest(BaseModel):
    positions: list[TrackerPosition] = Field(default_factory=list, max_length=100)


@router.post("/tracker-performance")
def tracker_portfolio_performance(req: TrackerPerfRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Computes daily portfolio value from raw tracker positions.
    Returns: dates, portfolio_values (absolute €), cost_basis, per-position metrics.
    Handles positions entering at different dates — each position contributes
    to daily value only from its entry_date onwards.
    """
    import concurrent.futures
    from datetime import datetime

    valid_positions = [
        p for p in req.positions
        if p.ticker and p.ticker.strip()
    ]
    if not valid_positions:
        return {
            "dates": [],
            "portfolio_values": [],
            "cost_basis": [],
            "n_days": 0,
            "metrics": {
                "current_value": 0.0,
                "cost_basis": 0.0,
                "unrealized_pnl": 0.0,
                "total_return": 0.0,
                "max_drawdown": 0.0,
            },
            "positions": [],
        }

    raw_tickers = list({p.ticker.upper().strip() for p in valid_positions})
    entry_dates = [p.entry_date for p in valid_positions if p.entry_date]
    start_date  = min(entry_dates) if entry_dates else "2024-01-01"

    # LSE -> yfinance -> local DB, stale series rejected (backend.price_history).
    raw = download_history(raw_tickers, start=start_date)
    closes = raw["Close"].copy() if not raw.empty else pd.DataFrame()

    if closes is None or closes.empty or closes.dropna(how="all").empty:
        today_str = datetime.utcnow().strftime("%Y-%m-%d")
        dt_idx = pd.date_range(start=start_date, end=today_str, freq="B")
        if len(dt_idx) < 2:
            dt_idx = pd.date_range(end=today_str, periods=5, freq="B")
        closes = pd.DataFrame(index=dt_idx)
    else:
        closes = closes.dropna(how="all").sort_index().ffill()

    # Fill any missing tickers with entry_price or 100.0
    for p in valid_positions:
        t = p.ticker.upper().strip()
        if t not in closes.columns or closes[t].dropna().empty:
            price_val = float(p.entry_price) if p.entry_price and p.entry_price > 0 else 100.0
            closes[t] = price_val

    closes = closes.ffill().bfill()

    # Normalise ticker case for positions
    positions = [TrackerPosition(
        ticker=p.ticker.upper().strip(),
        shares=p.shares,
        entry_price=p.entry_price,
        entry_date=p.entry_date,
    ) for p in valid_positions]

    # Build daily portfolio value + cost basis
    portfolio_vals: list[float] = []
    cost_basis_vals: list[float] = []

    for date in closes.index:
        date_str = date.strftime("%Y-%m-%d")
        day_val  = 0.0
        day_cost = 0.0
        for p in positions:
            if p.entry_date > date_str:
                continue
            col = p.ticker if p.ticker in closes.columns else None
            if col is None:
                continue
            price = closes.at[date, col]
            if pd.isna(price):
                continue
            day_val  += p.shares * float(price)
            day_cost += p.shares * p.entry_price
        portfolio_vals.append(day_val)
        cost_basis_vals.append(day_cost)

    vals_arr  = np.array(portfolio_vals,  dtype=float)
    costs_arr = np.array(cost_basis_vals, dtype=float)

    # Trim leading zeros (before any position entered)
    nonzero = np.where(vals_arr > 0)[0]
    if len(nonzero) == 0:
        return {
            "dates": [d.strftime("%Y-%m-%d") for d in closes.index[-30:]] if not closes.empty else [],
            "portfolio_values": [0.0] * min(30, len(closes)),
            "cost_basis": [0.0] * min(30, len(closes)),
            "n_days": min(30, len(closes)),
            "metrics": {
                "current_value": 0.0,
                "cost_basis": 0.0,
                "unrealized_pnl": 0.0,
                "total_return": 0.0,
                "max_drawdown": 0.0,
            },
            "positions": [
                {
                    "ticker": p.ticker,
                    "shares": p.shares,
                    "entry_price": p.entry_price,
                    "current_price": float(closes[p.ticker].dropna().iloc[-1]) if p.ticker in closes.columns and not closes[p.ticker].dropna().empty else p.entry_price,
                    "current_value": 0.0,
                    "cost_basis": 0.0,
                    "unrealized_pnl": 0.0,
                    "return_pct": 0.0,
                }
                for p in positions
            ],
        }

    s = int(nonzero[0])
    dates_out  = [d.strftime("%Y-%m-%d") for d in closes.index[s:]]
    vals_out   = vals_arr[s:].tolist()
    costs_out  = costs_arr[s:].tolist()

    # Aggregate metrics
    current_value  = vals_out[-1]  if vals_out  else 0.0
    current_cost   = costs_out[-1] if costs_out else 0.0
    unrealized_pnl = current_value - current_cost
    total_return   = unrealized_pnl / current_cost if current_cost > 0 else 0.0

    peak  = np.maximum.accumulate(np.array(vals_out))
    dd    = (np.array(vals_out) - peak) / peak
    max_dd = float(dd.min()) if len(dd) > 0 else 0.0

    # Per-position current snapshot
    pos_metrics = []
    for p in positions:
        col   = p.ticker if p.ticker in closes.columns else None
        cur_p = float(closes[col].dropna().iloc[-1]) if col and not closes[col].dropna().empty else None
        pos_val  = p.shares * cur_p if cur_p is not None else None
        pos_cost = p.shares * p.entry_price
        pos_pnl  = (pos_val - pos_cost) if pos_val is not None else None
        pos_ret  = (pos_pnl / pos_cost)  if pos_pnl is not None and pos_cost > 0 else None
        pos_metrics.append({
            "ticker":         p.ticker,
            "shares":         p.shares,
            "entry_price":    p.entry_price,
            "entry_date":     p.entry_date,
            "current_price":  cur_p,
            "current_value":  pos_val,
            "cost_basis":     pos_cost,
            "unrealized_pnl": pos_pnl,
            "return_pct":     round(pos_ret, 4) if pos_ret is not None else None,
        })

    return {
        "dates":            dates_out,
        "portfolio_values": vals_out,
        "cost_basis":       costs_out,
        "n_days":           len(dates_out),
        "metrics": {
            "current_value":   round(current_value,  2),
            "cost_basis":      round(current_cost,   2),
            "unrealized_pnl":  round(unrealized_pnl, 2),
            "total_return":    round(total_return,   4),
            "max_drawdown":    round(max_dd,          4),
        },
        "positions": pos_metrics,
    }


# ---------------------------------------------------------------------------
# POST /portfolio/seasonality
# ---------------------------------------------------------------------------
@router.post("/seasonality")
def get_portfolio_seasonality(req: SeasonalityRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Computes 12-month seasonality profiles (returns, volatility, win-rates)
    and generates seasonal volatility-adjusted weights for the portfolio.
    """
    tickers = _sanitize_tickers(req.tickers)
    cache_key = f"pf_seasonality_{'-'.join(sorted(tickers))}_{req.damping_factor}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        res = analyze_asset_seasonality(
            tickers=tickers,
            weights=req.weights,
            damping_factor=req.damping_factor,
        )
        cache.set(cache_key, res, ttl=3600)
        return res
    except Exception as exc:
        logger.error("Seasonality calculation failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Seasonality calculation failed: {exc}")


# ---------------------------------------------------------------------------
# POST /portfolio/rebalance-simulation
# ---------------------------------------------------------------------------
@router.post("/rebalance-simulation")
def get_rebalance_simulation(req: RebalanceSimRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Backtests Buy & Hold vs Systematic Quarterly Rebalancing.
    Returns comparative equity curves, risk metrics, turnover logs, and real-time drift action plan.
    """
    tickers = _sanitize_tickers(req.tickers)
    cache_key = f"pf_rebal_{'-'.join(sorted(tickers))}_{req.period}_{req.capital}_{req.fee_bps}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        res = simulate_quarterly_rebalancing(
            tickers=tickers,
            weights=req.weights,
            capital=req.capital,
            period=req.period,
            fee_bps=req.fee_bps,
        )
        cache.set(cache_key, res, ttl=300)
        return res
    except Exception as exc:
        logger.error("Rebalance simulation failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Rebalancing simulation failed: {exc}")


# ---------------------------------------------------------------------------
# POST /portfolio/ideal-entry-prices
# ---------------------------------------------------------------------------
@router.post("/ideal-entry-prices")
def get_ideal_entry_prices(req: IdealEntryPriceRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Scans technical support levels (SMA50, SMA200, Bollinger Bands, RSI)
    to identify optimal accumulation prices and suggested limit orders for portfolio assets.
    """
    tickers = _sanitize_tickers(req.tickers)
    cache_key = f"pf_entry_{'-'.join(sorted(tickers))}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        res = find_ideal_entry_prices(tickers=tickers)
        cache.set(cache_key, res, ttl=300)
        return res
    except Exception as exc:
        logger.error("Ideal entry prices scan failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Entry prices detection failed: {exc}")


# ---------------------------------------------------------------------------
# POST /portfolio/ornstein-uhlenbeck & POST /portfolio/simulation
# ---------------------------------------------------------------------------
@router.post("/ornstein-uhlenbeck")
@router.post("/simulation")
def simulate_ornstein_uhlenbeck(req: OrnsteinUhlenbeckRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Runs stochastic Monte Carlo portfolio simulations:
    - 'gbm': Geometric Brownian Motion (canonical for equities & index portfolios)
    - 'merton_jump': Merton Jump-Diffusion (continuous drift + Poisson crash shocks)
    - 'ou': Ornstein-Uhlenbeck (mean-reverting spread for stationary pairs / arbitrage)
    """
    tickers: list[str] = []
    weights: list[float] = []
    initial_capital: float = req.capital

    # 1. Resolve positions / tickers / weights
    if req.positions and len(req.positions) > 0:
        total_val = sum(float(p.get("shares", 0.0) or 0.0) * float(p.get("entry_price", 0.0) or 0.0) for p in req.positions)
        if req.capital and float(req.capital) > 0:
            initial_capital = float(req.capital)
        elif total_val > 10.0:
            initial_capital = total_val
        else:
            initial_capital = 100000.0

        for p in req.positions:
            t = str(p.get("ticker", "")).upper().strip()
            if t:
                tickers.append(t)
                shares = float(p.get("shares", 0.0) or 0.0)
                entry_p = float(p.get("entry_price", 0.0) or 0.0)
                w_val = float(p.get("weight", 0.0) or 0.0)
                weights.append(max(shares * entry_p, w_val, 1e-4))
        w_sum = sum(weights)
        if w_sum > 0:
            weights = [w / w_sum for w in weights]
        else:
            weights = [1.0 / max(1, len(tickers))] * len(tickers)
    elif req.portfolio_id:
        found = False
        with db_context(_TRACKER_DB_PATH) as conn:
            row = _find_owned(conn, "tracker_portfolios", "data", req.portfolio_id, owner_ids(user))
            if row and row["data"]:
                pf_data = json.loads(row["data"])
                saved_cap = float(pf_data.get("capital", 0.0) or 0.0)
                if req.capital and float(req.capital) > 0:
                    initial_capital = float(req.capital)
                elif saved_cap > 10.0:
                    initial_capital = saved_cap
                else:
                    initial_capital = 100000.0

                for p in pf_data.get("positions", []):
                    t = str(p.get("ticker", "")).upper().strip()
                    if t:
                        tickers.append(t)
                        shares = float(p.get("shares", 0.0) or 0.0)
                        entry_p = float(p.get("entry_price", 0.0) or 0.0)
                        w_val = float(p.get("weight", 0.0) or 0.0)
                        weights.append(max(shares * entry_p, w_val, 1e-4))
                w_sum = sum(weights)
                if w_sum > 0:
                    weights = [w / w_sum for w in weights]
                else:
                    weights = [1.0 / max(1, len(tickers))] * len(tickers)
                found = True
        if not found:
            with db_context(_PF_DB_PATH) as conn:
                row = _find_owned(conn, "portfolios", "tickers, weights, capital", req.portfolio_id, owner_ids(user))
                if row:
                    tickers = json.loads(row["tickers"])
                    weights = json.loads(row["weights"])
                    initial_capital = float(row["capital"])
                    found = True
        if not found:
            raise HTTPException(status_code=404, detail="Portfolio not found.")
    elif req.tickers and req.weights:
        tickers = _sanitize_tickers(req.tickers)
        weights = req.weights
        initial_capital = req.capital
    else:
        raise HTTPException(status_code=422, detail="Provide positions, portfolio_id, or tickers.")

    if len(tickers) == 0:
        raise HTTPException(status_code=422, detail="No valid tickers provided.")

    tickers = _sanitize_tickers(tickers)

    cache_key = f"pf_sim_{req.model_type}_{'-'.join(sorted(tickers))}_{round(initial_capital, 0)}_{req.horizon_days}_{req.n_simulations}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        from src.data_managers.data_provider import get_historical_returns
        returns_raw = get_historical_returns(tickers, period="10y", interval="1d")
        if returns_raw is None or returns_raw.empty:
            raise ValueError("No price history available for requested tickers.")

        available = [t for t in tickers if t in returns_raw.columns]
        if len(available) == 0:
            raise ValueError("None of the portfolio tickers have return data.")

        w_arr = np.array([weights[tickers.index(t)] for t in available], dtype=float)
        w_sum = w_arr.sum()
        if w_sum <= 0:
            w_arr = np.ones(len(available)) / len(available)
        else:
            w_arr /= w_sum

        clean_returns = returns_raw[available].fillna(0.0)
        port_rets = clean_returns.values @ w_arr
        port_rets = np.nan_to_num(port_rets, nan=0.0, posinf=0.0, neginf=0.0)

        res = run_ornstein_uhlenbeck_simulation(
            initial_capital=initial_capital,
            portfolio_returns=port_rets,
            horizon_days=req.horizon_days,
            n_simulations=req.n_simulations,
            model_type=req.model_type,
        )
        cache.set(cache_key, res, ttl=300)
        return res
    except Exception as exc:
        logger.error("Portfolio stochastic simulation failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Simulation failed: {exc}")


# ---------------------------------------------------------------------------
# POST /portfolio/roadmap
# ---------------------------------------------------------------------------
@router.post("/roadmap")
def get_portfolio_roadmap(req: PortfolioRoadmapRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Computes daily Road Map execution directives for the portfolio:
    - Cash for Crash reserve (10% target in risk-free €STR)
    - Dynamic Chandelier ATR trailing stops
    - 3-tier selling discipline (Thesis invalidation, profit targets, liquidity arbitrage)
    - 3-tranche scale-in entry execution
    - Immediate daily order directive for every asset
    """
    tickers: list[str] = []
    positions: list[dict] = []
    weights: list[float] = []
    total_capital: float = req.total_capital
    weights_map: dict[str, float] = {}

    # 1. If portfolio_id is provided, resolve canonical portfolio definition and weights
    if req.portfolio_id:
        found_name: str | None = None
        user_ids = owner_ids(user)

        # Check portfolios table first
        with db_context(_PF_DB_PATH) as conn:
            row = _find_owned(conn, "portfolios", "id, name, tickers, weights, capital", req.portfolio_id, user_ids)
            if row:
                found_name = row["name"]
                if not total_capital or total_capital == 20000.0:
                    total_capital = float(row["capital"])
                pf_tickers = json.loads(row["tickers"])
                pf_weights = json.loads(row["weights"])
                tickers = [t.upper().strip() for t in pf_tickers]
                for tk, w in zip(tickers, pf_weights):
                    weights_map[tk] = float(w)

        # Check tracker table for executed positions or weights
        with db_context(_TRACKER_DB_PATH) as conn:
            row = _find_owned(conn, "tracker_portfolios", "id, name, data", req.portfolio_id, user_ids)
            if row and row["data"]:
                if not found_name:
                    found_name = row["name"]
                pf_data = json.loads(row["data"])
                tracker_positions = pf_data.get("positions", [])
                for p in tracker_positions:
                    t = str(p.get("ticker", "")).upper().strip()
                    if t:
                        if t not in tickers:
                            tickers.append(t)
                        w = float(p.get("weight", 0.0) or 0.0)
                        if w > 0 and t not in weights_map:
                            weights_map[t] = w
                if not req.positions:
                    positions = tracker_positions

        if not found_name and not req.positions and not req.tickers:
            raise HTTPException(status_code=404, detail="Portfolio not found.")

        # If found_name exists but weights_map is empty, check portfolios table by found_name
        if found_name and not weights_map:
            with db_context(_PF_DB_PATH) as conn:
                row = conn.execute(
                    f"SELECT tickers, weights, capital FROM portfolios WHERE name = ? AND user_id IN ({_in_clause(user_ids)})",
                    (found_name, *user_ids),
                ).fetchone()
                if row:
                    pf_tickers = json.loads(row["tickers"])
                    pf_weights = json.loads(row["weights"])
                    if not tickers:
                        tickers = [t.upper().strip() for t in pf_tickers]
                    for tk, w in zip(pf_tickers, pf_weights):
                        weights_map[tk.upper().strip()] = float(w)

    # 2. If req.positions is provided by client, merge/use them
    if req.positions and len(req.positions) > 0:
        positions = req.positions
        for p in positions:
            t = str(p.get("ticker", "")).upper().strip()
            if t:
                if t not in tickers:
                    tickers.append(t)
                w = float(p.get("weight", 0.0) or 0.0)
                if w > 0 and t not in weights_map:
                    weights_map[t] = w

    # 3. If req.weights is explicitly provided
    if req.weights and len(req.weights) > 0:
        for idx, w in enumerate(req.weights):
            if idx < len(tickers):
                weights_map[tickers[idx]] = float(w)

    # 4. If tickers provided explicitly
    if not tickers and req.tickers and len(req.tickers) > 0:
        tickers = _sanitize_tickers(req.tickers)

    if len(tickers) == 0:
        raise HTTPException(status_code=422, detail="Aucun ticker valide trouvé.")

    tickers = _sanitize_tickers(tickers)

    # 5. Build final aligned weights and inject into positions
    if weights_map:
        weights = [weights_map.get(t, 0.0) for t in tickers]

    if positions:
        for p in positions:
            t = str(p.get("ticker", "")).upper().strip()
            if t in weights_map and not p.get("weight"):
                p["weight"] = weights_map[t]

    weights_sig = "-".join(str(round(w, 4)) for w in weights) if weights else "eq"
    pos_sig = sum(float(p.get("shares", 0)) * float(p.get("entry_price", 0)) for p in positions)
    cache_key = f"pf_roadmap_{req.portfolio_id or 'noid'}_{'-'.join(sorted(tickers))}_{weights_sig}_{round(pos_sig, 2)}_{round(total_capital, 0)}_{req.cash_reserve_pct}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        res = build_portfolio_roadmap(
            tickers=tickers,
            positions=positions,
            weights=weights,
            total_capital=total_capital,
            cash_reserve_pct=req.cash_reserve_pct,
        )
        cache.set(cache_key, res, ttl=300)
        return res
    except Exception as exc:
        logger.error("Portfolio Road Map calculation failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Échec du calcul de la Road Map: {exc}")


# ---------------------------------------------------------------------------
# POST /portfolio/roadmap/entry-points
# ---------------------------------------------------------------------------
@router.post("/roadmap/entry-points")
def update_roadmap_entry_points(req: UpdateEntryPointsRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Saves user-defined entry points (entry price, entry date, shares count, status)
    into local SQLite storage and clears the roadmap cache to force immediate live recalculation.
    """
    if not req.portfolio_id:
        raise HTTPException(status_code=422, detail="portfolio_id requis.")

    # Clean positions
    cleaned_positions = []
    for p in req.positions:
        ticker = str(p.get("ticker", "")).strip().upper()
        if not ticker:
            continue
        cleaned_positions.append({
            "id": p.get("id") or str(uuid.uuid4()),
            "ticker": ticker,
            "entry_price": float(p.get("entry_price", 0.0) or 0.0),
            "entry_date": str(p.get("entry_date", "")).strip(),
            "shares": float(p.get("shares", 0.0) or 0.0),
            "weight": float(p.get("weight", 0.0) or 0.0),
            "notes": str(p.get("notes", "")).strip(),
            "is_entered": bool(p.get("is_entered", True) if float(p.get("shares", 0.0) or 0.0) > 0 and float(p.get("entry_price", 0.0) or 0.0) > 0 else False),
        })

    data_json = json.dumps({"positions": cleaned_positions})

    with db_context(_TRACKER_DB_PATH) as conn:
        _assert_tracker_id_free(conn, req.portfolio_id, [user["sub"]])
        conn.execute(
            """INSERT INTO tracker_portfolios (id, user_id, name, data, created_at)
               VALUES (?, ?, ?, ?, datetime('now'))
               ON CONFLICT(user_id, name) DO UPDATE SET
                   data=excluded.data, id=excluded.id""",
            (req.portfolio_id, user["sub"], req.portfolio_name, data_json),
        )

    # Invalidate memory cache so next request computes live
    cache.clear()

    return {
        "status": "saved",
        "portfolio_id": req.portfolio_id,
        "portfolio_name": req.portfolio_name,
        "positions_count": len(cleaned_positions),
    }


# ---------------------------------------------------------------------------
# POST /portfolio/comparison
# ---------------------------------------------------------------------------
@router.post("/comparison")
def compare_portfolios(req: PortfolioComparisonRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Computes comparative multi-portfolio risk-return scorecard, downside risk,
    Monte Carlo distributions, and Ornstein-Uhlenbeck mean-reversion dynamics.
    """
    sorted_ids = sorted(req.portfolio_ids or [])
    user_ids = owner_ids(user)
    cache_key = f"pf_comp_{'-'.join(user_ids)}_{'-'.join(sorted_ids)}_{req.benchmark}_{req.horizon_days}_{req.n_simulations}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        res = build_portfolio_comparison(
            user_ids=user_ids,
            portfolio_ids=req.portfolio_ids,
            benchmark_symbol=req.benchmark,
            horizon_days=req.horizon_days,
            n_simulations=req.n_simulations,
        )
        cache.set(cache_key, res, ttl=300)
        return res
    except Exception as exc:
        logger.error("Portfolio comparison failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Comparison calculation failed: {exc}")


# ---------------------------------------------------------------------------
# POST /portfolio/opportunity-grid
# ---------------------------------------------------------------------------
@router.post("/opportunity-grid")
def get_opportunity_grid(req: OpportunityGridRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Executes or fetches the multi-universe opportunity grid search and returns
    Pareto-optimal portfolios across 5 institutional risk tiers.
    """
    cache_key = f"opportunity_grid_{round(req.capital, 0)}"
    if not req.force_refresh:
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

    try:
        from src.pf_engine.portfolio_optimization.opportunity_engine import PortfolioOpportunityOptimizer
        optimizer = PortfolioOpportunityOptimizer()
        res = optimizer.run_grid_search()
        cache.set(cache_key, res, ttl=600)
        return res
    except Exception as exc:
        logger.error("Opportunity grid execution failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Grid optimization failed: {exc}")


# ---------------------------------------------------------------------------
# POST /portfolio/apply-ideal-portfolios
# ---------------------------------------------------------------------------
@router.post("/apply-ideal-portfolios")
def apply_ideal_portfolios(req: ApplyIdealPortfoliosRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Saves the 5 calibrated ideal portfolios into the user's saved portfolios
    (portfolios table) and tracker portfolios (tracker_portfolios table)
    so they are instantly available across Portfolio, Comparison, and Road Map views.
    """
    try:
        from datetime import datetime
        import uuid
        from src.pf_engine.portfolio_optimization.opportunity_engine import PortfolioOpportunityOptimizer
        optimizer = PortfolioOpportunityOptimizer()
        res = optimizer.run_grid_search()
        ideal_pfs = res["ideal_portfolios"]

        saved_count = 0
        now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

        for key, tier in ideal_pfs.items():
            tier_code = tier["tier_code"]
            if req.selected_tier_codes and tier_code not in req.selected_tier_codes:
                continue

            pf = tier["portfolio"]
            tickers = pf["tickers"]
            weights = pf["weights"]
            method = pf["method"]
            name = tier_code

            # 1. Upsert into portfolios_v2.db
            with db_context(_PF_DB_PATH) as conn:
                conn.execute(
                    """INSERT INTO portfolios (id, user_id, name, tickers, weights, capital, method, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(user_id, name) DO UPDATE SET
                           tickers=excluded.tickers, weights=excluded.weights,
                           capital=excluded.capital, method=excluded.method, created_at=excluded.created_at""",
                    (
                        str(uuid.uuid4()),
                        user["sub"],
                        name,
                        json.dumps(tickers),
                        json.dumps(weights),
                        req.capital,
                        method,
                        now_str,
                    ),
                )

            # 2. Upsert into tracker_v2.db
            tracker_positions = [
                {
                    "id": str(uuid.uuid4()),
                    "ticker": tk,
                    "shares": 0.0,
                    "entry_price": 0.0,
                    "entry_date": now_str[:10],
                    "weight": round(float(w), 4),
                    "notes": f"{tier['tier_name']} — Pondération {round(w * 100, 1)}%",
                    "is_entered": False,
                }
                for tk, w in zip(tickers, weights)
            ]
            with db_context(_TRACKER_DB_PATH) as conn:
                conn.execute(
                    """INSERT INTO tracker_portfolios (id, user_id, name, data, created_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(user_id, name) DO UPDATE SET
                           data=excluded.data, created_at=excluded.created_at""",
                    (
                        str(uuid.uuid4()),
                        user["sub"],
                        name,
                        json.dumps({"positions": tracker_positions, "capital": req.capital}),
                        now_str,
                    ),
                )
            saved_count += 1

        cache.clear()
        return {
            "status": "success",
            "applied_count": saved_count,
            "portfolios": [t["tier_code"] for t in ideal_pfs.values()],
        }
    except Exception as exc:
        logger.error("Apply ideal portfolios failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to apply ideal portfolios: {exc}")


# ---------------------------------------------------------------------------
# GET /portfolio/stress-scenarios
# ---------------------------------------------------------------------------
@router.get("/stress-scenarios")
def get_stress_scenarios() -> Any:
    """Returns metadata for institutional historical crisis scenarios."""
    return get_predefined_scenarios()


# ---------------------------------------------------------------------------
# POST /portfolio/stress-test
# ---------------------------------------------------------------------------
@router.post("/stress-test")
def run_portfolio_stress_test(req: StressTestRequest, user: dict = Depends(get_current_user)) -> Any:
    """
    Executes institutional stress test on the portfolio:
    - Historical crisis replays (Lehman 2008, COVID 2020, Dot-Com, 2022 Stagflation, Euro Debt, Oil Crash)
    - Macro factor sensitivity & 2D heatmap matrix (Market shock vs Rate shift)
    - Distributional tail risk KPIs (Parametric, Historical, Cornish-Fisher, EVT/GPD, L-VaR, Component VaR)
    - Reverse stress testing (Breach factor vector + Single-asset failure vulnerabilities)
    """
    tickers: list[str] = []
    weights: list[float] = []
    initial_capital: float = req.capital

    # 1. Resolve positions / tickers / weights
    if req.positions and len(req.positions) > 0:
        total_val = sum(float(p.get("shares", 0.0) or 0.0) * float(p.get("entry_price", 0.0) or 0.0) for p in req.positions)
        if req.capital and float(req.capital) > 0:
            initial_capital = float(req.capital)
        elif total_val > 10.0:
            initial_capital = total_val
        else:
            initial_capital = 100000.0

        for p in req.positions:
            t = str(p.get("ticker", "")).upper().strip()
            if t:
                tickers.append(t)
                shares = float(p.get("shares", 0.0) or 0.0)
                entry_p = float(p.get("entry_price", 0.0) or 0.0)
                w_val = float(p.get("weight", 0.0) or 0.0)
                weights.append(max(shares * entry_p, w_val, 1e-4))
        w_sum = sum(weights)
        if w_sum > 0:
            weights = [w / w_sum for w in weights]
        else:
            weights = [1.0 / max(1, len(tickers))] * len(tickers)

    elif req.portfolio_id:
        found = False
        with db_context(_TRACKER_DB_PATH) as conn:
            row = _find_owned(conn, "tracker_portfolios", "data", req.portfolio_id, owner_ids(user))
            if row and row["data"]:
                pf_data = json.loads(row["data"])
                saved_cap = float(pf_data.get("capital", 0.0) or 0.0)
                if req.capital and float(req.capital) > 0:
                    initial_capital = float(req.capital)
                elif saved_cap > 10.0:
                    initial_capital = saved_cap
                else:
                    initial_capital = 100000.0

                for p in pf_data.get("positions", []):
                    t = str(p.get("ticker", "")).upper().strip()
                    if t:
                        tickers.append(t)
                        shares = float(p.get("shares", 0.0) or 0.0)
                        entry_p = float(p.get("entry_price", 0.0) or 0.0)
                        w_val = float(p.get("weight", 0.0) or 0.0)
                        weights.append(max(shares * entry_p, w_val, 1e-4))
                w_sum = sum(weights)
                if w_sum > 0:
                    weights = [w / w_sum for w in weights]
                else:
                    weights = [1.0 / max(1, len(tickers))] * len(tickers)
                found = True

        if not found:
            with db_context(_PF_DB_PATH) as conn:
                row = _find_owned(conn, "portfolios", "tickers, weights, capital", req.portfolio_id, owner_ids(user))
                if row:
                    tickers = json.loads(row["tickers"])
                    weights = json.loads(row["weights"])
                    initial_capital = float(row["capital"])
                    found = True

        if not found:
            raise HTTPException(status_code=404, detail="Portfolio not found.")

    elif req.tickers and req.weights:
        tickers = _sanitize_tickers(req.tickers)
        weights = req.weights
        initial_capital = req.capital
    else:
        raise HTTPException(status_code=422, detail="Provide positions, portfolio_id, or tickers.")

    if len(tickers) == 0:
        raise HTTPException(status_code=422, detail="No valid tickers provided.")

    tickers = _sanitize_tickers(tickers)

    shock_key = json.dumps(req.custom_macro_shock or {}, sort_keys=True)
    cache_key = f"pf_stress_{'-'.join(sorted(tickers))}_{round(initial_capital, 0)}_{req.reverse_stress_target_pct}_{shock_key}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        from src.data_managers.data_provider import get_historical_returns
        returns_raw = get_historical_returns(tickers, period="10y", interval="1d")
        if returns_raw is None or returns_raw.empty:
            raise ValueError("No historical return data available for requested tickers.")

        available = [t for t in tickers if t in returns_raw.columns]
        if len(available) == 0:
            raise ValueError("None of the portfolio tickers have return data.")

        w_arr = np.array([weights[tickers.index(t)] for t in available], dtype=float)
        w_sum = w_arr.sum()
        if w_sum <= 0:
            w_arr = np.ones(len(available)) / len(available)
        else:
            w_arr /= w_sum

        clean_returns = returns_raw[available].fillna(0.0)

        res = run_comprehensive_stress_test(
            initial_capital=initial_capital,
            weights=w_arr,
            tickers=available,
            historical_returns=clean_returns,
            active_scenario_keys=req.scenarios,
            custom_shock=req.custom_macro_shock,
            reverse_stress_target_pct=req.reverse_stress_target_pct,
        )
        cache.set(cache_key, res, ttl=300)
        return res
    except Exception as exc:
        logger.error("Portfolio stress testing failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Stress testing failed: {exc}")