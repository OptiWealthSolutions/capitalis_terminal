"""
Decision engine unit tests: synthetic, deterministic, no network.
"""

import math
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.pf_engine.decision.action_plan import ActionPlanInput, MandateParams, QualSignal, build_action_plan
from src.pf_engine.decision.discrete import LineSpec, allocate_shares
from src.pf_engine.decision.diversification import statman_analysis
from src.pf_engine.decision.market_data import infer_currency, load_market_snapshot, normalize_currency
from src.pf_engine.decision.risk import effective_number_of_bets, ewma_cov
from src.pf_engine.decision.tranches import plan_buy_tranches
from src.pf_engine.decision.vol_target import vol_target_split
from src.pf_engine.decision.weights import cap_weights, conviction_tilt
from src.pf_engine.qualitative.schema import QualReport
from src.pf_engine.qualitative.scoring import assess_report, sanitize_report

TODAY = date(2026, 10, 13)
IDX = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=520)


def _one_factor_returns(n: int, sigma: float, rho: float, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    d = sigma / math.sqrt(252)
    common = rng.normal(0, d * math.sqrt(rho), len(IDX))
    idio = rng.normal(0, d * math.sqrt(1 - rho), (len(IDX), n))
    return pd.DataFrame(common[:, None] + idio, index=IDX, columns=[f"A{i}" for i in range(n)])


def _fake_downloader(series: dict[str, np.ndarray]):
    def download(tickers, period="2y", **_):
        tickers = [tickers] if isinstance(tickers, str) else tickers
        frames = {}
        for field, mult in (("Open", 1.0), ("High", 1.01), ("Low", 0.99), ("Close", 1.0)):
            frames[field] = pd.DataFrame({t: series[t] * mult for t in tickers if t in series}, index=IDX)
        return pd.concat(frames, axis=1)
    return download


# --- market data ---------------------------------------------------------------

def test_currency_inference_and_minor_units():
    assert infer_currency("MC.PA") == "EUR"
    assert infer_currency("AAPL") == "USD"
    assert infer_currency("BRK-B") == "USD"
    assert infer_currency("VOD.L") == "GBp"
    assert normalize_currency("GBp") == ("GBP", 0.01)


def test_snapshot_converts_to_base_currency_including_pence():
    series = {
        "AAA": np.full(len(IDX), 100.0) * np.exp(np.linspace(0, 0.1, len(IDX))),
        "BBB.L": np.full(len(IDX), 2000.0),
        "USDEUR=X": np.full(len(IDX), 0.9),
        "GBPEUR=X": np.full(len(IDX), 1.2),
    }
    snap = load_market_snapshot(["AAA", "BBB.L"], _fake_downloader(series))
    assert snap.last_price_base["BBB.L"] == pytest.approx(2000 * 0.01 * 1.2)
    assert snap.last_price_base["AAA"] == pytest.approx(series["AAA"][-1] * 0.9)
    assert not snap.missing


def test_snapshot_flags_missing_fx_instead_of_mispricing():
    series = {"AAA": np.full(len(IDX), 100.0)}
    snap = load_market_snapshot(["AAA"], _fake_downloader(series))
    assert snap.missing["AAA"].startswith("fx_unavailable")
    assert "AAA" not in snap.last_price_base.index


# --- Statman ----------------------------------------------------------------------

def test_statman_closed_form_matches_theory():
    rets = _one_factor_returns(40, sigma=0.30, rho=0.30)
    res = statman_analysis(rets, eps=0.10, investable_capital=1e9, fee_per_order=0.0)
    # sigma_inf = sigma * sqrt(rho) ~ 16.4%; N*(eps=10%) ~ 12 for sigma=30%, rho=0.3
    assert res.sigma_inf == pytest.approx(0.30 * math.sqrt(0.30), rel=0.12)
    assert 8 <= res.n_star_risk <= 16
    assert res.binding == "risk"


def test_statman_fee_cap_binds_on_small_capital():
    rets = _one_factor_returns(40, sigma=0.30, rho=0.20)
    res = statman_analysis(rets, eps=0.05, investable_capital=10_000, fee_per_order=2.0, n_tranches=3, max_fee_drag=0.005)
    assert res.min_ticket == pytest.approx(1200.0)
    assert res.n_max_cost == 8
    assert res.n_star == 8 and res.binding == "cost"


# --- weights / risk -------------------------------------------------------------------

def test_cap_weights_respects_caps_and_relaxes_when_infeasible():
    w = pd.Series([0.6, 0.2, 0.1, 0.1], index=list("ABCD"))
    capped, notes = cap_weights(w, 0.10)
    assert capped.sum() == pytest.approx(1.0)
    assert capped.max() == pytest.approx(0.25)  # 1/N floor on the cap
    assert notes and notes[0].startswith("asset_cap_relaxed")


def test_conviction_tilt_is_bounded():
    w = pd.Series(0.25, index=list("ABCD"))
    q = pd.Series({"A": 5.0, "B": 1.0})
    tilted = conviction_tilt(w, q, kappa=0.25)
    assert tilted.sum() == pytest.approx(1.0)
    ratio = tilted["A"] / tilted["B"]
    assert ratio == pytest.approx(1.25 / 0.75)


def test_enb_single_factor_is_close_to_one():
    rets = _one_factor_returns(20, sigma=0.25, rho=0.9)
    cov = ewma_cov(rets).to_numpy()
    assert effective_number_of_bets(np.full(20, 1 / 20), cov) < 1.5


# --- vol targeting ---------------------------------------------------------------------

def test_vol_target_scales_and_holds_with_hysteresis():
    rets = _one_factor_returns(10, sigma=0.30, rho=0.5)
    w = pd.Series(0.1, index=rets.columns)
    cov = ewma_cov(rets)
    res = vol_target_split(w, cov, cov, target_vol=0.10)
    assert res.risky_target == pytest.approx(0.10 / res.sigma_forecast)
    held = vol_target_split(w, cov, cov, target_vol=0.10, risky_reference=res.risky_target + 0.02, band=0.05)
    assert held.hysteresis_hold and held.risky_target == pytest.approx(res.risky_target + 0.02)


# --- integer allocation ------------------------------------------------------------------

def test_milp_never_forces_a_share_above_target():
    lines = [
        LineSpec("EXP", price=900.0, held=0, target_value=400.0, can_buy=True, can_sell=False),
        LineSpec("CHP", price=50.0, held=0, target_value=400.0, can_buy=True, can_sell=False),
    ]
    res = allocate_shares(lines, cash=800.0, fee_fixed=0.0)
    by = {l.ticker: l for l in res.lines}
    assert by["EXP"].buy == 0          # legacy max(1, round(...)) bought 1 -> 2.25x overweight
    assert by["CHP"].buy == 8


def test_milp_respects_cash_sleeve_and_min_ticket():
    lines = [LineSpec(t, price=10.0, held=0, target_value=500.0, can_buy=True, can_sell=False) for t in "ABC"]
    res = allocate_shares(lines, cash=2000.0, fee_fixed=1.0, min_order=200.0, cash_target=500.0)
    assert res.cash_after == pytest.approx(500.0, abs=15.0)
    assert all(l.buy == 0 or l.buy * l.price >= 200.0 for l in res.lines)


def test_forced_exit_sells_whole_line():
    lines = [LineSpec("BAD", price=20.0, held=7.5, target_value=0.0, can_buy=False, can_sell=False, force_exit=True)]
    res = allocate_shares(lines, cash=0.0, fee_fixed=1.0, min_order=400.0)
    assert res.lines[0].sell == pytest.approx(7.5)


# --- tranches -------------------------------------------------------------------------------

def test_tranches_new_plan_and_time_stop():
    plan = plan_buy_tranches("X", shares=9, price_local=100, fx_to_base=1.0, atr_local=2.0, asset_vol=0.45,
                             today=TODAY, max_tranches=3, min_order_base=100.0)
    assert [o.order_type for o in plan.tranches] == ["MARKET", "LIMIT", "LIMIT"]
    assert [o.limit_price_local for o in plan.tranches[1:]] == [98.0, 96.0]
    stopped = plan_buy_tranches("X", shares=6, price_local=100, fx_to_base=1.0, atr_local=2.0, asset_vol=0.45,
                                today=TODAY, started_at=TODAY - timedelta(days=40), anchor_price_local=95.0)
    assert stopped.time_stop_reached and [o.order_type for o in stopped.tranches] == ["MARKET"]


def test_low_vol_line_is_single_order():
    plan = plan_buy_tranches("X", shares=10, price_local=50, fx_to_base=1.0, atr_local=1.0, asset_vol=0.12, today=TODAY)
    assert plan.n_tranches == 1


# --- qualitative ------------------------------------------------------------------------------

def _report(**over) -> QualReport:
    ev = lambda i, d="2026-05-01": {"claim": f"Documented claim number {i}", "source_url": f"https://src{i}.example.com/a", "published": d}
    pillar = lambda i: {"status": "assessed", "score": 4, "confidence": 0.8, "summary": "", "evidence": [ev(i)]}
    data = {
        "ticker": "abc", "as_of": "2026-10-01",
        "pillars": {"moat": pillar(1), "management": pillar(2), "business_quality": pillar(3),
                    "competitive_position": pillar(4), "governance_risk": {"status": "unknown"}},
        "thesis": "Recurring revenue and pricing power sustain margins.",
        "kill_criteria": ["Gross margin below 40% two quarters", "Net debt over 3x EBITDA"],
    }
    data.update(over)
    return QualReport.model_validate(data)


def test_report_accepted_and_composite():
    a = assess_report(_report(), TODAY)
    assert a.accepted and a.composite == pytest.approx(4.0) and not a.veto


def test_future_evidence_is_sanitized():
    r = _report()
    r.pillars.moat.evidence[0].published = date(2027, 1, 1)
    clean, issues = sanitize_report(r, TODAY)
    assert clean.pillars.moat.status == "unknown"
    assert "moat:downgraded_to_unknown" in issues


def test_high_red_flag_vetoes():
    flag = {"severity": "high", "category": "accounting",
            "evidence": {"claim": "Auditor resigned citing disagreements", "source_url": "https://sec.gov/x"}}
    a = assess_report(_report(red_flags=[flag]), TODAY)
    assert a.veto and a.veto_reasons


# --- orchestrator ------------------------------------------------------------------------------

def _universe_snapshot(n_us: int = 12):
    rng = np.random.default_rng(3)
    mkt = rng.normal(0.0003, 0.01, len(IDX))
    series = {f"U{i}": rng.uniform(30, 300) * np.exp(np.cumsum(rng.uniform(0.6, 1.3) * mkt + rng.normal(0, 0.015, len(IDX))))
              for i in range(n_us)}
    series["USDEUR=X"] = np.full(len(IDX), 0.9)
    return load_market_snapshot(list(series)[:-1], _fake_downloader(series))


def test_action_plan_hits_vol_target_and_is_stable_next_month():
    snap = _universe_snapshot()
    m = MandateParams(target_vol=0.10, fee_per_order=1.0, max_fee_drag=0.005, max_var=1.0)   # vol target only
    inp = ActionPlanInput(portfolio_id="p", portfolio_name="p", mandate=m, holdings={}, cash=50_000.0,
                          candidates=list(snap.prices.columns), snapshot=snap, today=TODAY)
    plan = build_action_plan(inp)
    assert plan["orders"] and all(o["side"] == "BUY" for o in plan["orders"])
    assert plan["risk"]["portfolio_vol_after"] == pytest.approx(0.10, abs=0.015)

    inp.holdings = {t["ticker"]: t["final_shares"] for t in plan["targets"] if t["final_shares"] > 0}
    inp.cash = plan["summary"]["cash_after"]
    inp.last_risky_target = plan["risk"]["vol_target"]["risky_target"]
    assert build_action_plan(inp)["orders"] == []


def test_action_plan_vetoed_holding_is_exited():
    snap = _universe_snapshot()
    qual = {"U0": QualSignal(None, False, True, ["accounting: restatement"], TODAY, "", [])}
    inp = ActionPlanInput(portfolio_id="p", portfolio_name="p", mandate=MandateParams(), holdings={"U0": 10},
                          cash=20_000.0, candidates=list(snap.prices.columns), snapshot=snap, today=TODAY, qual=qual)
    plan = build_action_plan(inp)
    sells = [o for o in plan["orders"] if o["side"] == "SELL"]
    assert sells and sells[0]["ticker"] == "U0" and sells[0]["shares"] == 10


# --- London Strategic Edge provider (mocked vault) ---------------------------------------------

def _mock_vault(monkeypatch, calls: list):
    import os
    os.environ.setdefault("JWT_SECRET_KEY", "test")
    from backend import decision_data, lse_client, price_history
    from backend.cache.memory_cache import cache

    monkeypatch.setattr(cache, "_store", {})
    monkeypatch.setattr(price_history._store, "_store", {})
    monkeypatch.setattr(lse_client._ref_cache, "_store", {})
    monkeypatch.setitem(lse_client._ref_state, "retired", False)
    import tempfile
    monkeypatch.setattr(price_history, "DISK_DIR", Path(tempfile.mkdtemp()) / "prices")   # isolate disk cache
    monkeypatch.setenv("LSE_API_KEY", "lse_test_key")
    days = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=500)
    catalog = [
        {"dataset": "options", "symbol": "AAPL", "country_name": "United States"},   # listed first on purpose
        {"dataset": "stocks", "symbol": "AAPL", "country_name": "United States"},
        {"dataset": "stocks", "symbol": "BRK.B", "country_name": "United States"},
        {"dataset": "stocks", "symbol": "MC", "country_name": "United States"},      # Moelis, not LVMH
        {"dataset": "stocks", "symbol": "SAP", "country_name": "Germany"},           # NYSE ADR in USD
        {"dataset": "fx", "symbol": "EUR/USD", "country_name": None},
    ]

    def fake_get(path, params=None, timeout=30.0):
        calls.append((path, (params or {}).get("symbol"), (params or {}).get("dataset")))
        if path == "/catalog":
            return catalog
        px = 1.10 if params["symbol"] == "EUR/USD" else 100.0
        return [{"ts": f"{d.date()} 00:00:00", "open": px, "high": px * 1.01, "low": px * 0.99, "close": px, "volume": 1}
                for d in days]

    monkeypatch.setattr(lse_client, "_get", fake_get)
    yahoo_calls: list = []

    def fake_yahoo(tickers, period="2y", **_):
        yahoo_calls.append(list(tickers))
        return pd.concat({f: pd.DataFrame({t: np.full(len(days), 50.0) for t in tickers}, index=days)
                          for f in ("Open", "High", "Low", "Close")}, axis=1)

    monkeypatch.setattr(decision_data, "safe_download", fake_yahoo)       # FX tier
    monkeypatch.setattr(price_history, "safe_download", fake_yahoo)       # securities tier
    monkeypatch.setattr(price_history, "_fallback_market_data_db", lambda *a, **k: pd.DataFrame())
    return decision_data, lse_client, yahoo_calls


def test_lse_symbol_resolution(monkeypatch):
    _, lse, _ = _mock_vault(monkeypatch, [])
    assert lse.resolve_symbol("AAPL") == "AAPL"
    assert lse.resolve_symbol("BRK-B") == "BRK.B"
    assert lse.resolve_symbol("SAP.DE") is None           # root SAP is the USD ADR: never substituted
    assert lse.resolve_symbol("MC.PA") is None
    assert lse.resolve_symbol("VOD.L") is None
    assert lse.resolve_symbol("SAP") == "SAP"
    assert lse._index()["AAPL"]["dataset"] == "stocks"    # options row never wins
    assert lse.country_of("SAP") == "Germany"


def test_lse_is_primary_and_yahoo_only_fills_gaps(monkeypatch):
    calls: list = []
    dd, _, yahoo_calls = _mock_vault(monkeypatch, calls)
    raw = dd.decision_downloader(["AAPL", "MC.PA"], period="2y")
    assert set(raw["Close"].columns) == {"AAPL", "MC.PA"}
    assert raw["Close"]["AAPL"].iloc[-1] == pytest.approx(100.0)   # LSE
    assert yahoo_calls == [["MC.PA"]]                                # only the gap
    assert dd.sources(["AAPL", "MC.PA"]) == {"AAPL": "lse", "MC.PA": "yahoo"}
    assert ("/candles", "AAPL", "stocks") in calls


def test_lse_fx_inverts_reverse_pair(monkeypatch):
    dd, _, _ = _mock_vault(monkeypatch, [])
    fx = dd.decision_downloader(["USDEUR=X"], period="2y")
    assert fx["Close"]["USDEUR=X"].iloc[-1] == pytest.approx(1 / 1.10)
    assert dd.sources(["USDEUR=X"]) == {"USDEUR=X": "lse"}


def test_stale_series_is_flagged_not_priced():
    old = pd.bdate_range(end=pd.Timestamp.today().normalize() - pd.Timedelta(days=180), periods=520)
    def download(tickers, period="2y", **_):
        tickers = [tickers] if isinstance(tickers, str) else tickers
        return pd.concat({f: pd.DataFrame({t: np.full(len(old), 100.0) for t in tickers}, index=old)
                          for f in ("Open", "High", "Low", "Close")}, axis=1)
    snap = load_market_snapshot(["AAA.PA"], download)
    assert snap.missing["AAA.PA"].startswith("stale_data")
    assert "AAA.PA" not in snap.last_price_base.index


def test_pea_requires_eea_listing_and_office():
    from src.pf_engine.decision.action_plan import pea_eligibility
    assert pea_eligibility("NVO", "Denmark", set()) == (False, True)        # US ADR
    assert pea_eligibility("AAPL.DE", "United States", set()) == (False, True)
    assert pea_eligibility("MC.PA", "France", set()) == (True, True)
    assert pea_eligibility("MC.PA", None, set()) == (True, False)
    assert pea_eligibility("CW8.PA", None, {"CW8.PA"}) == (True, True)



# --- risk budget: VaR limit, beta ceiling, max diversification, broker availability ------------------

def _plan_with_benchmark(**mandate):
    snap = _universe_snapshot()
    rets = snap.log_returns()
    bench = rets.mean(axis=1)                                   # equal-weight market proxy
    m = MandateParams(fee_per_order=1.0, max_fee_drag=0.005, **mandate)
    inp = ActionPlanInput(portfolio_id="p", portfolio_name="p", mandate=m, holdings={}, cash=100_000.0,
                          candidates=list(snap.prices.columns), snapshot=snap, today=TODAY, benchmark_returns=bench)
    return build_action_plan(inp), inp


def test_var_limit_caps_the_risky_sleeve():
    plan, _ = _plan_with_benchmark(target_vol=0.20, max_var=0.10)
    v = plan["risk"]["var"]
    assert v["binding"] and v["within_limit"]
    assert v["parametric_after"] <= 0.105
    assert plan["summary"]["cash_target"] > 0


def test_beta_ceiling_and_diversification_reported():
    plan, _ = _plan_with_benchmark(target_vol=0.12, max_var=1.0, max_beta=0.9)
    b, d = plan["risk"]["beta"], plan["risk"]["diversification"]
    cap = max(0.9, (b["floor"] or 0) + 0.01)
    assert b["sleeve_beta"] <= cap + 0.02
    assert d["ratio"] >= 1.0 and plan["risk"]["weighting"]["method"] == "max_diversification"
    assert plan["risk"]["alpha"]["in_sample_jensen_t"] is not None


def test_buy_blocked_tickers_are_not_bought():
    snap = _universe_snapshot()
    blocked = {snap.prices.columns[0]: "ibkr_unavailable"}
    m = MandateParams(fee_per_order=1.0, max_var=1.0)
    inp = ActionPlanInput(portfolio_id="p", portfolio_name="p", mandate=m, holdings={}, cash=50_000.0,
                          candidates=list(snap.prices.columns), snapshot=snap, today=TODAY, buy_blocked=blocked)
    plan = build_action_plan(inp)
    assert all(o["ticker"] not in blocked for o in plan["orders"])
    assert {"ticker": snap.prices.columns[0], "reason": "ibkr_unavailable"} in plan["selection"]["excluded"]


def test_exit_rules_review_stop_and_thesis():
    from datetime import date
    from src.pf_engine.decision.exits import ExitRules, evaluate_exits, stop_distance

    rules = ExitRules()
    assert stop_distance(0.06, rules) == 0.50          # 3% / 6% = 50%, capped at stop_max
    assert stop_distance(0.10, rules) == pytest.approx(0.30)
    assert stop_distance(0.20, rules) == 0.25          # floor: never tighter than stop_min
    idx = pd.bdate_range("2026-01-01", periods=120)
    close = pd.DataFrame({"A": np.linspace(100, 120, 120), "B": np.r_[np.linspace(100, 130, 60), np.linspace(130, 95, 60)],
                          "C": np.r_[np.full(60, 100.0), np.linspace(100, 60, 60)]}, index=idx)
    last = close.iloc[-1]
    ok = {"accepted": True, "veto": False, "as_of": date(2026, 6, 1)}
    sig = evaluate_exits({"A": 10, "B": 10, "C": 10}, {"A": 0.1, "B": 0.1, "C": 0.1}, close, last,
                         {"A": {"entry_price": 100.0, "entry_date": "2026-01-01"},
                          "B": {"entry_price": 100.0, "entry_date": "2026-01-01"},
                          "C": {"entry_price": 100.0, "entry_date": "2026-01-01"}},
                         {"A": ok, "B": ok, "C": {"accepted": True, "veto": True, "as_of": date(2026, 6, 1)}},
                         date(2026, 6, 20), rules)
    assert sig["A"].action == "hold"
    assert sig["B"].action == "review" and "drawdown_review" in sig["B"].reasons      # -27% from the 130 peak
    assert sig["C"].action == "exit" and {"ruin_stop", "thesis_invalidated"} <= set(sig["C"].reasons)
    stale = evaluate_exits({"A": 1}, {"A": 0.1}, close, last, {}, {"A": {"accepted": True, "veto": False,
                           "as_of": date(2025, 1, 1)}}, date(2026, 6, 20), rules)
    assert stale["A"].action == "review" and "thesis_stale" in stale["A"].reasons


def test_fixed_weights_are_respected():
    snap = _universe_snapshot()
    cols = list(snap.prices.columns)[:4]
    tw = dict(zip(cols, [0.4, 0.3, 0.2, 0.1]))
    plan, _ = _plan_with_benchmark(target_vol=0.60, weighting="fixed", target_weights=tw, max_weight=0.5)
    assert plan["risk"]["weighting"]["method"] == "fixed"
    got = {t["ticker"]: t["weight_in_risky"] for t in plan["targets"]}
    assert set(got) == set(cols)
    for t, w in tw.items():
        assert got[t] == pytest.approx(w, abs=0.01)


def test_cash_reserve_band():
    snap = _universe_snapshot()
    cols = list(snap.prices.columns)[:4]
    tw = dict(zip(cols, [0.4, 0.3, 0.2, 0.1]))
    plan, _ = _plan_with_benchmark(target_vol=0.60, weighting="fixed", target_weights=tw, max_weight=0.5, cash_min=0.05, cash_max=0.10)
    cash_share = plan["summary"]["cash_after"] / plan["summary"]["total_value"]
    assert 0.05 <= cash_share <= 0.10
