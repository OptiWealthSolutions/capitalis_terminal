"""
Screening profiles, factor regressions (OLS + overfitting controls) and scorer fixes.
Synthetic, offline, deterministic.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.pf_engine.factor_pricing import exposures as ex
from src.pf_engine.factor_pricing.factors import FACTORS, _parse_ff_csv, region_for
from src.pf_engine.factor_pricing.ols import benjamini_hochberg, ols_many, vif
from src.pf_engine.screener.profiles import Profile, Rule, apply_rules, dedupe_listings, price_metrics, run_profile

IDX = pd.bdate_range("2021-01-01", periods=1100)


def _factors(seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    sd = {"MKT": 0.011, "SMB": 0.006, "HML": 0.007, "RMW": 0.004, "CMA": 0.004, "MOM": 0.008}
    f = pd.DataFrame({k: rng.normal(0.0002, v, len(IDX)) for k, v in sd.items()}, index=IDX)
    f["RF"] = 0.0001
    return f


def _prices(f: pd.DataFrame, betas: pd.DataFrame, idio: float, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    r = f[FACTORS].to_numpy() @ betas[FACTORS].to_numpy().T + f["RF"].to_numpy()[:, None]
    r += rng.normal(0, idio, r.shape)
    return pd.DataFrame(100 * np.cumprod(1 + r, axis=0), index=f.index, columns=betas.index)


@pytest.fixture(autouse=True)
def _offline_premia(monkeypatch):
    prem = pd.Series({"MKT": 0.07, "SMB": 0.02, "HML": 0.03, "RMW": 0.03, "CMA": 0.03, "MOM": 0.06})
    monkeypatch.setattr(ex, "long_run_premia", lambda region, start=None, end=None: prem)


# --- factor data ---------------------------------------------------------------------------------

def test_parse_ken_french_csv():
    text = "Header line\n\n,Mkt-RF,SMB,HML,RMW,CMA,RF\n20260102,  1.00, -0.50, 0.10, 0.00, 0.20, 0.01\n" \
           "20260105, -99.99, 0.30, 0.00, 0.10, 0.00, 0.01\n\n Annual Factors\n,Mkt-RF\n2025, 10.0\n"
    df = _parse_ff_csv(text)
    assert list(df.columns) == ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"]
    assert len(df) == 2 and df.iloc[0]["Mkt-RF"] == pytest.approx(0.01)
    assert np.isnan(df.iloc[1]["Mkt-RF"])                        # -99.99 = missing


def test_region_mapping():
    assert region_for("AAPL") == "US" and region_for("BRK.B") == "US"
    assert region_for("MC.PA") == "Europe" and region_for("ULVR.L") == "Europe"
    assert region_for("RY.TO") == "North_America" and region_for("7203.T") == "Developed"


# --- OLS ------------------------------------------------------------------------------------------

def test_ols_recovers_betas_and_handles_gaps():
    f = _factors()
    true = pd.DataFrame({"MKT": [0.8, 1.2], "SMB": [0.5, -0.3], "HML": [0.0, 0.4], "RMW": 0.0, "CMA": 0.0, "MOM": 0.0},
                        index=["A", "B"])
    rets = _prices(f, true, idio=0.004).pct_change().iloc[1:] - 0.0001
    rets.iloc[:200, 1] = np.nan                                   # B has a gap: solved on its own rows
    res = ols_many(rets, f[["MKT", "SMB", "HML"]].iloc[1:])
    assert res.params.loc["A", "MKT"] == pytest.approx(0.8, abs=0.05)
    assert res.params.loc["B", "HML"] == pytest.approx(0.4, abs=0.08)
    assert res.nobs["B"] < res.nobs["A"]
    assert (res.tstats["MKT"] > 10).all()


def test_vif_and_bh():
    f = _factors()
    x = f[["MKT", "SMB"]].copy()
    x["DUP"] = x["MKT"] * 0.98 + np.random.default_rng(3).normal(0, 0.001, len(x))
    v = vif(x)
    assert v["DUP"] > 20 and v["SMB"] < 2
    q = benjamini_hochberg(pd.Series([0.001, 0.02, 0.04, 0.5]))
    assert q.iloc[0] == pytest.approx(0.004) and q.iloc[3] == pytest.approx(0.5)


# --- exposures, model choice, overfitting controls -------------------------------------------------

def test_parsimonious_model_when_extra_factors_are_noise():
    f = _factors()
    rng = np.random.default_rng(5)
    n = 60
    betas = pd.DataFrame({"MKT": rng.uniform(0.6, 1.4, n), "SMB": 0.0, "HML": 0.0, "RMW": 0.0, "CMA": 0.0, "MOM": 0.0},
                         index=[f"S{i}" for i in range(n)])
    res = ex.estimate_region(_prices(f, betas, idio=0.015), "US", ex.ExposureConfig(freq="D"), factors_daily=f)
    assert res.model_for_er == "CAPM"                             # richer models do not beat it out of sample
    assert res.diagnostics["alphas_significant_fdr10"] <= 3      # true alphas are zero
    corr = np.corrcoef(betas["MKT"], res.table["beta_MKT"].reindex(betas.index))[0, 1]
    assert corr > 0.95


def test_rich_model_chosen_when_factors_are_real():
    f = _factors()
    rng = np.random.default_rng(6)
    n = 60
    betas = pd.DataFrame({"MKT": rng.uniform(0.6, 1.4, n), "SMB": rng.normal(0, 0.8, n), "HML": rng.normal(0, 0.8, n),
                          "RMW": 0.0, "CMA": 0.0, "MOM": rng.normal(0, 0.8, n)}, index=[f"S{i}" for i in range(n)])
    res = ex.estimate_region(_prices(f, betas, idio=0.008), "US", ex.ExposureConfig(freq="D"), factors_daily=f)
    assert res.model_for_er in ("CARHART4", "FF6")
    assert res.diagnostics["beta_persistence"]["HML"] > 0.7


def test_expected_return_uses_haircut_premia_not_alpha():
    f = _factors()
    betas = pd.DataFrame({"MKT": [1.0], "SMB": 0.0, "HML": 0.0, "RMW": 0.0, "CMA": 0.0, "MOM": 0.0}, index=["X"])
    res = ex.estimate_region(_prices(f, betas, idio=0.002), "US", ex.ExposureConfig(freq="D", shrink=False),
                             factors_daily=f)
    row = res.table.loc["X"]
    rf = 0.0001 * 252
    assert row["exp_return_ann"] == pytest.approx(rf + row["beta_MKT"] * 0.07, abs=1e-6)
    assert res.diagnostics["premia_used"]["SMB"] == pytest.approx(0.01)   # 0.02 x 0.5 style haircut


# --- profile screen ---------------------------------------------------------------------------------

def _universe() -> pd.DataFrame:
    return pd.DataFrame({
        "symbol": ["GOOD", "BANK", "LEVER", "SMALL", "PRICEY", "TECH2"],
        "longName": ["Good Co", "Bank Corp", "Lever Inc", "Small plc", "Pricey SA", "Tech Two"],
        "sector": ["Industrials", "Financial Services", "Industrials", "Industrials", "Technology", "Technology"],
        "country": ["United States"] * 6,
        "marketCapUSD": [5e10, 8e10, 5e10, 1e9, 9e10, 6e10],
        "avgDollarVolumeM": [100, 200, 100, 5, 300, 150],
        "returnOnInvestedCapital": [0.18, 0.02, 0.15, 0.2, 0.30, 0.22],
        "returnOnEquity": [0.2, 0.15, 0.2, 0.2, 0.4, 0.25],
        "netDebtToEBITDA": [1.0, 12.0, 4.0, 0.5, 0.2, 0.3],
        "enterpriseToEbitda": [12, np.nan, 10, 8, 60, 15],
    })


def test_rules_scope_sectors_and_percentiles():
    uni = _universe().set_index("symbol", drop=False)
    rules = [
        Rule("marketCapUSD", ">=", 5e9, "size"),
        Rule("returnOnInvestedCapital", ">=", 0.10, "roic", exempt_sectors=("Financial Services",)),
        Rule("netDebtToEBITDA", "<=", 2.5, "lev", exempt_sectors=("Financial Services",)),
        Rule("enterpriseToEbitda", "<=", 0.5, "value", sector_percentile=True, exempt_sectors=("Financial Services",)),
    ]
    out, funnel = apply_rules(uni, rules)
    # BANK exempt from ROIC / leverage / value. GOOD (EV/EBITDA 12) is the most expensive of the whole
    # Industrials sector (12, 10, 8) even after SMALL and LEVER left the funnel: percentile on the full sector.
    assert set(out.index) == {"BANK", "TECH2"}
    assert [f["removed_in_sequence"] for f in funnel] == [1, 0, 1, 2]       # value removes GOOD and PRICEY


def test_dedupe_keeps_home_listing():
    df = pd.DataFrame({"symbol": ["BBVA", "BBVA.MC", "MSFT"],
                       "longName": ["Banco Bilbao Vizcaya Argentaria, S.A.", "Banco Bilbao Vizcaya Argentaria S.A.", "Microsoft Corp"],
                       "country": ["Spain", "Spain", "United States"], "avgDollarVolumeM": [300, 200, 900]}).set_index("symbol", drop=False)
    assert list(dedupe_listings(df).index) == ["BBVA.MC", "MSFT"]


def test_price_metrics_and_stage2():
    idx = pd.bdate_range("2023-01-02", periods=800)
    up = pd.Series(np.linspace(100, 160, 800), index=idx)
    crash = pd.Series(np.r_[np.linspace(100, 150, 500), np.linspace(150, 60, 300)], index=idx)
    m = price_metrics(pd.DataFrame({"UP": up, "CRASH": crash}))
    assert m.loc["UP", "momentum_12_1"] > 0 and m.loc["CRASH", "momentum_12_1"] < 0
    assert m.loc["CRASH", "max_drawdown_3y"] < -0.5
    uni = _universe()
    uni["symbol"] = ["UP", "BANK", "LEVER", "SMALL", "PRICEY", "CRASH"]
    prof = Profile("t", "t", "t", (0.1, 0.2), (0.12, 0.16), rules=[
        Rule("marketCapUSD", ">=", 5e9, "size"),
        Rule("max_drawdown_3y", ">=", -0.45, "dd", stage=2),
        Rule("momentum_12_1", ">=", 0.0, "mom", stage=2),
    ])
    closes = pd.DataFrame({"UP": up, "CRASH": crash})
    res = run_profile(uni, prof, price_loader=lambda t: closes[[c for c in t if c in closes.columns]])
    assert set(res["result"]["symbol"]) == {"UP"}
    assert res["funnel"][-1]["stage"] == 2 and res["stage1_count"] == 5


# --- scorer fixes -----------------------------------------------------------------------------------

def test_scorer_keeps_exchange_suffixes(monkeypatch):
    from src.pf_engine.scorer import scorer as sc_mod
    import inspect
    src = inspect.getsource(sc_mod.Scorer.ComputeScore)
    assert "suffix in ('A', 'B', 'C', 'K')" in src                 # RY.TO / NXT.L / 7203.T untouched
    assert "(x - global_mean) / global_std" in src                 # small sectors fall back to global z


def test_price_metrics_use_each_market_own_sessions():
    """A US + UK frame has extra union rows (different holidays): 12-1 momentum must still span 12 months."""
    us_days = pd.bdate_range("2022-01-03", "2026-10-27")
    uk_days = us_days[us_days.dayofweek != 0][::1]                  # UK series misses every Monday
    uk = pd.Series(np.linspace(100, 200, len(uk_days)), index=uk_days)
    us = pd.Series(100.0, index=us_days)
    frame = pd.DataFrame({"US": us, "UK": uk})                     # union calendar, NaN on UK Mondays
    m = price_metrics(frame)
    s = uk.dropna()
    assert m.loc["UK", "momentum_12_1"] == pytest.approx(s.iloc[-22] / s.iloc[-253] - 1.0)
