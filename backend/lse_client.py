"""
London Strategic Edge (LSE) market data client: primary provider for the decision engine.

REST vault (same endpoints as the official `lse-data` SDK, called with httpx, no SDK dependency):
  GET https://api.londonstrategicedge.com/vault/catalog                -> instruments (symbol, dataset, country)
  GET https://api.londonstrategicedge.com/vault/candles?symbol=..&timeframe=1d&start=..&end=..&limit=..&order=asc
  GET https://api.londonstrategicedge.com/vault/ref/<dataset>?symbol=..  -> dividends, stock_splits,
      company_profiles, stock_fundamentals, financial_reports (dividends/splits filter on effective_date)
Auth header: x-api-key: $LSE_API_KEY. Data licence: personal research and trading, no redistribution.
Limits: 100 query calls per minute, 5000 rows per page. A 429 pauses every LSE query for _COOLDOWN_S so
callers fall straight through to their next provider instead of hammering the vault.
Stock/ETF candles are split adjusted only (no dividend adjustment, unlike yfinance auto_adjust=True).

Symbol mapping (Capitalis uses Yahoo-style tickers internally), verified against the live catalog:
  - the vault equity universe is US listings (country = issuer country): ASML, SAP, NVO are
    the USD ADRs, NOT the Euronext/Xetra/Copenhagen lines. A suffixed ticker (ASML.AS, SAP.DE)
    is therefore never mapped to its root; it is served by LSE only on an exact catalog match.
  - plain US tickers and ETFs map 1:1; share classes try BRK-B / BRK.B / BRK/B
  - a symbol can exist in several datasets (AAPL is both "stocks" and "options"): the row is
    chosen by dataset priority and the dataset is pinned on every candles call
  - FX pairs: Capitalis "USDEUR=X" -> LSE "USD/EUR", or 1 / "EUR/USD"
  - daily candles are split-adjusted (checked on ORLY 15:1, June 2025)
"""

from __future__ import annotations

import collections
import concurrent.futures
import io
import logging
import os
import threading
import time
from datetime import date, timedelta
from typing import Any

import httpx
import pandas as pd

from .cache.memory_cache import MemoryCache, cache

logger = logging.getLogger(__name__)

VAULT_URL = os.environ.get("LSE_VAULT_URL", "https://api.londonstrategicedge.com/vault").rstrip("/")
_UA = "capitalis-decision (+https://capitalis.io)"
_CATALOG_TTL = 24 * 3600
_PERIOD_DAYS = {"6mo": 200, "1y": 400, "2y": 760, "5y": 1850, "10y": 3700}
_COOLDOWN_S = 60
_REF_TTL = 24 * 3600
# Datasets usable as a price series for a ticker, in priority order. Options, economics, etc. never are.
_DATASET_PRIORITY = ("stocks", "etf", "fx", "forex", "indices", "index", "commodities", "commodity", "crypto")
_ISO2_COUNTRY = {
    "US": "United States", "GB": "United Kingdom", "UK": "United Kingdom", "FR": "France", "DE": "Germany",
    "NL": "Netherlands", "IT": "Italy", "ES": "Spain", "BE": "Belgium", "PT": "Portugal", "FI": "Finland",
    "AT": "Austria", "IE": "Ireland", "CH": "Switzerland", "SE": "Sweden", "DK": "Denmark", "NO": "Norway",
    "CA": "Canada", "JP": "Japan", "HK": "Hong Kong", "CN": "China", "TW": "Taiwan", "KR": "South Korea",
    "AU": "Australia", "IL": "Israel", "BR": "Brazil", "IN": "India", "LU": "Luxembourg", "BM": "Bermuda",
    "KY": "Cayman Islands", "JE": "Jersey", "SG": "Singapore", "MX": "Mexico", "AR": "Argentina", "UY": "Uruguay",
}
# GICS sector names -> Yahoo taxonomy used by the scored universe CSV, so exposures do not split
# "Technology" and "Information Technology" into two buckets.
_YAHOO_SECTOR = {
    "information technology": "Technology", "health care": "Healthcare", "financials": "Financial Services",
    "consumer discretionary": "Consumer Cyclical", "consumer staples": "Consumer Defensive",
    "materials": "Basic Materials", "communication services": "Communication Services",
    "telecommunication services": "Communication Services", "industrials": "Industrials", "energy": "Energy",
    "utilities": "Utilities", "real estate": "Real Estate",
}

# Reference rows (dividends, splits, profiles) per symbol: own store so a large universe cannot evict
# the shared app cache (512 entries).
_ref_cache = MemoryCache()
_ref_cache.MAX_SIZE = 2048


V3_URL = os.environ.get("LSE_V3_URL", "https://download.londonstrategicedge.com/v3").rstrip("/")
# LSE Data 3.0 markets served by /v3/export for suffixed listings (spelled without the suffix there).
_V3_MARKET = {"L": "uk_stocks", "TO": "ca_stocks"}


class _RateLimiter:
    """Sliding-window limiter shared by every LSE call: the free plan allows 60 calls a minute, and a
    burst above it costs a 60 s cooldown. Callers wait instead of tripping it."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._calls: collections.deque[float] = collections.deque()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                while self._calls and now - self._calls[0] > 60.0:
                    self._calls.popleft()
                if len(self._calls) < self.per_minute:
                    self._calls.append(now)
                    return
                wait = 60.0 - (now - self._calls[0]) + 0.05
            time.sleep(max(wait, 0.05))


_limiter = _RateLimiter(int(os.environ.get("LSE_CALLS_PER_MINUTE", "55")))
_v3_download = threading.Lock()     # one download open per key on LSE Data 3.0


_ref_state = {"retired": False}     # True once /vault/ref answered 410 (LSE Data 3.0)


class LSEError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"LSE {status}: {message}")
        self.status = status
        self.message = message


def api_key() -> str:
    return os.environ.get("LSE_API_KEY", "").strip()


def enabled() -> bool:
    return bool(api_key())


def cooling_down() -> bool:
    return cache.get("lse:cooldown") is not None


def available() -> bool:
    """Key configured and not paused by a recent rate limit."""
    return enabled() and not cooling_down()


def _get(path: str, params: dict[str, Any] | None = None, timeout: float = 30.0, retries: int = 4) -> Any:
    """GET with backoff on 429: the key allows few concurrent requests ("retry shortly")."""
    query = {k: v for k, v in (params or {}).items() if v is not None}
    for attempt in range(retries + 1):
        _limiter.acquire()
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.get(f"{VAULT_URL}{path}", params=query,
                                  headers={"x-api-key": api_key(), "User-Agent": _UA})
        except httpx.HTTPError as exc:
            raise LSEError(0, exc.__class__.__name__) from exc
        if resp.status_code == 429 and attempt < retries:
            time.sleep(0.4 * 2 ** attempt)
            continue
        if resp.status_code != 200:
            raise LSEError(resp.status_code, resp.text[:200])
        return resp.json()
    raise LSEError(429, "rate limited")


def _query(path: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> Any:
    """Metered endpoints (/candles, /ref/*): a 429 surviving _get's backoff pauses LSE for _COOLDOWN_S."""
    if cooling_down():
        raise LSEError(429, "cooldown")
    try:
        return _get(path, params, timeout)
    except LSEError as exc:
        if exc.status == 429:
            cache.set("lse:cooldown", True, ttl=_COOLDOWN_S)
            logger.warning("LSE rate limit persists: LSE queries paused for %ss, callers fall back", _COOLDOWN_S)
        raise


# ---------------------------------------------------------------------------
# Catalog & symbol resolution
# ---------------------------------------------------------------------------

def catalog() -> list[dict[str, Any]]:
    hit = cache.get("lse:catalog")
    if hit is not None:
        return hit
    rows = _get("/catalog", timeout=60.0)
    rows = rows if isinstance(rows, list) else rows.get("rows", rows.get("data", []))
    cache.set("lse:catalog", rows, ttl=_CATALOG_TTL)
    return rows


def _index() -> dict[str, dict[str, Any]]:
    """symbol -> best catalog row (dataset priority), price-capable datasets only."""
    hit = cache.get("lse:catalog_index")
    if hit is not None:
        return hit
    rank = {d: i for i, d in enumerate(_DATASET_PRIORITY)}
    idx: dict[str, dict[str, Any]] = {}
    for r in catalog():
        sym = str(r.get("symbol", "")).upper()
        ds = str(r.get("dataset", "")).lower()
        if not sym or ds not in rank:
            continue
        cur = idx.get(sym)
        if cur is None or rank[ds] < rank[str(cur.get("dataset", "")).lower()]:
            idx[sym] = r
    cache.set("lse:catalog_index", idx, ttl=_CATALOG_TTL)
    return idx


def _country(row: dict[str, Any]) -> str:
    return str(row.get("country_name") or row.get("country") or "").strip().lower()


def resolve_symbol(ticker: str) -> str | None:
    """Capitalis/Yahoo ticker -> LSE vault symbol, or None when LSE cannot serve it safely."""
    t = ticker.strip().upper()
    idx = _index()
    if t.endswith("=X") and len(t) == 8:
        pair = f"{t[:3]}/{t[3:6]}"
        return pair if pair in idx else None
    if t.startswith("^"):
        return None
    if "." in t and len(t.rsplit(".", 1)[1]) <= 2 and t.rsplit(".", 1)[1] not in ("A", "B", "C"):
        # Exchange-suffixed local listing: exact match only, never the root (root = US ADR, other currency).
        return t if t in idx else None
    for cand in (t, t.replace("-", "."), t.replace("-", "/"), t.replace(".", "-")):
        if cand in idx:
            return cand
    return None


def country_of(ticker: str) -> str | None:
    sym = resolve_symbol(ticker)
    row = _index().get(sym) if sym else None
    c = _country(row) if row else ""
    return c.title() if c else None


# ---------------------------------------------------------------------------
# Daily candles
# ---------------------------------------------------------------------------

def _rows_to_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df.columns = [str(c).lower() for c in df.columns]
    tcol = next((c for c in ("ts", "timestamp", "date", "datetime", "time") if c in df.columns), None)
    if tcol is None or "close" not in df.columns:
        return pd.DataFrame()
    idx = pd.to_datetime(df[tcol], utc=True, errors="coerce").dt.tz_localize(None).dt.normalize()
    out = pd.DataFrame({
        "Open": pd.to_numeric(df.get("open", df["close"]), errors="coerce"),
        "High": pd.to_numeric(df.get("high", df["close"]), errors="coerce"),
        "Low": pd.to_numeric(df.get("low", df["close"]), errors="coerce"),
        "Close": pd.to_numeric(df["close"], errors="coerce"),
    })
    if "volume" in df.columns:
        out["Volume"] = pd.to_numeric(df["volume"], errors="coerce")
    out.index = idx
    out = out[out.index.notna() & (out["Close"] > 0)]
    return out[~out.index.duplicated(keep="last")].sort_index()


def daily_candles(symbol: str, start: date, end: date | None = None, dataset: str | None = None) -> pd.DataFrame:
    """All daily bars between start and end, paging on the 5000-row cap."""
    frames: list[pd.DataFrame] = []
    cursor = start
    for _ in range(10):
        rows = _query("/candles", {
            "symbol": symbol, "timeframe": "1d", "order": "asc", "limit": 5000, "dataset": dataset,
            "start": cursor.isoformat(), "end": end.isoformat() if end else None,
        })
        frame = _rows_to_frame(rows if isinstance(rows, list) else rows.get("rows", []))
        if frame.empty:
            break
        frames.append(frame)
        if len(frame) < 5000:
            break
        cursor = (frame.index[-1] + timedelta(days=1)).date()
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames)
    return out[~out.index.duplicated(keep="last")].sort_index()


def v3_daily_candles(market: str, symbol: str, start: date, end: date | None = None) -> pd.DataFrame:
    """Split-adjusted daily bars from LSE Data 3.0 (/v3/export, CSV) for uk_stocks / ca_stocks / us_stocks."""
    params = {"market": market, "symbol": symbol, "timeframe": "1d", "from": start.isoformat(),
              "to": (end or date.today() + timedelta(days=1)).isoformat(), "format": "csv",
              "adjusted": 1, "data": "candles"}
    for attempt in range(4):
        _limiter.acquire()
        with _v3_download:
            try:
                with httpx.Client(timeout=60.0, follow_redirects=True) as client:
                    resp = client.get(f"{V3_URL}/export", params=params, headers={"X-API-Key": api_key(), "User-Agent": _UA})
            except httpx.HTTPError as exc:
                raise LSEError(0, exc.__class__.__name__) from exc
        if resp.status_code == 429 and attempt < 3:
            time.sleep(min(float(resp.headers.get("Retry-After", "2") or 2), 20.0))
            continue
        if resp.status_code == 404:
            return pd.DataFrame()
        if resp.status_code != 200:
            raise LSEError(resp.status_code, resp.text[:200])
        raw = pd.read_csv(io.StringIO(resp.text))
        if raw.empty or "close" not in raw.columns:
            return pd.DataFrame()
        raw["ts"] = raw["date"] if "date" in raw.columns else raw["time"]
        return _rows_to_frame(raw.to_dict(orient="records"))
    raise LSEError(429, "rate limited")


def _v3_route(ticker: str) -> tuple[str, str] | None:
    t = ticker.strip().upper()
    if "." not in t:
        return None
    root, suffix = t.rsplit(".", 1)
    market = _V3_MARKET.get(suffix)
    return (market, root) if market else None


def fetch_many(tickers: list[str], period: str = "2y", workers: int = 1,
               start: date | None = None) -> dict[str, pd.DataFrame]:
    """
    OHLC(V) per Capitalis ticker from LSE, from `start` (default: `period` back) to today. FX pairs
    are inverted when the vault only carries the reverse pair. Tickers LSE cannot serve are absent.
    """
    if not available():
        return {}
    start = start or date.today() - timedelta(days=_PERIOD_DAYS.get(period, 760))
    try:
        idx = _index()
    except LSEError as exc:
        logger.warning("LSE catalog unavailable (%s): falling back", exc)
        return {}

    plan: dict[str, tuple[str, bool]] = {}
    v3_plan: dict[str, tuple[str, str]] = {}
    for t in tickers:
        sym = resolve_symbol(t)
        if sym:
            plan[t] = (sym, False)
        elif t.upper().endswith("=X") and len(t) == 8:
            inverse = f"{t[3:6].upper()}/{t[:3].upper()}"
            if inverse in idx:
                plan[t] = (inverse, True)
        elif (route := _v3_route(t)) is not None:
            v3_plan[t] = route
    for t, (market, sym) in v3_plan.items():
        plan[t] = (f"v3:{market}:{sym}", False)

    def _one(item: tuple[str, tuple[str, bool]]) -> tuple[str, pd.DataFrame]:
        t, (sym, invert) = item
        try:
            if sym.startswith("v3:"):
                _, market, root = sym.split(":", 2)
                return t, v3_daily_candles(market, root, start)
            frame = daily_candles(sym, start, dataset=idx.get(sym, {}).get("dataset"))
        except LSEError as exc:
            if exc.message != "cooldown":
                logger.info("LSE candles %s failed: %s", sym, exc)
            return t, pd.DataFrame()
        if invert and not frame.empty:
            frame = pd.DataFrame({"Open": 1.0 / frame["Open"], "High": 1.0 / frame["Low"],
                                  "Low": 1.0 / frame["High"], "Close": 1.0 / frame["Close"]}, index=frame.index)
        return t, frame

    out: dict[str, pd.DataFrame] = {}
    if not plan:
        return out
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(plan))) as pool:
        for t, frame in pool.map(_one, plan.items()):
            if not frame.empty:
                out[t] = frame
    return out


# ---------------------------------------------------------------------------
# Reference datasets (/ref/<dataset>)
# Live row keys (values come back as strings):
#   dividends:        effective_date (ex-date), dividend_amount, currency, dividend_type, payment_date
#   stock_splits:     effective_date, split_from, split_to (NVDA 2024-06-10: 1 -> 10)
#   company_profiles: company_name, sector, industry, country (ISO-2), exchange, currency, isin, is_adr, is_etf
# Parsers also accept common alternates and return None when nothing parses, so callers fall back
# to yfinance instead of guessing. Candles are already split adjusted: never re-apply splits to them.
# ---------------------------------------------------------------------------

def _rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        return payload.get("rows") or payload.get("data") or []
    return []


def ref_rows(dataset: str, ticker: str, **params: Any) -> list[dict[str, Any]] | None:
    """
    Rows of one reference dataset for a Capitalis ticker. [] = vault has none on file for this
    LSE-listed symbol (e.g. AMZN dividends); None = LSE cannot answer (no key, unmapped, error).
    """
    if not available():
        return None
    try:
        sym = resolve_symbol(ticker)
    except LSEError as exc:
        logger.warning("LSE catalog unavailable (%s): falling back", exc)
        return None
    if not sym and _v3_route(ticker):
        sym = ticker.strip().upper()      # bulk reference collections key UK / CA lines with their suffix
    if not sym or "/" in sym:
        return None
    key = f"{dataset}:{sym}:{sorted(params.items())}"
    hit = _ref_cache.get(key)
    if hit is not None:
        return hit
    rows: list[dict[str, Any]] | None = None
    if not _ref_state["retired"]:
        try:
            rows = _rows(_query(f"/ref/{dataset}", {"symbol": sym, "limit": 5000, **params}))
        except LSEError as exc:
            if exc.status == 410:
                # LSE Data 3.0 retired /vault/ref/*: switch to the bulk v3 exports for the process lifetime.
                _ref_state["retired"] = True
                logger.info("LSE /vault/ref retired (410): reference rows now come from bulk v3 exports")
            elif exc.status == 404:
                rows = []
            else:
                if exc.message != "cooldown":
                    logger.info("LSE ref %s %s failed: %s", dataset, sym, exc)
                return None
    if rows is None:
        from . import lse_fundamentals
        try:
            rows = lse_fundamentals.rows_for(dataset, sym)
        except Exception as exc:
            logger.info("LSE reference %s %s failed: %s", dataset, sym, exc)
            return None
        if rows is None:
            return None
        if params:
            rows = [r for r in rows if all(str(r.get(k, "")) == str(v) for k, v in params.items())]
    rows = [{str(k).lower(): v for k, v in r.items()} for r in rows if isinstance(r, dict)]
    _ref_cache.set(key, rows, ttl=_REF_TTL)
    return rows


def _pick(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    return next((row[k] for k in keys if row.get(k) not in (None, "")), None)


_DATE_KEYS = ("effective_date", "ex_date", "ex_dividend_date", "execution_date", "date")
_DIVIDEND_KEYS = ("dividend_amount", "cash_amount", "amount", "dividend", "value")


def _dated_series(rows: list[dict[str, Any]], values: list[float | None]) -> pd.Series | None:
    idx = pd.to_datetime([_pick(r, _DATE_KEYS) for r in rows], errors="coerce", utc=True).tz_localize(None).normalize()
    s = pd.Series(pd.to_numeric(pd.Series(values, dtype="object"), errors="coerce").to_numpy(dtype=float), index=idx)
    s = s[s.index.notna() & s.notna() & (s > 0)].sort_index()
    s = s[~s.index.duplicated(keep="last")]
    return s if not s.empty else None


def dividends(ticker: str) -> pd.Series | None:
    """
    Cash dividend per share indexed by ex-date (yfinance Ticker.dividends shape): empty when none on
    file, None when LSE cannot answer. Amounts are as declared, NOT split adjusted (NVDA 2023: 0.04).
    """
    rows = ref_rows("dividends", ticker)
    if rows is None:
        return None
    if not rows:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]), name="Dividends")
    s = _dated_series(rows, [_pick(r, _DIVIDEND_KEYS) for r in rows])
    if s is not None:
        s.name = "Dividends"
    return s


def _split_ratio(row: dict[str, Any]) -> float | None:
    """New shares per old share (yfinance convention: 4.0 for a 4-for-1, 0.1 for a 1-for-10)."""
    try:
        for new, old in (("split_to", "split_from"), ("to_factor", "for_factor"), ("numerator", "denominator")):
            if row.get(new) not in (None, "") and row.get(old) not in (None, ""):
                return float(row[new]) / float(row[old])
        raw = _pick(row, ("ratio", "split_ratio", "factor"))
        if raw is None:
            return None
        if isinstance(raw, str):
            for sep in (":", "-for-", "/", " for "):
                if sep in raw:
                    a, b = raw.split(sep, 1)
                    return float(a) / float(b)
        return float(raw)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def splits(ticker: str) -> pd.Series | None:
    """Split ratio indexed by effective date (yfinance Ticker.splits shape); empty when none, None when unknown."""
    rows = ref_rows("stock_splits", ticker)
    if rows is None:
        return None
    if not rows:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]), name="Stock Splits")
    s = _dated_series(rows, [_split_ratio(r) for r in rows])
    if s is not None:
        s.name = "Stock Splits"
    return s


_PROFILE_KEYS: dict[str, tuple[str, ...]] = {
    "name": ("name", "company_name", "long_name", "longname"),
    "sector": ("sector", "gics_sector"),
    "industry": ("industry", "gics_industry", "sub_industry"),
    "country": ("country_name", "country", "hq_country"),
    "exchange": ("exchange", "primary_exchange"),
    "currency": ("currency",),
    "website": ("website", "url"),
    "description": ("description", "business_summary"),
    "isin": ("isin",),
    "is_adr": ("is_adr",),
    "is_etf": ("is_etf",),
}


def company_profile(ticker: str) -> dict[str, str]:
    """Normalised profile {name, sector, industry, country, ...}; only fields LSE returned."""
    rows = ref_rows("company_profiles", ticker)
    if not rows:
        return {}
    row = rows[-1]
    out: dict[str, str] = {}
    for field, keys in _PROFILE_KEYS.items():
        v = _pick(row, keys)
        if v is not None and str(v).strip():
            out[field] = str(v).strip()
    if "country" in out and len(out["country"]) == 2:
        out["country"] = _ISO2_COUNTRY.get(out["country"].upper(), out["country"])
    if "sector" in out:
        out["sector"] = _YAHOO_SECTOR.get(out["sector"].lower(), out["sector"])
    return out
