"""
yf_safe — resilient wrappers around yfinance with timeout, retry, and cache fallback.

Drop-in replacements for raw yf.download / yf.Ticker().info calls.
Never raises on yfinance network failures — returns empty DataFrame / {} instead.

Usage:
    from backend.yf_safe import safe_download, safe_ticker_info

    df   = safe_download("AAPL", period="1y")       # always a DataFrame (may be empty)
    info = safe_ticker_info("AAPL")                  # always a dict (may be {})
"""

import concurrent.futures
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

import requests

_DEFAULT_TIMEOUT = 30   # seconds per yfinance call
_MAX_RETRIES     = 2
_RETRY_DELAY     = 1.5  # seconds between retries
_RATE_LIMIT_COOLDOWN_S = int(os.environ.get("YF_RATE_LIMIT_COOLDOWN_S", "120"))

# Global session with browser-like headers to avoid "Invalid Crumb" / 401 errors
_SESSION = requests.Session()
_SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
})

_yf_info_cooldown_until: float = 0.0
_yf_dl_cooldown_until: float = 0.0


def _is_rate_limit_msg(text: Any) -> bool:
    s = str(text or "").lower()
    return any(tok in s for tok in ("rate limit", "too many requests", "429", "currently down"))


def _v8_chart_one(
    ticker: str,
    period: str = "1y",
    interval: str = "1d",
    start=None,
    end=None,
    timeout: float = 15.0,
) -> pd.DataFrame:
    """Direct Yahoo Finance v8 chart fallback (bypasses yfinance crumb/cookie rate limits)."""
    params: dict[str, Any] = {"interval": interval, "events": "div,splits"}
    if start is not None:
        p1 = int(pd.Timestamp(start, tz="UTC").timestamp())
        params["period1"] = p1
        if end is not None:
            params["period2"] = int(pd.Timestamp(end, tz="UTC").timestamp())
        else:
            params["period2"] = int(datetime.now(timezone.utc).timestamp())
    else:
        params["range"] = period if period in ("1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max") else "1y"

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
    resp = _SESSION.get(url, params=params, timeout=min(timeout, 15.0))
    if resp.status_code == 429:
        raise RuntimeError("Yahoo v8 rate limited (429)")
    if resp.status_code != 200:
        return pd.DataFrame()
    payload = resp.json().get("chart") or {}
    results = payload.get("result") or []
    if not results:
        return pd.DataFrame()
    res0 = results[0]
    ts = res0.get("timestamp") or []
    if not ts:
        return pd.DataFrame()
    ind = res0.get("indicators") or {}
    quote = (ind.get("quote") or [{}])[0]
    close_raw = pd.Series(quote.get("close"), dtype="float64")
    if close_raw.dropna().empty:
        return pd.DataFrame()
    open_s = pd.Series(quote.get("open"), dtype="float64")
    high_s = pd.Series(quote.get("high"), dtype="float64")
    low_s = pd.Series(quote.get("low"), dtype="float64")
    vol_s = pd.Series(quote.get("volume"), dtype="float64").fillna(0.0)

    adj_list = (ind.get("adjclose") or [{}])[0].get("adjclose")
    if adj_list and len(adj_list) == len(close_raw):
        adj_s = pd.Series(adj_list, dtype="float64")
        ratio = (adj_s / close_raw).where((close_raw > 0) & adj_s.notna(), 1.0)
        open_s = open_s * ratio
        high_s = high_s * ratio
        low_s = low_s * ratio
        close_s = adj_s.where(adj_s.notna(), close_raw)
    else:
        close_s = close_raw

    idx = pd.to_datetime(ts, unit="s", utc=True).tz_localize(None)
    if interval in ("1d", "1wk", "1mo"):
        idx = idx.normalize()
    df = pd.DataFrame({
        "Open": open_s.to_numpy(),
        "High": high_s.to_numpy(),
        "Low": low_s.to_numpy(),
        "Close": close_s.to_numpy(),
        "Volume": vol_s.to_numpy(),
    }, index=idx)
    df.index.name = "Date"
    df = df[df["Close"].notna() & (df["Close"] > 0)]
    return df[~df.index.duplicated(keep="last")].sort_index()


def _v8_chart_download(
    tickers,
    period: str = "1y",
    interval: str = "1d",
    start=None,
    end=None,
    timeout: float = 15.0,
    group_by: str = "column",
) -> pd.DataFrame:
    if isinstance(tickers, str):
        sym_list = [tickers.strip()] if tickers.strip() else []
        is_single = True
    else:
        sym_list = list(dict.fromkeys(str(t).strip() for t in tickers if str(t).strip()))
        is_single = len(sym_list) == 1
    if not sym_list:
        return pd.DataFrame()

    frames: dict[str, pd.DataFrame] = {}
    def _one(sym: str) -> tuple[str, pd.DataFrame]:
        try:
            return sym, _v8_chart_one(sym, period=period, interval=interval, start=start, end=end, timeout=timeout)
        except Exception as exc:
            logger.debug("yf_safe v8 chart %s failed: %s", sym, exc)
            return sym, pd.DataFrame()

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(sym_list))) as pool:
        for sym, fr in pool.map(_one, sym_list):
            if not fr.empty:
                frames[sym] = fr

    if not frames:
        return pd.DataFrame()
    if is_single and len(frames) == 1:
        return next(iter(frames.values()))
    fields = ("Open", "High", "Low", "Close", "Volume")
    out = pd.concat({f: pd.DataFrame({t: fr[f] for t, fr in frames.items()}) for f in fields}, axis=1)
    out.index.name = "Date"
    out.columns.names = ["Price", "Ticker"]
    if group_by == "ticker":
        out = out.swaplevel(0, 1, axis=1)
        out.columns.names = ["Ticker", "Price"]
    return out


def _run_with_timeout(fn, *args, timeout: float = _DEFAULT_TIMEOUT, **kwargs):
    """Execute fn(*args, **kwargs) in a thread with a hard timeout."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(fn, *args, **kwargs)
        try:
            return fut.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            logger.warning("yf_safe: timeout after %.0fs — %s %s", timeout, fn.__name__, args[:1])
            return None
        except Exception as exc:
            raise exc  # let caller handle non-timeout errors


def _fallback_market_data_db(
    tickers,
    period: str = "1y",
    interval: str = "1d",
    start=None,
    end=None,
) -> pd.DataFrame:
    """
    Fallback loader from local SQLite database (data/data_base_MarketData.db).
    Returns DataFrame matching yfinance output format:
    DatetimeIndex with columns Open, High, Low, Close, Volume.
    For multi-ticker, columns MultiIndex (PriceType, Ticker).
    """
    import sqlite3
    from pathlib import Path
    from datetime import datetime, timedelta

    if isinstance(tickers, str):
        sym_list = [tickers.strip().upper()]
        is_single = True
    else:
        sym_list = [str(t).strip().upper() for t in tickers if str(t).strip()]
        is_single = len(sym_list) == 1

    if not sym_list:
        return pd.DataFrame()

    db_path = Path(__file__).resolve().parent.parent / "data" / "data_base_MarketData.db"
    if not db_path.exists():
        return pd.DataFrame()

    try:
        cutoff_str = None
        if start:
            cutoff_str = str(start)[:10]
        elif period:
            period_days = {
                "1mo": 35,
                "3mo": 100,
                "6mo": 190,
                "1y": 375,
                "2y": 750,
                "5y": 1850,
                "10y": 3700,
            }.get(period, 375)
            with sqlite3.connect(str(db_path)) as conn:
                q_marks = ",".join(["?"] * len(sym_list))
                max_row = conn.execute(
                    f"SELECT MAX(timestamp) FROM market_data WHERE ticker IN ({q_marks})",
                    sym_list,
                ).fetchone()
                if max_row and max_row[0]:
                    max_dt = datetime.fromisoformat(max_row[0])
                    cutoff_str = (max_dt - timedelta(days=period_days)).strftime("%Y-%m-%d")

        with sqlite3.connect(str(db_path)) as conn:
            q_marks = ",".join(["?"] * len(sym_list))
            query = f"SELECT timestamp, ticker, open, high, low, close, volume FROM market_data WHERE ticker IN ({q_marks})"
            params = list(sym_list)
            if cutoff_str:
                query += " AND timestamp >= ?"
                params.append(cutoff_str)
            query += " ORDER BY timestamp ASC"
            df = pd.read_sql(query, conn, params=params)

        if df.empty:
            return pd.DataFrame()

        df["Date"] = pd.to_datetime(df["timestamp"]).dt.tz_localize(None)

        if is_single:
            sym = sym_list[0]
            sub = df[df["ticker"] == sym].drop_duplicates(subset=["Date"]).set_index("Date").sort_index()
            if sub.empty:
                return pd.DataFrame()
            return pd.DataFrame({
                "Open": sub["open"].astype(float),
                "High": sub["high"].astype(float),
                "Low": sub["low"].astype(float),
                "Close": sub["close"].astype(float),
                "Volume": sub["volume"].astype(float),
            })
        else:
            pivoted = {}
            for col in ["open", "high", "low", "close", "volume"]:
                cap_col = col.capitalize()
                pivoted[cap_col] = df.pivot(index="Date", columns="ticker", values=col).sort_index().ffill()
            return pd.concat(pivoted, axis=1)

    except Exception as exc:
        logger.error("yf_safe: fallback to market_data DB failed: %s", exc)
        return pd.DataFrame()


def safe_download(
    tickers,
    period: str = "1y",
    interval: str = "1d",
    timeout: float = _DEFAULT_TIMEOUT,
    retries: int = _MAX_RETRIES,
    db_fallback: bool = True,
    **kwargs,
) -> pd.DataFrame:
    """
    Wraps yf.download with timeout + retry + Yahoo v8 chart fallback.
    Falls back to local SQLite market_data.db on failure or rate-limiting (db_fallback=False skips it:
    backend.price_history runs that tier itself, with a staleness check).
    Never raises.
    """
    global _yf_dl_cooldown_until
    if time.monotonic() >= _yf_dl_cooldown_until:
        for attempt in range(retries + 1):
            try:
                result = _run_with_timeout(
                    yf.download,
                    tickers=tickers,
                    period=period,
                    interval=interval,
                    progress=False,
                    auto_adjust=True,
                    timeout=timeout,
                    **kwargs,
                )
                if result is None:
                    pass
                elif isinstance(result, pd.DataFrame) and not result.empty:
                    return result
                else:
                    logger.warning("yf_safe.safe_download: empty result from yf for %s, trying v8 chart fallback", tickers)
                    _yf_dl_cooldown_until = time.monotonic() + 30
                    break
            except Exception as exc:
                logger.warning("yf_safe.safe_download attempt %d/%d error for %s: %s",
                               attempt + 1, retries + 1, tickers, exc)
                if _is_rate_limit_msg(exc):
                    _yf_dl_cooldown_until = time.monotonic() + _RATE_LIMIT_COOLDOWN_S
                    break

            if attempt < retries:
                time.sleep(_RETRY_DELAY * (attempt + 1))

    v8_df = _v8_chart_download(
        tickers,
        period=period,
        interval=interval,
        start=kwargs.get("start"),
        end=kwargs.get("end"),
        timeout=timeout,
        group_by=kwargs.get("group_by", "column"),
    )
    if not v8_df.empty:
        return v8_df

    if not db_fallback:
        return pd.DataFrame()
    logger.info("yf_safe.safe_download: attempting local SQLite market_data.db fallback for %s", tickers)
    fallback_df = _fallback_market_data_db(
        tickers,
        period=period,
        interval=interval,
        start=kwargs.get("start"),
        end=kwargs.get("end"),
    )
    if not fallback_df.empty:
        return fallback_df

    logger.error("yf_safe.safe_download: all download and DB fallback attempts failed for %s", tickers)
    return pd.DataFrame()


def safe_ticker_info(
    ticker: str,
    timeout: float = _DEFAULT_TIMEOUT,
    retries: int = _MAX_RETRIES,
    cache_fallback: bool = True,
) -> dict[str, Any]:
    """
    Wraps yf.Ticker(ticker).info with fresh cache check + timeout + retry + rate-limit circuit breaker + SQLite cache fallback.
    Returns empty dict on total failure — never raises.
    """
    global _yf_info_cooldown_until
    from backend.equity_cache import read, read_stale, write  # lazy to avoid circular imports

    if cache_fallback:
        fresh = read(ticker, "info", ttl=4 * 3600)
        if fresh and isinstance(fresh, dict) and (fresh.get("symbol") or fresh.get("marketCap") is not None):
            return fresh

    if time.monotonic() >= _yf_info_cooldown_until:
        for attempt in range(retries + 1):
            try:
                result = _run_with_timeout(
                    lambda t=ticker: yf.Ticker(t).info,
                    timeout=timeout,
                )
                if result and isinstance(result, dict) and result.get("symbol"):
                    if cache_fallback:
                        try:
                            write(ticker, "info", result)
                        except Exception:
                            pass
                    return result
            except Exception as exc:
                logger.warning("yf_safe.safe_ticker_info attempt %d/%d for %s: %s",
                               attempt + 1, retries + 1, ticker, exc)
                if _is_rate_limit_msg(exc):
                    _yf_info_cooldown_until = time.monotonic() + _RATE_LIMIT_COOLDOWN_S
                    break

            if attempt < retries:
                time.sleep(_RETRY_DELAY * (attempt + 1))

    # All attempts failed (or in rate-limit cooldown) — try stale cache
    if cache_fallback:
        stale = read_stale(ticker, "info")
        if stale:
            logger.info("yf_safe: serving stale cache for %s info", ticker)
            return stale

    logger.error("yf_safe.safe_ticker_info: all attempts failed for %s", ticker)
    return {}


def safe_ticker_fast_info(
    ticker: str,
    timeout: float = 15,
) -> dict[str, Any]:
    """
    Wraps yf.Ticker(ticker).fast_info. Returns {} on failure.
    Lighter than full .info — good for price/market-cap only.
    """
    global _yf_info_cooldown_until
    if time.monotonic() < _yf_info_cooldown_until:
        return {}
    try:
        result = _run_with_timeout(
            lambda t=ticker: dict(yf.Ticker(t).fast_info),
            timeout=timeout,
        )
        return result or {}
    except Exception as exc:
        if _is_rate_limit_msg(exc):
            _yf_info_cooldown_until = time.monotonic() + _RATE_LIMIT_COOLDOWN_S
        logger.warning("yf_safe.safe_ticker_fast_info for %s: %s", ticker, exc)
        return {}
