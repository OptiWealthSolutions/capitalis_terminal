"""
Equity overview router.
Endpoints: price history, fundamentals, technical indicators, peer comparison.
"""

import re
import sys
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf
from fastapi import APIRouter, HTTPException, Query

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ..cache.memory_cache import cache, EQUITY_TTL
from ..equity_cache import (
    read as eq_cache_read,
    read_stale as eq_cache_stale,
    write as eq_cache_write,
)
from .. import lse_client
from ..price_history import download as download_history
from ..yf_safe import safe_ticker_info

logger = logging.getLogger(__name__)
router = APIRouter()

_TICKER_RE = re.compile(r"^[A-Z0-9.\-\^=]{1,12}$")

_YFINANCE_TICKER_MAP: dict[str, str] = {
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


def _assert_valid_ticker(ticker: str) -> str:
    t = ticker.strip().upper().replace(" ", "-")
    t = _YFINANCE_TICKER_MAP.get(t, t)
    if not _TICKER_RE.match(t):
        raise HTTPException(status_code=400, detail=f"Invalid ticker: {ticker!r}")
    return t


# ---------------------------------------------------------------------------
# GET /equity/search?q=...
# ---------------------------------------------------------------------------
@router.get("/search")
def search_equity(q: str, limit: int = 10) -> Any:
    """Search tickers by company name or symbol using Yahoo Finance search API with local LSE fallback."""
    import requests
    q = q.strip()[:100]  # cap length, strip whitespace
    if not q or len(q) < 1:
        return {"results": []}
    try:
        resp = requests.get(
            "https://query2.finance.yahoo.com/v1/finance/search",
            params={"q": q, "quotesCount": min(limit, 20), "newsCount": 0, "enableFuzzyQuery": False},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=5,
        )
        data = resp.json()
        quotes = data.get("quotes", [])
        results = []
        for item in quotes:
            if item.get("quoteType") not in ("EQUITY", "ETF"):
                continue
            results.append({
                "ticker": item.get("symbol", ""),
                "name": item.get("longname") or item.get("shortname") or "",
                "exchange": item.get("exchDisp", ""),
                "type": item.get("quoteType", ""),
            })
        if results:
            return {"results": results[:limit]}
    except Exception:
        pass

    # Fallback: local LSE company profiles
    try:
        from ..lse_fundamentals import frame
        cp = frame("company_profiles", columns=["symbol", "company_name", "exchange", "is_etf"])
        if not cp.empty:
            ql = q.lower()
            sym_s = cp["symbol"].astype(str)
            name_s = cp["company_name"].fillna("").astype(str)
            exact = cp[sym_s.str.lower().str.startswith(ql)]
            name_hits = cp[~sym_s.str.lower().str.startswith(ql) & name_s.str.lower().str.contains(ql, regex=False)]
            merged = pd.concat([exact, name_hits]).head(limit)
            return {
                "results": [
                    {
                        "ticker": str(r["symbol"]),
                        "name": str(r["company_name"] or r["symbol"]),
                        "exchange": str(r["exchange"] or ""),
                        "type": "ETF" if str(r.get("is_etf")) in ("1", "True", "true") else "EQUITY",
                    }
                    for _, r in merged.iterrows()
                ]
            }
    except Exception:
        pass
    return {"results": []}


# ---------------------------------------------------------------------------
# GET /equity/{ticker}/history
# ---------------------------------------------------------------------------
@router.get("/{ticker}/history")
def get_price_history(
    ticker: str,
    period: str = Query(default="1y", pattern=r"^(1mo|3mo|6mo|1y|2y|5y|10y)$"),
    interval: str = Query(default="1d", pattern=r"^(1d|1wk|1mo)$"),
) -> Any:
    """OHLCV price history with SMA-50 and SMA-200."""
    t = _assert_valid_ticker(ticker)
    key = f"equity_hist_{t}_{period}_{interval}"
    cached = cache.get(key)
    if cached is not None:
        return cached

    try:
        df = download_history(t, period=period, interval=interval)
        if df.empty:
            raise HTTPException(status_code=404, detail=f"No data found for ticker {t!r}.")

        # Flatten MultiIndex columns produced by single-ticker downloads in yfinance >= 0.2.x
        if isinstance(df.columns, pd.MultiIndex):
            if df.columns.nlevels > 1 and t in df.columns.get_level_values(1):
                df = df.xs(t, axis=1, level=1)
            else:
                df.columns = [col[0] for col in df.columns]

        # De-duplicate any columns
        df = df.loc[:, ~df.columns.duplicated()].copy()

        def _extract_series(col_name: str) -> pd.Series:
            if col_name not in df.columns:
                return pd.Series(index=df.index, dtype=float)
            s = df[col_name]
            if isinstance(s, pd.DataFrame):
                s = s.iloc[:, 0]
            elif not isinstance(s, pd.Series):
                s = pd.Series(s, index=df.index)
            return pd.to_numeric(s, errors="coerce")

        close = _extract_series("Close")
        open_s = _extract_series("Open")
        high_s = _extract_series("High")
        low_s = _extract_series("Low")
        vol_s = _extract_series("Volume")

        sma_50 = close.rolling(window=50).mean()
        sma_200 = close.rolling(window=200).mean()

        def _clean_list(s: pd.Series, decimals: int = 4):
            return [None if pd.isna(v) else round(float(v), decimals) for v in s]

        def _clean_int_list(s: pd.Series):
            return [None if pd.isna(v) else int(v) for v in s]

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("yfinance history error for %s: %s", t, exc, exc_info=True)
        raise HTTPException(status_code=503, detail="Market data unavailable.")

    result = {
        "ticker": t,
        "period": period,
        "interval": interval,
        "dates": df.index.strftime("%Y-%m-%d").tolist(),
        "open": _clean_list(open_s, 4),
        "high": _clean_list(high_s, 4),
        "low": _clean_list(low_s, 4),
        "close": _clean_list(close, 4),
        "volume": _clean_int_list(vol_s),
        "sma_50": _clean_list(sma_50, 4),
        "sma_200": _clean_list(sma_200, 4),
    }
    cache.set(key, result, ttl=EQUITY_TTL)
    return result


def _json_safe_num(v: Any) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
        return None if (np.isnan(f) or np.isinf(f)) else f
    except (TypeError, ValueError):
        return None


def _lse_fundamentals_fallback(t: str) -> dict[str, Any] | None:
    """Build fundamental payload from LSE bulk exports + price_history when Yahoo .info is unavailable."""
    try:
        from .. import lse_fundamentals as lf
    except Exception:
        return None

    cands = list(dict.fromkeys([t.upper(), t.upper().replace("-", ".")]))
    res: dict[str, Any] = {"ticker": t}

    # 1. Universe row (rich TTM/FY ratios + metrics)
    try:
        if lf.UNIVERSE_PATH.exists():
            uni = pd.read_parquet(lf.UNIVERSE_PATH)
            sub = uni[uni["symbol"].astype(str).str.upper().isin(cands)]
            if not sub.empty:
                r = sub.iloc[0]
                for field in (
                    "longName", "sector", "industry", "country", "currency",
                    "currentPrice", "marketCap", "trailingPE", "priceToBook",
                    "priceToSalesTrailing12Months", "enterpriseToEbitda", "pegRatio",
                    "returnOnEquity", "returnOnAssets", "grossMargins",
                    "operatingMargins", "profitMargins", "ebitdaMargins",
                    "earningsGrowth", "revenueGrowth", "dividendYield", "payoutRatio",
                    "debtToEquity", "currentRatio", "quickRatio", "beta", "averageVolume",
                ):
                    if field in r.index:
                        val = r[field]
                        if isinstance(val, (int, float, np.number)):
                            res[field] = _json_safe_num(val)
                        elif pd.notna(val):
                            res[field] = str(val)
                if "revenueTTM" in r.index and res.get("totalRevenue") is None:
                    res["totalRevenue"] = _json_safe_num(r["revenueTTM"])
    except Exception as exc:
        logger.debug("LSE universe lookup failed for %s: %s", t, exc)

    # 2. stock_fundamentals + company_profiles (covers ETFs, ADRs, European large caps)
    for sym in cands:
        try:
            sf_rows = lf.rows_for("stock_fundamentals", sym) or []
            if sf_rows:
                sf = sf_rows[-1]
                for src, dst in (
                    ("name", "longName"), ("sector", "sector"), ("industry", "industry"),
                    ("country", "country"), ("currency", "currency"), ("description", "longBusinessSummary"),
                    ("current_price", "currentPrice"), ("market_cap", "marketCap"), ("beta", "beta"),
                    ("pe_ratio", "trailingPE"), ("week_52_high", "fiftyTwoWeekHigh"),
                    ("week_52_low", "fiftyTwoWeekLow"), ("dividend_yield", "dividendYield"),
                    ("revenue_ttm", "totalRevenue"), ("profit_margin", "profitMargins"),
                ):
                    if res.get(dst) is None and sf.get(src) is not None:
                        v = sf[src]
                        res[dst] = _json_safe_num(v) if isinstance(v, (int, float, np.number)) else (str(v) if pd.notna(v) else None)
            cp_rows = lf.rows_for("company_profiles", sym) or []
            if cp_rows:
                cp = cp_rows[-1]
                for src, dst in (
                    ("company_name", "longName"), ("sector", "sector"), ("industry", "industry"),
                    ("country", "country"), ("currency", "currency"), ("description", "longBusinessSummary"),
                    ("price", "currentPrice"), ("market_cap", "marketCap"), ("beta", "beta"),
                    ("volume", "volume"), ("average_volume", "averageVolume"),
                    ("full_time_employees", "fullTimeEmployees"),
                ):
                    if res.get(dst) is None and cp.get(src) is not None:
                        v = cp[src]
                        res[dst] = _json_safe_num(v) if isinstance(v, (int, float, np.number)) else (str(v) if pd.notna(v) else None)
            if res.get("longName"):
                break
        except Exception as exc:
            logger.debug("LSE profile lookup failed for %s: %s", sym, exc)

    if res.get("country") and len(str(res["country"])) == 2:
        res["country"] = lse_client._ISO2_COUNTRY.get(str(res["country"]).upper(), res["country"])
    if res.get("sector"):
        res["sector"] = lse_client._YAHOO_SECTOR.get(str(res["sector"]).lower(), res["sector"])

    # 3. Enrich price/MA/52w stats from price_history when available
    try:
        px = download_history(t, period="1y", interval="1d")
        if px is not None and not px.empty:
            if isinstance(px.columns, pd.MultiIndex):
                px_close = px["Close"][t].dropna() if t in px["Close"].columns else px["Close"].iloc[:, 0].dropna()
                px_vol = px["Volume"][t].dropna() if "Volume" in px and t in px["Volume"].columns else pd.Series(dtype=float)
            else:
                px_close = px["Close"].dropna()
                px_vol = px["Volume"].dropna() if "Volume" in px else pd.Series(dtype=float)
            if not px_close.empty:
                res["currentPrice"] = round(float(px_close.iloc[-1]), 4)
                if len(px_close) >= 2:
                    res["previousClose"] = round(float(px_close.iloc[-2]), 4)
                res.setdefault("fiftyTwoWeekLow", round(float(px_close.min()), 4))
                res.setdefault("fiftyTwoWeekHigh", round(float(px_close.max()), 4))
                if len(px_close) >= 50:
                    res["fiftyDayAverage"] = round(float(px_close.tail(50).mean()), 4)
                if len(px_close) >= 200:
                    res["twoHundredDayAverage"] = round(float(px_close.tail(200).mean()), 4)
            if not px_vol.empty:
                res.setdefault("volume", int(px_vol.iloc[-1]))
                res.setdefault("averageVolume", int(px_vol.mean()))
                res.setdefault("averageVolume10days", int(px_vol.tail(10).mean()))
    except Exception as exc:
        logger.debug("price_history enrichment failed for %s: %s", t, exc)

    if res.get("marketCap") is None and res.get("currentPrice") is None and res.get("longName") is None:
        return None
    return res


def _lse_financials_fallback(t: str) -> dict[str, Any] | None:
    """Build annual + quarterly income/cashflow statement series from LSE bulk financial_reports."""
    import json as _json
    try:
        from .. import lse_fundamentals as lf
    except Exception:
        return None

    cands = list(dict.fromkeys([t.upper(), t.upper().replace("-", ".")]))
    rows: list[dict[str, Any]] = []
    for coll in ("financial_reports_fy", "financial_reports_recent"):
        for sym in cands:
            try:
                got = lf.rows_for(coll, sym) or []
                if got:
                    rows.extend(got)
            except Exception:
                pass
    if not rows:
        return None

    def _build_section(target_periods: set[str]) -> dict[str, Any]:
        by_date: dict[str, dict[str, dict[str, Any]]] = {}
        for r in rows:
            per = str(r.get("period") or "").upper()
            rt = str(r.get("report_type") or "").lower()
            dt = str(r.get("date") or "")[:10]
            if per not in target_periods or rt not in ("income", "cashflow") or not dt:
                continue
            raw_d = r.get("data")
            try:
                parsed = _json.loads(raw_d) if isinstance(raw_d, str) else (raw_d if isinstance(raw_d, dict) else {})
            except Exception:
                parsed = {}
            by_date.setdefault(dt, {})[rt] = parsed

        dates = sorted(by_date.keys())
        if not dates:
            return {}

        def _pick_num(d: dict[str, Any], *keys: str) -> float | None:
            for k in keys:
                if k in d and d[k] is not None:
                    v = _json_safe_num(d[k])
                    if v is not None:
                        return round(v, 2)
            return None

        revenue = [_pick_num(by_date[dt].get("income", {}), "revenue", "totalRevenue") for dt in dates]
        net_inc = [_pick_num(by_date[dt].get("income", {}), "netIncome") for dt in dates]
        gp = [_pick_num(by_date[dt].get("income", {}), "grossProfit") for dt in dates]
        op_inc = [_pick_num(by_date[dt].get("income", {}), "operatingIncome", "ebit") for dt in dates]
        ebitda = [_pick_num(by_date[dt].get("income", {}), "ebitda") for dt in dates]
        eps = [_pick_num(by_date[dt].get("income", {}), "epsDiluted", "eps") for dt in dates]
        fcf = [_pick_num(by_date[dt].get("cashflow", {}), "freeCashFlow") for dt in dates]

        def _margins(num: list, den: list) -> list:
            return [
                round(a / b * 100, 2) if (a is not None and b and b != 0) else None
                for a, b in zip(num, den)
            ]

        return {
            "dates": dates,
            "revenue": revenue,
            "net_income": net_inc,
            "gross_profit": gp,
            "operating_income": op_inc,
            "ebitda": ebitda,
            "free_cash_flow": fcf,
            "eps_diluted": eps,
            "gross_margin": _margins(gp, revenue),
            "operating_margin": _margins(op_inc, revenue),
            "net_margin": _margins(net_inc, revenue),
        }

    annual = _build_section({"FY"})
    quarterly = _build_section({"Q1", "Q2", "Q3", "Q4"})
    if not annual and not quarterly:
        return None
    return {"annual": annual, "quarterly": quarterly}


# ---------------------------------------------------------------------------
# GET /equity/{ticker}/fundamentals
# ---------------------------------------------------------------------------
@router.get("/{ticker}/fundamentals")
def get_fundamentals(ticker: str) -> Any:
    """yfinance fast_info + .info fundamental data, with LSE bulk & SQLite cache fallback."""
    t = _assert_valid_ticker(ticker)
    mem_key = f"equity_fund_{t}"

    # 1. Memory cache
    cached = cache.get(mem_key)
    if cached is not None:
        return cached

    # 2. SQLite fresh cache (< 4h)
    db_fresh = eq_cache_read(t, "fundamentals", ttl=4 * 3600)
    if db_fresh is not None:
        cache.set(mem_key, db_fresh, ttl=EQUITY_TTL)
        return db_fresh

    # 3. Fetch from yfinance (with timeout + retry + circuit breaker via yf_safe)
    info = safe_ticker_info(t, cache_fallback=False)
    yf_ok = bool(info and (info.get("marketCap") is not None or info.get("regularMarketPrice") is not None))

    if not yf_ok:
        # 4a. Fallback: stale SQLite cache if available
        stale = eq_cache_stale(t, "fundamentals")
        if stale:
            logger.info("Serving stale fundamentals for %s from SQLite", t)
            cache.set(mem_key, stale, ttl=300)
            return stale
        # 4b. Fallback: LSE bulk fundamentals + price_history
        lse_res = _lse_fundamentals_fallback(t)
        if lse_res:
            logger.info("Serving LSE fundamentals fallback for %s", t)
            eq_cache_write(t, "fundamentals", lse_res)
            cache.set(mem_key, lse_res, ttl=EQUITY_TTL)
            return lse_res
        raise HTTPException(status_code=503, detail="Fundamentals temporarily unavailable.")

    selected_fields = [
        "longName", "sector", "industry", "country", "currency",
        "currentPrice", "previousClose", "regularMarketOpen",
        "dayLow", "dayHigh", "fiftyTwoWeekLow", "fiftyTwoWeekHigh",
        "fiftyDayAverage", "twoHundredDayAverage",
        "volume", "averageVolume", "averageVolume10days",
        "marketCap", "enterpriseValue", "forwardPE", "trailingPE",
        "priceToBook", "priceToSalesTrailing12Months",
        "enterpriseToEbitda", "enterpriseToRevenue", "pegRatio",
        "returnOnEquity", "returnOnAssets",
        "grossMargins", "operatingMargins", "profitMargins", "ebitdaMargins",
        "earningsGrowth", "revenueGrowth", "dividendYield",
        "dividendRate", "exDividendDate", "payoutRatio",
        "debtToEquity", "currentRatio", "quickRatio",
        "totalRevenue", "netIncomeToCommon", "freeCashflow",
        "operatingCashflow", "ebitda", "totalDebt", "totalCash",
        "trailingEps", "forwardEps", "revenuePerShare",
        "sharesOutstanding", "floatShares", "bookValue", "beta",
        "shortPercentOfFloat", "heldPercentInsiders", "heldPercentInstitutions",
        "fullTimeEmployees", "auditRisk", "boardRisk",
        "targetHighPrice", "targetLowPrice", "targetMeanPrice", "targetMedianPrice",
        "recommendationMean", "numberOfAnalystOpinions",
        "longBusinessSummary",
    ]
    result = {k: info.get(k) for k in selected_fields}
    result["ticker"] = t

    # Normalize common field aliases across yfinance versions
    if result.get("currentPrice") is None:
        result["currentPrice"] = info.get("regularMarketPrice") or info.get("navPrice")
    if result.get("previousClose") is None:
        result["previousClose"] = info.get("regularMarketPreviousClose")
    if result.get("marketCap") is None:
        result["marketCap"] = info.get("marketCapitalization")
    if result.get("trailingPE") is None:
        result["trailingPE"] = info.get("trailingPe") or info.get("pe_ratio")
    if result.get("forwardPE") is None:
        result["forwardPE"] = info.get("forwardPe")
    if result.get("priceToBook") is None:
        result["priceToBook"] = info.get("price_to_book")
    if result.get("returnOnEquity") is None:
        result["returnOnEquity"] = info.get("return_on_equity")
    if result.get("grossMargins") is None:
        result["grossMargins"] = info.get("gross_margins") or info.get("grossProfitMargins")
    if result.get("operatingMargins") is None:
        result["operatingMargins"] = info.get("operating_margins")
    if result.get("profitMargins") is None:
        result["profitMargins"] = info.get("profit_margins") or info.get("netMargins")
    if result.get("debtToEquity") is None:
        result["debtToEquity"] = info.get("debt_to_equity")
    if result.get("dividendYield") is None:
        result["dividendYield"] = info.get("yield") or info.get("trailingAnnualDividendYield")

    # Persist to SQLite + memory cache
    eq_cache_write(t, "fundamentals", result)
    cache.set(mem_key, result, ttl=EQUITY_TTL)
    return result


# ---------------------------------------------------------------------------
# GET /equity/{ticker}/returns-stats
# ---------------------------------------------------------------------------
@router.get("/{ticker}/returns-stats")
def get_returns_stats(ticker: str) -> Any:
    """Annualized return, volatility, Sharpe, max drawdown, CAGR."""
    t = _assert_valid_ticker(ticker)
    key = f"equity_stats_{t}"
    cached = cache.get(key)
    if cached is not None:
        return cached

    try:
        df = download_history(t, period="5y", interval="1d", total_return=True)
        if df.empty:
            raise HTTPException(status_code=404, detail=f"No price data for {t!r}.")
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0] for col in df.columns]
        close = df["Close"].squeeze()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Market data unavailable.")

    log_rets = np.log(close / close.shift(1)).dropna()
    ann_ret = float(log_rets.mean() * 252)
    ann_vol = float(log_rets.std() * np.sqrt(252))
    sharpe = (ann_ret - 0.04) / ann_vol if ann_vol > 0 else 0.0

    # Max drawdown
    cum = (1 + log_rets).cumprod()
    rolling_max = cum.cummax()
    drawdown = (cum - rolling_max) / rolling_max
    max_dd = float(drawdown.min())

    # CAGR
    n_years = len(close) / 252
    cagr = float((close.iloc[-1] / close.iloc[0]) ** (1 / n_years) - 1) if n_years > 0 else 0.0

    result = {
        "ticker": t,
        "ann_return": round(ann_ret, 4),
        "ann_volatility": round(ann_vol, 4),
        "sharpe_ratio": round(sharpe, 4),
        "max_drawdown": round(max_dd, 4),
        "cagr": round(cagr, 4),
    }
    cache.set(key, result, ttl=EQUITY_TTL)
    return result


# ---------------------------------------------------------------------------
# GET /equity/{ticker}/financials
# ---------------------------------------------------------------------------
@router.get("/{ticker}/financials")
def get_financials(ticker: str) -> Any:
    """Annual + quarterly income statement and cash flow metrics. Falls back to SQLite cache."""
    t = _assert_valid_ticker(ticker)
    mem_key = f"equity_fin_{t}"

    # 1. Memory cache
    cached = cache.get(mem_key)
    if cached is not None:
        return cached

    # 2. SQLite fresh cache (< 24h)
    db_fresh = eq_cache_read(t, "financials", ttl=24 * 3600)
    if db_fresh is not None:
        cache.set(mem_key, db_fresh, ttl=86400)
        return db_fresh

    # 3. Fetch from yfinance (with timeout + safe DataFrame check)
    yf_ok = True
    inc_ann = inc_q = cf_ann = cf_q = None
    try:
        from backend.yf_safe import _run_with_timeout, _yf_info_cooldown_until
        import time as _time
        if _time.monotonic() < _yf_info_cooldown_until:
            yf_ok = False
        else:
            tkr = yf.Ticker(t)

            def _first_df(obj: Any, *attrs: str) -> pd.DataFrame | None:
                for a in attrs:
                    val = getattr(obj, a, None)
                    if isinstance(val, pd.DataFrame) and not val.empty:
                        return val
                return None

            def _fetch_financials(_tkr=tkr):
                return (
                    _first_df(_tkr, "income_stmt", "financials"),
                    _first_df(_tkr, "quarterly_income_stmt", "quarterly_financials"),
                    _first_df(_tkr, "cashflow", "cash_flow"),
                    _first_df(_tkr, "quarterly_cashflow", "quarterly_cash_flow"),
                )

            result = _run_with_timeout(_fetch_financials, timeout=30)
            if result:
                inc_ann, inc_q, cf_ann, cf_q = result
    except Exception as exc:
        logger.warning("yfinance financials %s: %s", t, exc)
        yf_ok = False

    if not yf_ok or inc_ann is None or not isinstance(inc_ann, pd.DataFrame) or inc_ann.empty:
        # 4a. Fallback: LSE bulk financial_reports
        lse_fin = _lse_financials_fallback(t)
        if lse_fin:
            logger.info("Serving LSE financials fallback for %s", t)
            eq_cache_write(t, "financials", lse_fin)
            cache.set(mem_key, lse_fin, ttl=86400)
            return lse_fin
        # 4b. Fallback: any cached data regardless of age
        stale = eq_cache_stale(t, "financials")
        if stale:
            logger.info("Serving stale financials for %s from SQLite", t)
            cache.set(mem_key, stale, ttl=300)
            return stale
        raise HTTPException(status_code=503, detail="Financial data temporarily unavailable.")

    def _safe_v(v: Any) -> float | None:
        try:
            f = float(v)
            return None if (np.isnan(f) or np.isinf(f)) else round(f, 2)
        except (TypeError, ValueError):
            return None

    def _row(df: pd.DataFrame, *names: str) -> "pd.Series | None":
        for name in names:
            if name in df.index:
                return df.loc[name]
        return None

    def _extract(inc: "pd.DataFrame | None", cf: "pd.DataFrame | None") -> dict:
        if inc is None or inc.empty:
            return {}

        inc = inc[sorted(inc.columns)]
        dates = [d.strftime("%Y-%m-%d") for d in inc.columns]
        n = len(dates)

        def get_series(*names: str) -> list:
            s = _row(inc, *names)
            return [_safe_v(v) for v in s.tolist()] if s is not None else [None] * n

        revenue    = get_series("Total Revenue", "TotalRevenue")
        net_income = get_series("Net Income", "NetIncome")
        gp         = get_series("Gross Profit", "GrossProfit")
        op_income  = get_series("Operating Income", "EBIT", "OperatingIncome")
        ebitda     = get_series("EBITDA", "Ebitda")
        eps        = get_series("Diluted EPS", "Basic EPS", "BasicEPS")

        fcf = [None] * n
        if cf is not None and not cf.empty:
            cf_sorted = cf[sorted(cf.columns)]
            fcf_series = _row(cf_sorted, "Free Cash Flow", "FreeCashFlow")
            if fcf_series is not None:
                cf_map = {d: _safe_v(v) for d, v in fcf_series.items()}
                fcf = [cf_map.get(d) for d in inc.columns]

        def margins(num: list, den: list) -> list:
            return [
                round(a / b * 100, 2) if (a is not None and b and b != 0) else None
                for a, b in zip(num, den)
            ]

        return {
            "dates":            dates,
            "revenue":          revenue,
            "net_income":       net_income,
            "gross_profit":     gp,
            "operating_income": op_income,
            "ebitda":           ebitda,
            "free_cash_flow":   fcf,
            "eps_diluted":      eps,
            "gross_margin":     margins(gp, revenue),
            "operating_margin": margins(op_income, revenue),
            "net_margin":       margins(net_income, revenue),
        }

    result = {
        "annual":    _extract(inc_ann, cf_ann),
        "quarterly": _extract(inc_q, cf_q),
    }
    eq_cache_write(t, "financials", result)
    cache.set(mem_key, result, ttl=86400)
    return result


# ---------------------------------------------------------------------------
# GET /equity/{ticker}/holders — institutional + insiders
# ---------------------------------------------------------------------------
@router.get("/{ticker}/holders")
def get_holders(ticker: str) -> Any:
    t = _assert_valid_ticker(ticker)
    key = f"holders_{t}"
    cached = cache.get(key)
    if cached is not None:
        return cached

    # 1. Check persistent SQLite cache
    db_fresh = eq_cache_read(t, "holders", ttl=24 * 3600)
    if db_fresh:
        cache.set(key, db_fresh, ttl=EQUITY_TTL)
        return db_fresh

    inst, mf, major, insider_tx, insider_pct = None, None, None, None, None
    try:
        from backend.yf_safe import _run_with_timeout
        tkr = yf.Ticker(t)

        def _safe_attr(obj, attr_name):
            try:
                res = getattr(obj, attr_name, None)
                if isinstance(res, pd.DataFrame):
                    return res
                return None
            except Exception as err:
                logger.debug("Failed attribute %s for %s: %s", attr_name, t, err)
                return None

        def _fetch_holders(_tkr=tkr):
            return (
                _safe_attr(_tkr, "institutional_holders"),
                _safe_attr(_tkr, "mutualfund_holders"),
                _safe_attr(_tkr, "major_holders"),
                _safe_attr(_tkr, "insider_transactions"),
                _safe_attr(_tkr, "insider_roster_holders"),
            )
        _res = _run_with_timeout(_fetch_holders, timeout=15)
        if _res:
            inst, mf, major, insider_tx, insider_pct = _res
    except Exception as exc:
        logger.warning("Holders fetch %s failed: %s", t, exc)

    def _df_to_rows(df: Any, cols: list[str]) -> list[dict]:
        if df is None or not isinstance(df, pd.DataFrame) or df.empty:
            return []
        out = []
        for _, row in df.iterrows():
            r = {}
            for c in cols:
                if c in row.index:
                    v = row[c]
                    if isinstance(v, (pd.Timestamp,)):
                        r[c] = v.strftime("%Y-%m-%d")
                    elif hasattr(v, "item"):
                        try:
                            r[c] = v.item()
                        except Exception:
                            r[c] = str(v)
                    else:
                        r[c] = None if pd.isna(v) else (float(v) if isinstance(v, (int, float, np.floating)) else str(v))
            out.append(r)
        return out

    # If yfinance returned no data (rate limit or unavailable)
    has_any_data = any(df is not None and isinstance(df, pd.DataFrame) and not df.empty for df in (inst, mf, major, insider_tx, insider_pct))
    if not has_any_data:
        stale = eq_cache_stale(t, "holders")
        if stale:
            logger.info("Serving stale holders for %s from SQLite", t)
            cache.set(key, stale, ttl=300)
            return stale
        # Safe fallback schema — never raise 503
        empty_res = {
            "ticker": t,
            "major_summary": None,
            "institutional": [],
            "mutualfunds": [],
            "insider_transactions": [],
            "insider_roster": [],
            "unavailable": True,
        }
        cache.set(key, empty_res, ttl=120)
        return empty_res

    major_summary = None
    if isinstance(major, pd.DataFrame) and not major.empty:
        try:
            if major.shape[1] >= 1:
                values = major.iloc[:, 0].tolist()
                labels = major.iloc[:, 1].tolist() if major.shape[1] >= 2 else major.index.tolist()
                major_summary = [{"label": str(l), "value": str(v)} for v, l in zip(values, labels)]
        except Exception:
            major_summary = None

    result = {
        "ticker": t,
        "major_summary": major_summary,
        "institutional": _df_to_rows(inst, ["Date Reported", "Holder", "pctHeld", "Shares", "Value"])[:20],
        "mutualfunds":   _df_to_rows(mf,   ["Date Reported", "Holder", "pctHeld", "Shares", "Value"])[:20],
        "insider_transactions": _df_to_rows(insider_tx, ["Start Date", "Insider", "Position", "Transaction", "Shares", "Value"])[:30],
        "insider_roster":       _df_to_rows(insider_pct, ["Name", "Position", "Most Recent Transaction", "Latest Transaction Date", "Shares Owned Directly"])[:20],
        "unavailable": False,
    }
    eq_cache_write(t, "holders", result)
    cache.set(key, result, ttl=24 * 3600)
    return result


# ---------------------------------------------------------------------------
# GET /equity/events?tickers=AAPL,MSFT
# Next earnings + next dividend date per ticker. Used by Dashboard page.
# ---------------------------------------------------------------------------
@router.get("/events")
def get_corporate_events(tickers: str = Query(..., min_length=1, max_length=512)) -> Any:
    syms = [_assert_valid_ticker(s) for s in tickers.split(",") if s.strip()]
    if not syms:
        raise HTTPException(status_code=400, detail="No valid tickers provided.")

    key = f"events_{','.join(syms)}"
    cached = cache.get(key)
    if cached is not None:
        return cached

    today = pd.Timestamp.utcnow().normalize().tz_localize(None)
    out: list[dict] = []

    for sym in syms:
        rec: dict = {"ticker": sym, "next_earnings": None, "next_dividend": None, "dividend_rate": None}
        from backend.yf_safe import _run_with_timeout
        tkr = yf.Ticker(sym)
        try:
            cal = _run_with_timeout(lambda _t=tkr: getattr(_t, "calendar", None), timeout=15) or None
            earn_date = None
            if isinstance(cal, dict):
                ev = cal.get("Earnings Date")
                if isinstance(ev, list) and ev:
                    earn_date = pd.Timestamp(ev[0])
                elif ev is not None:
                    earn_date = pd.Timestamp(ev)
            elif isinstance(cal, pd.DataFrame) and "Earnings Date" in cal.index:
                raw = cal.loc["Earnings Date"].iloc[0]
                earn_date = pd.Timestamp(raw) if raw is not None else None
            if earn_date is not None and not pd.isna(earn_date):
                earn_date = earn_date.tz_localize(None) if earn_date.tz is not None else earn_date
                if earn_date >= today:
                    rec["next_earnings"] = earn_date.strftime("%Y-%m-%d")
        except Exception as exc:
            logger.warning("Calendar fetch failed for %s: %s", sym, exc)

        try:
            divs = lse_client.dividends(sym)  # LSE first (may carry announced ex-dates), else yfinance
            if divs is None:
                divs = _run_with_timeout(lambda _t=tkr: getattr(_t, "dividends", None), timeout=10)
            if divs is not None and not divs.empty:
                last = divs.index[-1]
                last = last.tz_localize(None) if last.tz is not None else last
                if last >= today:
                    rec["next_dividend"] = last.strftime("%Y-%m-%d")
                info = {} if rec["next_dividend"] else safe_ticker_info(sym, timeout=10, retries=0, cache_fallback=True)
                ex_div = info.get("exDividendDate")
                if ex_div:
                    ex = pd.to_datetime(ex_div, unit="s", errors="coerce")
                    if pd.notna(ex) and ex >= today:
                        rec["next_dividend"] = ex.strftime("%Y-%m-%d")
                if rec["next_dividend"] is None:
                    rec["next_dividend"] = last.strftime("%Y-%m-%d")
                rec["dividend_rate"] = float(divs.iloc[-1])
        except Exception as exc:
            logger.warning("Dividend events fetch failed for %s: %s", sym, exc)
        out.append(rec)

    result = {"events": out}
    cache.set(key, result, ttl=3600)
    return result


# ---------------------------------------------------------------------------
# GET /equity/{ticker}/logo
# Returns logo URL via Clearbit (free, no key) using yfinance website lookup.
# Cached 24h. Falls back to null if domain unresolvable (frontend renders initials).
# ---------------------------------------------------------------------------
_LSE_SITES: dict[str, str] | None = None


def _lse_websites() -> dict[str, str]:
    """ticker -> company website from the local LSE company_profiles export (loaded once)."""
    global _LSE_SITES
    if _LSE_SITES is None:
        try:
            from ..lse_fundamentals import frame
            f = frame("company_profiles", columns=["symbol", "website"]).dropna()
            _LSE_SITES = {str(s).upper().replace(".", "-") if str(s).upper() in ("BRK.B", "BRK.A", "BF.B") else str(s).upper(): str(w)
                          for s, w in zip(f["symbol"], f["website"])}
        except Exception as e:
            logger.info("LSE profiles unavailable for logos (%s)", e)
            _LSE_SITES = {}
    return _LSE_SITES


@router.get("/{ticker}/logo")
def get_logo(ticker: str) -> Any:
    tk = ticker.upper().strip()
    if not re.fullmatch(r"[A-Z0-9.\-^]{1,12}", tk):
        raise HTTPException(status_code=400, detail="Invalid ticker.")

    cache_key = f"logo:{tk}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    # Local LSE company profiles first: one Yahoo call per logo exhausted the rate limit on list pages.
    site = _lse_websites().get(tk, "")
    if not site:
        try:
            site = safe_ticker_info(tk, cache_fallback=True).get("website") or ""
        except Exception as e:
            logger.warning("logo lookup failed for %s: %s", tk, e)
    domain = re.sub(r"^https?://(www\.)?", "", site).split("/")[0].strip().lower() or None if site else None

    result = {
        "ticker": tk,
        "domain": domain,
        "url": f"https://www.google.com/s2/favicons?sz=64&domain={domain}" if domain else None,
    }
    cache.set(cache_key, result, ttl=86_400)
    return result
