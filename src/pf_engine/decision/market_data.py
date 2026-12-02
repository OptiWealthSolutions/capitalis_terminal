"""
Market data snapshot for the decision engine.

Every price series is converted to the base currency BEFORE returns are computed:
a EUR investor holding a USD line bears the FX risk, so covariance must include it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from typing import Callable, Mapping

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

Downloader = Callable[..., pd.DataFrame]

MIN_OBSERVATIONS = 120  # ~6 months of sessions; below that covariance is noise
MAX_STALENESS_DAYS = 10  # older last print = provider fallback served a frozen series

_SUFFIX_CCY: dict[str, str] = {
    "PA": "EUR", "DE": "EUR", "F": "EUR", "AS": "EUR", "MI": "EUR", "MC": "EUR",
    "BR": "EUR", "LS": "EUR", "HE": "EUR", "VI": "EUR", "IR": "EUR", "LU": "EUR",
    "L": "GBp", "SW": "CHF", "TO": "CAD", "V": "CAD", "T": "JPY", "HK": "HKD",
    "ST": "SEK", "CO": "DKK", "OL": "NOK", "AX": "AUD", "SI": "SGD", "WA": "PLN",
    "KS": "KRW", "SA": "BRL", "MX": "MXN", "JO": "ZAc", "TA": "ILA",
}

# Quote units expressed in minor units -> (ISO major, multiplier to major)
_MINOR_UNITS: dict[str, tuple[str, float]] = {
    "GBp": ("GBP", 0.01), "GBX": ("GBP", 0.01), "ZAc": ("ZAR", 0.01), "ILA": ("ILS", 0.01),
}


def infer_currency(ticker: str) -> str:
    t = ticker.strip().upper()
    if t.endswith("-USD"):
        return "USD"
    if "." in t:
        return _SUFFIX_CCY.get(t.rsplit(".", 1)[1], "USD")
    return "USD"


def normalize_currency(ccy: str) -> tuple[str, float]:
    if ccy in _MINOR_UNITS:
        return _MINOR_UNITS[ccy]
    return ccy.upper(), 1.0


def _strip_tz(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    idx = pd.DatetimeIndex(pd.to_datetime(df.index))
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    out = df.copy()
    out.index = idx.normalize()
    return out[~out.index.duplicated(keep="last")].sort_index()


def _extract_field(raw: pd.DataFrame | None, field: str, symbols: list[str]) -> pd.DataFrame:
    """Normalizes yfinance / DB-fallback layouts to a (date x symbol) frame."""
    if raw is None or not isinstance(raw, pd.DataFrame) or raw.empty:
        return pd.DataFrame(columns=symbols, dtype=float)
    if isinstance(raw.columns, pd.MultiIndex):
        lvl0 = raw.columns.get_level_values(0)
        lvl1 = raw.columns.get_level_values(1)
        if field in set(lvl0):
            out = raw[field]
        elif field in set(lvl1):
            out = raw.xs(field, axis=1, level=1)
        else:
            return pd.DataFrame(columns=symbols, dtype=float)
    elif field in raw.columns:
        out = raw[[field]].rename(columns={field: symbols[0]})
    else:
        return pd.DataFrame(columns=symbols, dtype=float)
    out = out.copy()
    out.columns = [str(c).upper() for c in out.columns]
    return _strip_tz(out.reindex(columns=symbols).astype(float))


@dataclass(frozen=True)
class MarketSnapshot:
    base_currency: str
    prices: pd.DataFrame          # close, base currency
    high: pd.DataFrame            # local currency (ATR is scale-consistent with local limit prices)
    low: pd.DataFrame
    close_local: pd.DataFrame
    last_price_local: pd.Series   # every priced ticker, including short-history ones
    last_price_base: pd.Series
    fx_to_base: pd.Series         # base units per 1 local quote unit (minor units included)
    currency: pd.Series           # quote currency per ticker (raw, e.g. GBp)
    missing: dict[str, str]       # ticker -> reason

    @property
    def tickers(self) -> list[str]:
        return list(self.prices.columns)

    def log_returns(self) -> pd.DataFrame:
        rets = np.log(self.prices / self.prices.shift(1))
        return rets.replace([np.inf, -np.inf], np.nan).dropna(how="any")


def _fx_series(majors: set[str], base: str, downloader: Downloader, period: str) -> dict[str, pd.Series]:
    pairs = {c: f"{c}{base}=X" for c in majors if c != base}
    if not pairs:
        return {}
    symbols = list(pairs.values())
    close = _extract_field(downloader(symbols, period=period), "Close", symbols)
    out: dict[str, pd.Series] = {}
    for ccy, sym in pairs.items():
        s = close[sym].dropna() if sym in close.columns else pd.Series(dtype=float)
        s = s[s > 0]
        if s.empty:
            logger.warning("decision.market_data: FX series %s unavailable", sym)
            continue
        out[ccy] = s
    return out


def load_market_snapshot(
    tickers: list[str],
    downloader: Downloader,
    base_currency: str = "EUR",
    period: str = "2y",
    currency_of: Mapping[str, str] | None = None,
    as_of: date | None = None,
    max_staleness_days: int = MAX_STALENESS_DAYS,
) -> MarketSnapshot:
    symbols = list(dict.fromkeys(t.strip().upper() for t in tickers if t and t.strip()))
    if not symbols:
        raise ValueError("Empty ticker list.")

    raw = downloader(symbols, period=period)
    close = _extract_field(raw, "Close", symbols)
    high = _extract_field(raw, "High", symbols)
    low = _extract_field(raw, "Low", symbols)
    if high.dropna(how="all").empty:
        high = close
    if low.dropna(how="all").empty:
        low = close

    overrides = {k.upper(): v for k, v in (currency_of or {}).items() if v}
    quote = pd.Series({t: overrides.get(t) or infer_currency(t) for t in symbols})
    majors = {t: normalize_currency(c) for t, c in quote.items()}
    fx = _fx_series({m for m, _ in majors.values()}, base_currency.upper(), downloader, period)

    idx = close.index
    conv_cols: dict[str, np.ndarray] = {}
    missing: dict[str, str] = {}
    for t in symbols:
        major, mult = majors[t]
        if major == base_currency.upper():
            conv_cols[t] = np.full(len(idx), mult)
        elif major in fx:
            conv_cols[t] = fx[major].reindex(idx).ffill().bfill().to_numpy() * mult
        else:
            conv_cols[t] = np.full(len(idx), np.nan)
            missing[t] = f"fx_unavailable:{major}{base_currency.upper()}"
    conv = pd.DataFrame(conv_cols, index=idx)

    # Staleness: a series whose last print is old (e.g. a local DB fallback frozen months ago)
    # would price orders at obsolete levels. Flag it before anything else.
    ref_day = pd.Timestamp(as_of or date.today())
    last_seen = close.apply(lambda s: s.last_valid_index())
    for t in symbols:
        seen = last_seen.get(t)
        if t not in missing and seen is not None and pd.notna(seen) and (ref_day - seen).days > max_staleness_days:
            missing[t] = f"stale_data:{pd.Timestamp(seen).date().isoformat()}"

    close_local = close.ffill(limit=5)
    prices = (close_local * conv).where(lambda x: x > 0)
    counts = prices.count()
    for t in symbols:
        if t not in missing and counts.get(t, 0) < MIN_OBSERVATIONS:
            missing[t] = "insufficient_history" if counts.get(t, 0) > 0 else "no_data"
    valid = [t for t in symbols if t not in missing]
    # Short-history lines keep a last price (valuation) but stay out of the covariance sample.
    priced = [t for t in symbols if t in valid or missing.get(t) == "insufficient_history"]

    full = prices
    prices = prices[valid]
    # Common sample: start where every valid series exists, so covariance is estimated on aligned data.
    if valid:
        start = prices.apply(lambda s: s.first_valid_index()).max()
        prices = prices.loc[start:].ffill(limit=5).dropna(how="any")

    last_local = close_local[priced].ffill().iloc[-1] if priced else pd.Series(dtype=float)
    last_base = full[priced].ffill().iloc[-1] if priced else pd.Series(dtype=float)
    fx_last = conv[priced].ffill().iloc[-1] if priced else pd.Series(dtype=float)

    return MarketSnapshot(
        base_currency=base_currency.upper(),
        prices=prices,
        high=high[valid].ffill(limit=5),
        low=low[valid].ffill(limit=5),
        close_local=close_local[valid],
        last_price_local=last_local,
        last_price_base=last_base,
        fx_to_base=fx_last,
        currency=quote[priced] if priced else pd.Series(dtype=str),
        missing=missing,
    )


def average_true_range(snapshot: MarketSnapshot, period: int = 14) -> pd.Series:
    """Wilder ATR in LOCAL currency, last value per ticker (vectorized across tickers)."""
    c = snapshot.close_local
    prev = c.shift(1)
    tr = np.fmax.reduce([
        (snapshot.high - snapshot.low).to_numpy(),
        (snapshot.high - prev).abs().to_numpy(),
        (snapshot.low - prev).abs().to_numpy(),
    ])
    tr_df = pd.DataFrame(tr, index=c.index, columns=c.columns)
    atr = tr_df.ewm(alpha=1.0 / period, adjust=False).mean().iloc[-1]
    fallback = snapshot.last_price_local * 0.02
    return atr.where(atr > 0, fallback).fillna(fallback)
