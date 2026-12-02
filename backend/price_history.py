"""
Daily price history for the whole app: the single entry point for OHLC(V) history.

Provider chain per ticker, first fresh series wins:
  per-ticker cache (PRICE_HISTORY_TTL) -> London Strategic Edge (LSE_API_KEY)
  -> yfinance in chunks of CHUNK tickers (large batches trip Yahoo rate limits)
  -> local SQLite market DB (data/data_base_MarketData.db, a frozen snapshot).
Staleness: a series whose last print is older than MARKET_DATA_MAX_STALENESS_DAYS (vs today, or vs
`end` when given) is a miss and the next provider is tried. When no provider has a fresh series the
ticker is dropped and logged, never silently served off the frozen DB. max_staleness_days=0 disables
the guard (the decision engine flags staleness itself, with the last print date).

Output keeps the yfinance >= 0.2.48 layout callers already parse: DatetimeIndex "Date", columns
(Price, Ticker) MultiIndex, or (Ticker, Price) with group_by="ticker". Provider per ticker is logged,
returned in df.attrs["sources"] and kept for sources().

Adjustment: LSE candles are split adjusted, price only (the right input for levels: SMA, ATR, stops,
limit prices, charts). total_return=True back-adjusts LSE equity series for cash dividends with the
yfinance auto_adjust method, for return / risk analytics; a series that cannot be adjusted then falls
through to Yahoo. Yahoo-served series are always auto-adjusted (total return).
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable

import numpy as np
import pandas as pd

from . import lse_client
from .cache.memory_cache import MemoryCache
from .yf_safe import _fallback_market_data_db, safe_download

logger = logging.getLogger(__name__)

FIELDS = ("Open", "High", "Low", "Close", "Volume")
CHUNK = 20
MAX_STALENESS_DAYS = int(os.environ.get("MARKET_DATA_MAX_STALENESS_DAYS", "10"))
_TTL = int(os.environ.get("PRICE_HISTORY_TTL", "900"))
_SRC_TTL = 6 * 3600
_MAX_START = date(1990, 1, 1)
_OFFSETS = {
    "1mo": pd.DateOffset(months=1), "3mo": pd.DateOffset(months=3), "6mo": pd.DateOffset(months=6),
    "1y": pd.DateOffset(years=1), "2y": pd.DateOffset(years=2), "3y": pd.DateOffset(years=3),
    "5y": pd.DateOffset(years=5), "10y": pd.DateOffset(years=10),
}
_TAIL = {"1d": 1, "5d": 5}
_RESAMPLE = {"1wk": "W-MON", "1mo": "MS"}

# Own store: one entry per ticker, so a large universe cannot evict the shared app cache (512 entries).
_store = MemoryCache()
_store.MAX_SIZE = 1024

# Disk layer: a series fetched once (LSE or Yahoo) is reused across processes for DISK_TTL_H hours,
# so restarts and batch jobs do not re-hit rate-limited providers. Git-ignored (LSE licence).
DISK_DIR = Path(__file__).resolve().parent.parent / "data" / "prices"
DISK_TTL_H = float(os.environ.get("PRICE_HISTORY_DISK_TTL_H", "20"))


def _disk_path(t: str) -> Path:
    return DISK_DIR / (t.replace("/", "_").replace("^", "IDX_").replace("=", "_") + ".parquet")


def _disk_read(t: str) -> tuple[date, pd.DataFrame, str] | None:
    path = _disk_path(t)
    try:
        if not path.exists() or (time.time() - path.stat().st_mtime) > DISK_TTL_H * 3600:
            return None
        raw = pd.read_parquet(path)
        provider, fetch_start = str(raw["_provider"].iloc[0]), date.fromisoformat(str(raw["_fetch_start"].iloc[0]))
        return fetch_start, raw.drop(columns=["_provider", "_fetch_start"]), provider
    except Exception:
        return None


def _disk_write(t: str, fetch_start: date, frame: pd.DataFrame, provider: str) -> None:
    try:
        DISK_DIR.mkdir(parents=True, exist_ok=True)
        frame.assign(_provider=provider, _fetch_start=fetch_start.isoformat()).to_parquet(_disk_path(t))
    except Exception as exc:
        logger.debug("price_history: disk cache write failed for %s: %s", t, exc)


@dataclass(frozen=True)
class _Window:
    fetch_start: date               # earliest day providers are asked for (cache coverage)
    start: pd.Timestamp | None      # inclusive slice start
    end: pd.Timestamp | None        # exclusive slice end (yfinance semantics)
    tail: int | None                # "1d" / "5d": last N sessions per ticker


def _window(period: str, start: Any, end: Any, today: date) -> _Window:
    stop = pd.Timestamp(end).normalize() if end is not None else None
    if start is not None:
        first = pd.Timestamp(start).normalize()
        return _Window(first.date(), first, stop, None)
    if period in _TAIL:
        return _Window(today - timedelta(days=7 + 2 * _TAIL[period]), None, stop, _TAIL[period])
    if period == "max":
        return _Window(_MAX_START, None, stop, None)
    if period != "ytd" and period not in _OFFSETS:
        logger.warning("price_history: unknown period %r served as 1y (valid: %s, ytd, max)", period, ", ".join(_OFFSETS))
    first = pd.Timestamp(today.year, 1, 1) if period == "ytd" else pd.Timestamp(today) - _OFFSETS.get(period, _OFFSETS["1y"])
    return _Window(first.date(), first, stop, None)


def _symbols(tickers: str | Iterable[str]) -> list[str]:
    raw = [tickers] if isinstance(tickers, str) else list(tickers)
    return list(dict.fromkeys(str(t).strip().upper() for t in raw if t and str(t).strip()))


def _clean(frame: pd.DataFrame | None) -> pd.DataFrame:
    if frame is None or frame.empty or "Close" not in frame.columns:
        return pd.DataFrame()
    out = frame[[f for f in FIELDS if f in frame.columns]].apply(pd.to_numeric, errors="coerce")
    idx = pd.DatetimeIndex(pd.to_datetime(out.index))
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    out.index = idx.normalize()
    out = out[out["Close"].notna() & (out["Close"] > 0)]
    return out[~out.index.duplicated(keep="last")].sort_index()


def _slice(frame: pd.DataFrame, win: _Window) -> pd.DataFrame:
    out = frame
    if win.start is not None:
        out = out[out.index >= win.start]
    if win.end is not None:
        out = out[out.index < win.end]
    return out.tail(win.tail) if win.tail else out


def split_by_ticker(raw: pd.DataFrame | None, tickers: list[str]) -> dict[str, pd.DataFrame]:
    """yfinance / DB-fallback layouts ((Price, Ticker), (Ticker, Price) or flat single) -> {ticker: OHLCV}."""
    out: dict[str, pd.DataFrame] = {}
    if raw is None or not isinstance(raw, pd.DataFrame) or raw.empty:
        return out
    if isinstance(raw.columns, pd.MultiIndex):
        lvl0 = set(raw.columns.get_level_values(0))
        for t in tickers:
            cols = {}
            for f in FIELDS:
                if f in lvl0 and t in raw[f].columns:
                    cols[f] = raw[f][t]
                elif (t, f) in raw.columns:
                    cols[f] = raw[(t, f)]
            frame = pd.DataFrame(cols).dropna(how="all")
            if not frame.empty and "Close" in frame:
                out[t] = frame
    elif len(tickers) == 1 and "Close" in raw.columns:
        frame = raw[[f for f in FIELDS if f in raw.columns]].dropna(how="all")
        if not frame.empty:
            out[tickers[0]] = frame
    return out


def _assemble(frames: dict[str, pd.DataFrame], group_by: str) -> pd.DataFrame:
    if not frames:
        return pd.DataFrame()
    idx = frames[next(iter(frames))].index
    for fr in frames.values():
        idx = idx.union(fr.index)
    per_field = {
        f: pd.DataFrame({t: fr[f] if f in fr else pd.Series(np.nan, index=fr.index) for t, fr in frames.items()}).reindex(idx)
        for f in FIELDS
    }
    out = pd.concat(per_field, axis=1)
    out.index.name = "Date"
    out.columns.names = ["Price", "Ticker"]
    if group_by == "ticker":
        out = out.swaplevel(0, 1, axis=1)
        out = out[[(t, f) for t in frames for f in FIELDS]]
        out.columns.names = ["Ticker", "Price"]
    return out


def _resample(frame: pd.DataFrame, rule: str) -> pd.DataFrame:
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    out = frame.resample(rule, label="left", closed="left").agg({f: a for f, a in agg.items() if f in frame})
    return out.dropna(subset=["Close"])


def _total_return(t: str, frame: pd.DataFrame) -> pd.DataFrame | None:
    """
    Back-adjusts a split-adjusted LSE series for cash dividends: every bar before an ex-date scales by
    (1 - D / last close before the ex-date), compounded (yfinance auto_adjust). LSE dividend amounts
    are not split adjusted, so D is divided by the ratios of later splits. None when the dividend or
    split history cannot be read.
    """
    try:
        sym = lse_client.resolve_symbol(t)
    except lse_client.LSEError:
        return None
    if t.endswith("=X") or "/" in (sym or ""):
        return frame                                        # FX, crypto: no distributions
    divs = lse_client.dividends(t)
    if divs is None:
        return None
    if divs.empty:
        return frame
    close = frame["Close"]
    divs = divs[divs.index <= close.index[-1]]              # announced ex-dates adjust once they pass
    if divs.empty:
        return frame
    spl = lse_client.splits(t)
    if spl is None:
        return None
    later = np.array([spl[spl.index > d].prod() for d in divs.index], dtype=float)
    pos = close.index.searchsorted(divs.index) - 1          # last bar strictly before each ex-date
    ok = pos >= 0
    mult = 1.0 - (divs.to_numpy()[ok] / later[ok]) / close.to_numpy()[pos[ok]]
    good = (mult > 0) & (mult < 1)
    step = np.ones(len(close))
    np.multiply.at(step, pos[ok][good], mult[good])
    factor = np.cumprod(step[::-1])[::-1]                   # product over ex-dates after each bar
    out = frame.copy()
    for f in ("Open", "High", "Low", "Close"):
        if f in out:
            out[f] = out[f].to_numpy() * factor
    return out


def sources(tickers: Iterable[str]) -> dict[str, str]:
    """Provider that last served each ticker today (lse | yahoo | db), when known."""
    today = date.today().isoformat()
    return {t: src for t in tickers if (src := _store.get(f"src:{t}:{today}"))}


def download(
    tickers: str | Iterable[str],
    period: str = "1y",
    interval: str = "1d",
    start: Any = None,
    end: Any = None,
    group_by: str = "column",
    max_staleness_days: int | None = None,
    total_return: bool = False,
    **kwargs: Any,
) -> pd.DataFrame:
    """
    Drop-in for yf.download / safe_download on daily data (interval 1d, or 1wk / 1mo resampled from
    daily). Other intervals pass straight to safe_download. Never raises on provider failures.
    total_return=True: dividend-adjusted closes on every provider (returns, vol, Sharpe, backtests).
    """
    syms = _symbols(tickers)
    if not syms:
        return pd.DataFrame()
    # yf.download options (progress, auto_adjust, threads...) are fixed by safe_download; passing them
    # again would raise inside its retry loop and silently degrade to the DB tier.
    kwargs = {k: v for k, v in kwargs.items() if k in ("timeout", "retries")}
    if interval not in ("1d", *_RESAMPLE):
        extra = {"group_by": group_by} if group_by == "ticker" else {}
        return safe_download(tickers, period=period, interval=interval, start=start, end=end, **extra, **kwargs)

    today = date.today()
    win = _window(period, start, end, today)
    max_age = MAX_STALENESS_DAYS if max_staleness_days is None else max_staleness_days
    ref_day = pd.Timestamp(today) if win.end is None else min(pd.Timestamp(today), win.end - pd.Timedelta(days=1))
    cacheable = win.end is None

    frames: dict[str, pd.DataFrame] = {}
    served: dict[str, str] = {}
    stale: dict[str, tuple[pd.Timestamp, str]] = {}
    unadjustable: set[str] = set()

    def accept(t: str, frame: pd.DataFrame | None, provider: str, store: bool = True) -> None:
        full = _clean(frame)
        if full.empty:
            return
        if store and cacheable:                         # raw series; adjustment and staleness are per request
            _store.set(f"px:{t}:{today.isoformat()}", (win.fetch_start, full, provider), ttl=_TTL)
            if provider in ("lse", "yahoo"):
                _disk_write(t, win.fetch_start, full, provider)
        view = full
        if total_return and provider == "lse":
            view = _total_return(t, full)
            if view is None:                            # dividend history unreadable: let Yahoo serve it
                unadjustable.add(t)
                return
        part = _slice(view, win)
        if part.empty:
            return
        last = part.index[-1]
        if max_age > 0 and (ref_day - last).days > max_age:
            if t not in stale or last > stale[t][0]:
                stale[t] = (last, provider)
            return
        frames[t], served[t] = part, provider

    todo: list[str] = []
    for t in syms:
        hit = _store.get(f"px:{t}:{today.isoformat()}")
        if hit is None and cacheable:
            hit = _disk_read(t)
            if hit is not None:
                _store.set(f"px:{t}:{today.isoformat()}", hit, ttl=_TTL)
        if hit is not None and hit[0] <= win.fetch_start:
            accept(t, hit[1], hit[2], store=False)
        if t not in frames:
            todo.append(t)

    lse_todo = [t for t in todo if t not in unadjustable]
    if lse_todo and lse_client.available():
        try:
            got = lse_client.fetch_many(lse_todo, start=win.fetch_start)
        except Exception as exc:  # provider failure must never break a page
            logger.warning("price_history: LSE batch failed (%s), falling back", exc)
            got = {}
        for t, frame in got.items():
            accept(t, frame, "lse")
        todo = [t for t in todo if t not in frames]

    for i in range(0, len(todo), CHUNK):
        chunk = todo[i:i + CHUNK]
        raw = safe_download(chunk, period=period, interval="1d", start=start, end=end, db_fallback=False, **kwargs)
        for t, frame in split_by_ticker(raw, chunk).items():
            accept(t, frame, "yahoo")
        if i + CHUNK < len(todo):
            time.sleep(0.6)
    todo = [t for t in todo if t not in frames]

    if todo:
        raw = _fallback_market_data_db(todo, period=period if period in _OFFSETS or period in _TAIL else "10y",
                                       start=start, end=end)
        for t, frame in split_by_ticker(raw, todo).items():
            accept(t, frame, "db", store=False)

    dropped = {t: v for t, v in stale.items() if t not in frames}
    for t, (last, provider) in dropped.items():
        logger.warning("price_history: %s rejected, freshest series (%s) last printed %s, older than %sd",
                       t, provider, last.date().isoformat(), max_age)

    out_frames = {t: frames[t] for t in syms if t in frames}
    if interval in _RESAMPLE:
        out_frames = {t: r for t, fr in out_frames.items() if not (r := _resample(fr, _RESAMPLE[interval])).empty}

    for t, provider in served.items():
        _store.set(f"src:{t}:{today.isoformat()}", provider, ttl=_SRC_TTL)
    counts = {p: sum(1 for v in served.values() if v == p) for p in ("lse", "yahoo", "db")}
    logger.info("price_history: %d tickers period=%s start=%s lse=%d yahoo=%d db=%d stale=%d missing=%d",
                len(syms), period, start, counts["lse"], counts["yahoo"], counts["db"], len(dropped),
                len(syms) - len(served) - len(dropped))

    out = _assemble(out_frames, group_by)
    out.attrs["sources"] = {t: served[t] for t in out_frames}
    return out


def closes(tickers: str | Iterable[str], period: str = "1y", **kwargs: Any) -> pd.DataFrame:
    """Close prices as a (date x ticker) frame."""
    raw = download(tickers, period=period, **kwargs)
    return raw["Close"] if not raw.empty else pd.DataFrame()
