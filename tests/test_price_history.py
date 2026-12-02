"""
App-wide price history chain (backend.price_history) and LSE reference helpers: offline, mocked vault.
"""

import os
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("JWT_SECRET_KEY", "test")

from backend import lse_client, price_history  # noqa: E402
from backend.cache.memory_cache import cache  # noqa: E402

TODAY = pd.Timestamp.today().normalize()
FRESH = pd.bdate_range(end=TODAY, periods=800)
STALE = pd.bdate_range(end=TODAY - pd.Timedelta(days=60), periods=800)

CATALOG = [
    {"dataset": "stocks", "symbol": "AAPL", "country_name": "United States"},
    {"dataset": "stocks", "symbol": "MSFT", "country_name": "United States"},
    {"dataset": "stocks", "symbol": "OLD", "country_name": "United States"},
    {"dataset": "stocks", "symbol": "KO", "country_name": "United States"},
    {"dataset": "stocks", "symbol": "PEP", "country_name": "United States"},
    {"dataset": "etf", "symbol": "SPY", "country_name": "United States"},
    {"dataset": "fx", "symbol": "EUR/USD", "country_name": None},
]


def _ohlcv(days, px):
    return pd.DataFrame({"Open": px, "High": px * 1.01, "Low": px * 0.99, "Close": px, "Volume": 1000.0}, index=days)


def _yf_frame(series: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """yfinance >= 0.2.48 layout: (Price, Ticker)."""
    return pd.concat({f: pd.DataFrame({t: fr[f] for t, fr in series.items()}) for f in ("Open", "High", "Low", "Close", "Volume")}, axis=1)


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(cache, "_store", {})
    monkeypatch.setattr(price_history._store, "_store", {})
    monkeypatch.setattr(lse_client._ref_cache, "_store", {})
    monkeypatch.setitem(lse_client._ref_state, "retired", False)
    monkeypatch.setenv("LSE_API_KEY", "lse_test_key")
    state = {"lse": [], "yahoo": [], "db": [], "yahoo_kwargs": [], "ref": {}, "lse_px": {}, "fail": set()}
    state["lse_px"] = {"AAPL": (FRESH, 100.0), "MSFT": (FRESH, 200.0), "OLD": (STALE, 10.0),
                       "SPY": (FRESH, 500.0), "EUR/USD": (FRESH, 1.25), "KO": (FRESH, 100.0), "PEP": (FRESH, 150.0)}

    def fake_get(path, params=None, timeout=30.0):
        params = params or {}
        if path == "/catalog":
            return CATALOG
        state["lse"].append((path, params.get("symbol"), params.get("start")))
        if params.get("symbol") in state["fail"]:
            raise lse_client.LSEError(429, "rate limited")
        if (path, params.get("symbol")) in state["fail"]:
            raise lse_client.LSEError(500, "boom")
        if path.startswith("/ref/"):
            rows = state["ref"].get((path[5:], params["symbol"]))
            if rows is None:
                raise lse_client.LSEError(404, "no data")
            return rows
        days, px = state["lse_px"][params["symbol"]]
        days = days[days >= pd.Timestamp(params["start"])]
        return [{"ts": f"{d.date()} 00:00:00.000000", "open": px, "high": px * 1.01, "low": px * 0.99,
                 "close": px, "volume": 5} for d in days]

    yahoo_px = {"MC.PA": _ohlcv(FRESH, 700.0), "OLD": _ohlcv(STALE, 11.0), "^VIX": _ohlcv(FRESH, 15.0),
                "PEP": _ohlcv(FRESH, 149.0)}

    def fake_yahoo(tickers, period="1y", interval="1d", start=None, end=None, db_fallback=True, **kw):
        state["yahoo"].append(list(tickers))
        state["yahoo_kwargs"].append(kw)
        assert db_fallback is False
        got = {t: yahoo_px[t] for t in tickers if t in yahoo_px}
        return _yf_frame(got) if got else pd.DataFrame()

    def fake_db(tickers, period="1y", interval="1d", start=None, end=None):
        state["db"].append(list(tickers))
        frozen = pd.bdate_range(end=pd.Timestamp("2026-04-08"), periods=800)
        return _yf_frame({t: _ohlcv(frozen, 1.0) for t in tickers})

    monkeypatch.setattr(lse_client, "_get", fake_get)
    monkeypatch.setattr(price_history, "DISK_DIR", tmp_path / "prices")   # never read the real disk cache
    monkeypatch.setattr(price_history, "safe_download", fake_yahoo)
    monkeypatch.setattr(price_history, "_fallback_market_data_db", fake_db)
    return state


# --- provider chain ------------------------------------------------------------------------------

def test_lse_first_yahoo_fills_gaps_and_layout_is_yfinance(env):
    raw = price_history.download(["AAPL", "MC.PA", "^VIX"], period="1y")
    assert isinstance(raw.columns, pd.MultiIndex) and raw.columns.names == ["Price", "Ticker"]
    assert set(raw.columns.get_level_values(0)) == {"Open", "High", "Low", "Close", "Volume"}
    assert raw.index.name == "Date"
    assert raw["Close"]["AAPL"].dropna().iloc[-1] == pytest.approx(100.0)
    assert raw["Close"]["MC.PA"].dropna().iloc[-1] == pytest.approx(700.0)
    assert raw.attrs["sources"] == {"AAPL": "lse", "MC.PA": "yahoo", "^VIX": "yahoo"}
    assert env["yahoo"] == [["MC.PA", "^VIX"]]       # only what LSE cannot serve
    assert env["db"] == []
    assert price_history.sources(["AAPL", "MC.PA"]) == {"AAPL": "lse", "MC.PA": "yahoo"}


def test_window_matches_yfinance_period(env):
    raw = price_history.download("AAPL", period="1y")
    first = raw.index[0]
    assert first >= TODAY - pd.DateOffset(years=1)
    assert (first - (TODAY - pd.DateOffset(years=1))).days <= 4
    tail = price_history.download(["AAPL", "MSFT"], period="5d")
    assert len(tail) == 5


def test_start_and_group_by_ticker(env):
    start = (TODAY - pd.Timedelta(days=40)).date().isoformat()
    raw = price_history.download(["AAPL", "MSFT"], start=start, group_by="ticker")
    assert raw.columns.names == ["Ticker", "Price"]
    assert raw["MSFT"]["Close"].iloc[-1] == pytest.approx(200.0)
    assert raw.index[0] >= pd.Timestamp(start)


def test_weekly_interval_is_resampled_on_monday_labels(env):
    raw = price_history.download("AAPL", period="3mo", interval="1wk")
    assert all(d.weekday() == 0 for d in raw.index)
    assert raw["Volume"]["AAPL"].iloc[-2] == pytest.approx(25.0)   # 5 sessions x 5


def test_per_ticker_cache_reuses_longer_window(env):
    price_history.download(["AAPL"], period="2y")
    n = len(env["lse"])
    price_history.download(["AAPL"], period="6mo")
    assert len(env["lse"]) == n                       # served from cache
    price_history.download(["AAPL"], period="5y")
    assert len(env["lse"]) == n + 1                   # wider window: refetch


# --- staleness guard -----------------------------------------------------------------------------

def test_stale_series_falls_through_then_is_dropped(env):
    raw = price_history.download(["OLD", "AAPL"], period="1y")
    assert "OLD" not in raw["Close"].columns          # LSE stale, Yahoo stale, DB frozen: rejected
    assert env["yahoo"] == [["OLD"]] and env["db"] == [["OLD"]]
    assert raw.attrs["sources"] == {"AAPL": "lse"}


def test_frozen_db_is_never_served_silently(env, monkeypatch):
    monkeypatch.delenv("LSE_API_KEY")
    raw = price_history.download(["ZZZ"], period="1y")
    assert raw.empty and env["db"] == [["ZZZ"]]


def test_guard_disabled_serves_freshest_stale(env):
    raw = price_history.download(["OLD"], period="1y", max_staleness_days=0)
    assert raw.attrs["sources"] == {"OLD": "lse"}


def test_past_end_is_not_judged_against_today(env, monkeypatch):
    monkeypatch.delenv("LSE_API_KEY")
    raw = price_history.download(["OLD"], start="2025-01-01", end=(TODAY - pd.Timedelta(days=58)).date().isoformat())
    assert raw.attrs["sources"] == {"OLD": "yahoo"}


# --- LSE disabled / degraded ---------------------------------------------------------------------

def test_without_key_chain_is_yahoo_then_db(env, monkeypatch):
    monkeypatch.delenv("LSE_API_KEY")
    raw = price_history.download(["AAPL", "MC.PA"], period="1y", progress=False, auto_adjust=True, threads=True)
    assert env["lse"] == []
    assert env["yahoo"] == [["AAPL", "MC.PA"]]
    assert env["yahoo_kwargs"] == [{}]               # yf options never forwarded twice
    assert list(raw["Close"].columns) == ["MC.PA"]
    assert env["db"] == [["AAPL"]]                   # frozen DB tried, rejected as stale


def test_rate_limit_pauses_lse_and_falls_back(env):
    env["fail"].add("AAPL")
    price_history.download(["AAPL"], period="1y")
    assert lse_client.cooling_down()
    n = len(env["lse"])
    raw = price_history.download(["MSFT"], period="1y")
    assert len(env["lse"]) == n                       # no LSE call during cooldown
    assert env["yahoo"][-1] == ["MSFT"]
    assert raw.empty                                  # fake Yahoo has no MSFT; DB frozen


def test_fx_reverse_pair_inverts_full_ohlc(env):
    raw = price_history.download(["USDEUR=X"], period="6mo")
    assert raw["Close"]["USDEUR=X"].iloc[-1] == pytest.approx(0.8)
    assert raw["High"]["USDEUR=X"].iloc[-1] == pytest.approx(1 / (1.25 * 0.99))


def test_historical_returns_use_shared_chain(env, monkeypatch, tmp_path):
    from src.data_managers import data_provider
    monkeypatch.setattr(data_provider, "CACHE_DIR", tmp_path)
    rets = data_provider.get_historical_returns(["AAPL", "MSFT"], period="1y")
    assert list(rets.columns) == ["AAPL", "MSFT"] and len(rets) > 200
    assert env["yahoo"] == []


# --- reference datasets --------------------------------------------------------------------------

def test_dividends_and_splits_parse(env):
    env["ref"][("dividends", "AAPL")] = [
        {"id": "1", "symbol": "AAPL", "effective_date": "2026-05-11", "dividend_amount": "0.26", "currency": "USD",
         "dividend_type": "CD", "frequency": "Quarterly"},
        {"id": "2", "symbol": "AAPL", "effective_date": "2026-08-10", "dividend_amount": "0.27", "currency": "USD",
         "dividend_type": "CD", "frequency": "Quarterly"},
    ]
    env["ref"][("stock_splits", "AAPL")] = [
        {"symbol": "AAPL", "effective_date": "2020-08-31", "split_from": "1", "split_to": "4"},
        {"symbol": "AAPL", "effective_date": "2014-06-09", "ratio": "7:1"},
    ]
    divs = lse_client.dividends("AAPL")
    assert divs.index[-1] == pd.Timestamp("2026-08-10") and divs.iloc[-1] == pytest.approx(0.27)
    spl = lse_client.splits("AAPL")
    assert spl.loc[pd.Timestamp("2020-08-31")] == pytest.approx(4.0)
    assert spl.loc[pd.Timestamp("2014-06-09")] == pytest.approx(7.0)


def test_ref_unknown_or_unparseable_falls_back(env, monkeypatch):
    env["ref"][("dividends", "MSFT")] = [{"symbol": "MSFT", "effective_date": "2026-05-11", "mystery": 1}]
    assert lse_client.dividends("MSFT") is None        # no amount field: caller uses yfinance
    assert lse_client.dividends("SPY").empty           # 404 on an LSE symbol: none on file (AMZN-like)
    assert lse_client.dividends("MC.PA") is None       # not mapped to LSE
    env["fail"].add(("/ref/dividends", "AAPL"))
    assert lse_client.dividends("AAPL") is None        # vault error: unknown, not "no dividends"
    monkeypatch.delenv("LSE_API_KEY")
    assert lse_client.company_profile("AAPL") == {}


def test_company_profile_normalised_to_app_taxonomy(env):
    env["ref"][("company_profiles", "AAPL")] = [
        {"id": "9", "symbol": "AAPL", "company_name": "Apple Inc.", "sector": "Information Technology",
         "industry": "Consumer Electronics", "country": "US", "exchange": "NASDAQ", "is_adr": "false", "ceo": "x"},
    ]
    prof = lse_client.company_profile("AAPL")
    assert prof == {"name": "Apple Inc.", "sector": "Technology", "industry": "Consumer Electronics",
                    "country": "United States", "exchange": "NASDAQ", "is_adr": "false"}
    lse_client.company_profile("AAPL")
    assert sum(1 for c in env["lse"] if c[0] == "/ref/company_profiles") == 1   # cached


# --- total return --------------------------------------------------------------------------------

def test_total_return_back_adjusts_with_split_adjusted_dividend(env):
    ex = FRESH[-100]
    env["ref"][("dividends", "KO")] = [{"effective_date": str(ex.date()), "dividend_amount": "2.0"},
                                       {"effective_date": str((TODAY + pd.Timedelta(days=30)).date()),
                                        "dividend_amount": "2.0"}]          # announced, not yet ex
    env["ref"][("stock_splits", "KO")] = [{"effective_date": str(FRESH[-50].date()), "split_from": "1", "split_to": "2"}]
    price = price_history.download(["KO"], period="2y")["Close"]["KO"]
    tr = price_history.download(["KO"], period="2y", total_return=True)["Close"]["KO"]
    assert price.iloc[0] == pytest.approx(100.0)                        # price-only by default
    assert tr[tr.index < ex].iloc[-1] == pytest.approx(99.0)            # 1 - (2.0 / 2) / 100
    assert tr[tr.index >= ex].eq(100.0).all()
    assert tr.iloc[0] == pytest.approx(99.0)


def test_total_return_without_dividend_history_falls_back_to_yahoo(env):
    env["fail"].add(("/ref/dividends", "PEP"))
    raw = price_history.download(["PEP"], period="1y", total_return=True)
    assert raw.attrs["sources"] == {"PEP": "yahoo"}
    assert raw["Close"]["PEP"].iloc[-1] == pytest.approx(149.0)
    n = len([c for c in env["lse"] if c[0] == "/candles"])
    price_history.download(["PEP"], period="1y")                      # price-only reuses the cached LSE series
    assert len([c for c in env["lse"] if c[0] == "/candles"]) == n


def test_total_return_skips_fx_and_non_payers(env):
    raw = price_history.download(["EURUSD=X", "SPY"], period="6mo", total_return=True)
    assert raw.attrs["sources"] == {"EURUSD=X": "lse", "SPY": "lse"}    # SPY: 404 -> none on file
    assert not any(c[0] == "/ref/dividends" and c[1] == "EUR/USD" for c in env["lse"])
