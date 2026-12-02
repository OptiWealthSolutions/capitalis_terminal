"""
Market data source for the decision engine. Provider chain, first hit wins per ticker:

- Securities: backend.price_history (app-wide chain: London Strategic Edge -> yfinance in chunks
  -> local SQLite market DB), with its staleness guard off: load_market_snapshot flags stale
  series itself, with the last print date.
- FX: London Strategic Edge -> ECB euro reference rates (official, no key) -> yfinance.
Series are cached per ticker and day so overlapping universes across portfolios reuse downloads;
the serving provider is recorded per ticker (see sources()).
"""

from __future__ import annotations

import io
import logging
from datetime import date, timedelta

import httpx
import pandas as pd

from . import lse_client, price_history
from .cache.memory_cache import cache
from .price_history import split_by_ticker
from .yf_safe import safe_download

logger = logging.getLogger(__name__)

_ECB_URL = "https://data-api.ecb.europa.eu/service/data/EXR/D.{ccys}.EUR.SP00.A"
_PERIOD_DAYS = {"6mo": 200, "1y": 400, "2y": 760, "5y": 1850, "10y": 3700}
_FX_TTL = 6 * 3600
_PX_TTL = 6 * 3600


def _ecb_eur_quotes(currencies: list[str], start: date) -> pd.DataFrame:
    """Units of each currency per 1 EUR (ECB convention), business-day index."""
    key = f"fx:ecb:{','.join(sorted(currencies))}:{start.isoformat()}"
    hit = cache.get(key)
    if hit is not None:
        return hit
    url = _ECB_URL.format(ccys="+".join(sorted(currencies)))
    with httpx.Client(timeout=20.0) as client:
        resp = client.get(url, params={"format": "csvdata", "startPeriod": start.isoformat()})
    resp.raise_for_status()
    raw = pd.read_csv(io.StringIO(resp.text), usecols=["CURRENCY", "TIME_PERIOD", "OBS_VALUE"])
    frame = raw.pivot(index="TIME_PERIOD", columns="CURRENCY", values="OBS_VALUE")
    frame.index = pd.to_datetime(frame.index)
    frame = frame.sort_index().astype(float)
    cache.set(key, frame, ttl=_FX_TTL)
    return frame


def ecb_pairs(symbols: list[str], period: str = "2y") -> pd.DataFrame:
    """
    Builds 'CCYBASE=X' close series (base units per 1 CCY) from ECB cross rates:
    rate(C->B) = q_B / q_C with q = units per EUR and q_EUR = 1.
    """
    pairs = {s: (s[:3].upper(), s[3:6].upper()) for s in symbols}
    needed = sorted({c for pair in pairs.values() for c in pair if c != "EUR"})
    start = date.today() - timedelta(days=_PERIOD_DAYS.get(period, 760))
    quotes = _ecb_eur_quotes(needed, start) if needed else pd.DataFrame()
    out = {}
    for sym, (ccy, base) in pairs.items():
        q_c = quotes[ccy] if ccy != "EUR" else 1.0
        q_b = quotes[base] if base != "EUR" else 1.0
        series = q_b / q_c
        if isinstance(series, pd.Series) and series.dropna().size:
            out[sym] = series
    return pd.DataFrame(out)


def _remember(t: str, provider: str) -> None:
    cache.set(f"pxsrc:{t}:{date.today().isoformat()}", provider, ttl=_PX_TTL)


def sources(tickers: list[str]) -> dict[str, str]:
    """Provider that served each ticker today (lse | yahoo | ecb | db), when known."""
    today = date.today().isoformat()
    out = price_history.sources(tickers)
    out.update({t: src for t in tickers if (src := cache.get(f"pxsrc:{t}:{today}"))})
    return out


def _securities(syms: list[str], period: str, **kwargs) -> pd.DataFrame:
    return price_history.download(syms, period=period, max_staleness_days=0, **kwargs)


def _fx(syms: list[str], period: str, **kwargs) -> pd.DataFrame:
    out: dict[str, pd.Series] = {}
    if lse_client.enabled():
        for t, frame in lse_client.fetch_many(syms, period).items():
            out[t] = frame["Close"]
            _remember(t, "lse")
    missing = [s for s in syms if s not in out]
    if missing:
        try:
            ecb = ecb_pairs(missing, period)
            for s in ecb.columns:
                out[s] = ecb[s]
                _remember(s, "ecb")
        except Exception as exc:
            logger.warning("ECB FX unavailable (%s), falling back to yfinance", exc.__class__.__name__)
    missing = [s for s in syms if s not in out]
    if missing:
        raw = safe_download(missing, period=period, **kwargs)
        for t, frame in split_by_ticker(raw, missing).items():
            out[t] = frame["Close"]
            _remember(t, "yahoo")
    if not out:
        return pd.DataFrame()
    return pd.concat({"Close": pd.DataFrame(out)}, axis=1)


def decision_downloader(symbols, period: str = "2y", **kwargs) -> pd.DataFrame:
    """Downloader injected into the decision engine (provider chain in the module docstring)."""
    syms = [symbols] if isinstance(symbols, str) else list(symbols)
    if syms and all(s.upper().endswith("=X") and len(s) == 8 for s in syms):
        return _fx(syms, period, **kwargs)
    return _securities(syms, period, **kwargs)
