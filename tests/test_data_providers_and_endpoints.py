"""
Unit tests for data provider fallbacks, ticker normalization, and equity/market endpoint fixes.
Offline / mocked where external network calls occur.
"""

import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("JWT_SECRET_KEY", "test")

from backend import price_history, yf_safe  # noqa: E402
from backend.cache.memory_cache import cache  # noqa: E402


def test_portfolio_optimizer_preserves_exchange_suffixes(monkeypatch):
    from src.pf_engine.portfolio_optimization import portfolio_optimizer

    seen: list[list[str]] = []
    days = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=260)

    def fake_returns(tickers, period="10y", interval="1d"):
        seen.append(list(tickers))
        rng = np.random.default_rng(42)
        return pd.DataFrame(
            rng.normal(0.0004, 0.01, size=(len(days), len(tickers))),
            index=days,
            columns=tickers,
        )

    monkeypatch.setattr(portfolio_optimizer, "get_historical_returns", fake_returns)
    pf = portfolio_optimizer.Portfolio(["AAPL", "MC.PA", "ASML.AS", "SGLD.L", "VUAA.DE", "BRK.B"])
    assert seen[0] == ["AAPL", "MC.PA", "ASML.AS", "SGLD.L", "VUAA.DE", "BRK-B"]
    w = pf.Optimize("HRP")
    assert set(w.index) == {"AAPL", "MC.PA", "ASML.AS", "SGLD.L", "VUAA.DE", "BRK-B"}


def test_price_history_3y_period_offset():
    today = pd.Timestamp("2026-12-02").date()
    win = price_history._window("3y", None, None, today)
    assert win.fetch_start == pd.Timestamp("2023-12-02").date()


def test_yf_safe_v8_chart_fallback(monkeypatch):
    monkeypatch.setattr(yf_safe, "_yf_dl_cooldown_until", 0.0)
    monkeypatch.setattr(yf_safe, "_run_with_timeout", lambda *a, **kw: pd.DataFrame())

    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "chart": {
                    "result": [{
                        "timestamp": [1700000000, 1700086400, 1700172800],
                        "indicators": {
                            "quote": [{
                                "open": [100.0, 102.0, 104.0],
                                "high": [103.0, 105.0, 106.0],
                                "low": [99.0, 101.0, 103.0],
                                "close": [102.0, 104.0, 105.0],
                                "volume": [1000, 1200, 1100],
                            }],
                            "adjclose": [{"adjclose": [100.0, 102.0, 105.0]}],
                        },
                    }]
                }
            }

    monkeypatch.setattr(yf_safe._SESSION, "get", lambda *a, **kw: _FakeResp())
    df = yf_safe.safe_download("MC.PA", period="1mo", retries=0, db_fallback=False)
    assert not df.empty
    assert list(df.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert df["Close"].iloc[-1] == pytest.approx(105.0)
    assert df["Close"].iloc[0] == pytest.approx(100.0)


def test_yf_safe_info_rate_limit_circuit_breaker(monkeypatch):
    from backend import equity_cache

    monkeypatch.setattr(yf_safe, "_yf_info_cooldown_until", 0.0)
    calls = {"n": 0}

    def boom(*a, **kw):
        calls["n"] += 1
        raise RuntimeError("Too Many Requests. Rate limited.")

    monkeypatch.setattr(yf_safe, "_run_with_timeout", boom)
    monkeypatch.setattr(equity_cache, "read", lambda *a, **kw: None)
    monkeypatch.setattr(equity_cache, "read_stale", lambda t, k: {"symbol": t, "sector": "Technology"})

    res1 = yf_safe.safe_ticker_info("AAPL", retries=2, cache_fallback=True)
    assert res1["sector"] == "Technology"
    assert calls["n"] == 1  # aborted retries immediately on rate limit

    res2 = yf_safe.safe_ticker_info("MSFT", retries=2, cache_fallback=True)
    assert res2["symbol"] == "MSFT"
    assert calls["n"] == 1  # cooldown prevented second Yahoo call


def test_equity_financials_dataframe_bug_fixed_and_lse_fallback(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.main import app
    from backend.routers import equity as eq_router
    from backend import equity_cache, lse_fundamentals

    cache.clear()
    monkeypatch.setattr(eq_router, "eq_cache_read", lambda *a, **kw: None)
    monkeypatch.setattr(eq_router, "eq_cache_stale", lambda *a, **kw: None)
    monkeypatch.setattr(eq_router, "eq_cache_write", lambda *a, **kw: None)

    # 1. Verify yfinance DataFrame path does NOT raise "truth value of a DataFrame is ambiguous"
    idx = pd.to_datetime(["2025-12-31", "2024-12-31"])
    inc = pd.DataFrame(
        {"Total Revenue": [200.0, 180.0], "Net Income": [40.0, 35.0]},
        index=idx,
    ).T
    cf = pd.DataFrame({"Free Cash Flow": [30.0, 25.0]}, index=idx).T

    class _FakeTkr:
        income_stmt = inc
        quarterly_income_stmt = pd.DataFrame()
        cashflow = cf
        quarterly_cashflow = pd.DataFrame()

    monkeypatch.setattr(eq_router.yf, "Ticker", lambda t: _FakeTkr())
    monkeypatch.setattr(yf_safe, "_yf_info_cooldown_until", 0.0)

    client = TestClient(app)
    r = client.get("/api/equity/MC.PA/financials")
    assert r.status_code == 200
    body = r.json()
    assert body["annual"]["revenue"] == [180.0, 200.0]
    assert body["annual"]["free_cash_flow"] == [25.0, 30.0]

    # 2. Verify LSE fallback when yfinance fails
    cache.clear()

    def _boom(*a, **kw):
        raise RuntimeError("Rate limited")

    monkeypatch.setattr(yf_safe, "_run_with_timeout", _boom)

    def _fake_rows(coll, sym):
        if coll == "financial_reports_fy" and sym == "MC.PA":
            return [
                {"period": "FY", "report_type": "income", "date": "2025-12-31",
                 "data": json.dumps({"revenue": 85000.0, "netIncome": 15000.0, "grossProfit": 58000.0, "operatingIncome": 20000.0, "ebitda": 25000.0, "epsDiluted": 30.0})},
                {"period": "FY", "report_type": "cashflow", "date": "2025-12-31",
                 "data": json.dumps({"freeCashFlow": 14000.0})},
            ]
        return []

    monkeypatch.setattr(lse_fundamentals, "rows_for", _fake_rows)
    r2 = client.get("/api/equity/MC.PA/financials")
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["annual"]["revenue"] == [85000.0]
    assert b2["annual"]["free_cash_flow"] == [14000.0]


def test_equity_fundamentals_lse_fallback(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.main import app
    from backend.routers import equity as eq_router
    from backend import lse_fundamentals

    cache.clear()
    monkeypatch.setattr(eq_router, "eq_cache_read", lambda *a, **kw: None)
    monkeypatch.setattr(eq_router, "eq_cache_stale", lambda *a, **kw: None)
    monkeypatch.setattr(eq_router, "eq_cache_write", lambda *a, **kw: None)
    monkeypatch.setattr(eq_router, "safe_ticker_info", lambda *a, **kw: {})
    monkeypatch.setattr(lse_fundamentals, "UNIVERSE_PATH", ROOT / "nonexistent_universe.parquet")

    def _fake_rows(coll, sym):
        if coll == "stock_fundamentals" and sym == "TESTX":
            return [{"name": "Test Corp", "sector": "Technology", "industry": "Software", "country": "US",
                     "currency": "USD", "current_price": 120.0, "market_cap": 5_000_000_000.0, "pe_ratio": 22.5}]
        return []

    monkeypatch.setattr(lse_fundamentals, "rows_for", _fake_rows)
    days = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=60)
    px = pd.DataFrame({"Open": 119.0, "High": 121.0, "Low": 118.0, "Close": 120.5, "Volume": 500000.0}, index=days)
    monkeypatch.setattr(eq_router, "download_history", lambda *a, **kw: px)

    client = TestClient(app)
    r = client.get("/api/equity/TESTX/fundamentals")
    assert r.status_code == 200
    data = r.json()
    assert data["longName"] == "Test Corp"
    assert data["country"] == "United States"
    assert data["currentPrice"] == pytest.approx(120.5)
    assert data["fiftyDayAverage"] == pytest.approx(120.5)


def test_market_news_search_fallback(monkeypatch):
    import requests
    from fastapi.testclient import TestClient
    from backend.main import app
    from backend.routers import market as market_router

    cache.clear()

    class _DownTicker:
        @property
        def news(self):
            raise RuntimeError("*** YAHOO! FINANCE IS CURRENTLY DOWN! ***")

    monkeypatch.setattr(market_router.yf, "Ticker", lambda sym: _DownTicker())

    class _FakeNewsResp:
        status_code = 200

        def json(self):
            return {
                "news": [{
                    "title": "Markets rally on cooling inflation",
                    "publisher": "Reuters",
                    "link": "https://finance.yahoo.com/news/markets-rally-123.html",
                    "providerPublishTime": 1796140000,
                    "relatedTickers": ["SPY"],
                }]
            }

    monkeypatch.setattr(requests, "get", lambda *a, **kw: _FakeNewsResp())
    client = TestClient(app)
    r = client.get("/api/market/news")
    assert r.status_code == 200
    news = r.json()["news"]
    assert len(news) == 1
    assert news[0]["title"] == "Markets rally on cooling inflation"


def test_volatility_engine_empty_data_raises_clean_value_error(monkeypatch):
    from src.pf_engine.risk_management import volatility_engine

    monkeypatch.setattr(volatility_engine, "download_history", lambda *a, **kw: pd.DataFrame())
    with pytest.raises(ValueError, match="Aucune donnée de prix"):
        volatility_engine.GARCHModeler().fetch_and_prepare_data("INVALID")
