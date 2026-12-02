"""
Unit tests for SectorCompositeEngine (Markowitz & López de Prado scoring combination).
"""

import numpy as np
import pandas as pd
import pytest

from src.pf_engine.scorer.sector_composite_engine import (
    SectorCompositeEngine,
    deprado_factor_parity_weights,
    get_sector_factor_specs,
    markowitz_ic_weights,
    probit_zscore,
)


def test_get_sector_factor_specs():
    std_specs = get_sector_factor_specs("Technology")
    assert any(s.column == "gpoa" for s in std_specs)
    assert any(s.column == "roc" for s in std_specs)

    fin_specs = get_sector_factor_specs("Financial Services")
    assert any(s.column == "roe" for s in fin_specs)
    assert any(s.column == "bm" for s in fin_specs)
    # Financials must not score Net Debt to EBITDA or Gross Margins
    assert not any(s.column == "gpoa" for s in fin_specs)


def test_probit_zscore_properties():
    # Regular series
    s = pd.Series([10.0, 20.0, 30.0, 40.0, 50.0])
    z = probit_zscore(s)
    assert len(z) == 5
    assert z.iloc[0] < z.iloc[1] < z.iloc[2] < z.iloc[3] < z.iloc[4]
    # Extreme outlier resistance: the 500000.0 should not blow up the score scale
    s_outlier = pd.Series([10.0, 20.0, 30.0, 40.0, 500000.0])
    z_outlier = probit_zscore(s_outlier)
    np.testing.assert_allclose(z.values, z_outlier.values, atol=1e-5)


def test_markowitz_and_deprado_weights():
    # 3 factors: factor 0 & 1 are highly correlated (0.90), factor 2 is orthogonal
    corr = np.array([
        [1.0, 0.90, 0.05],
        [0.90, 1.0, 0.05],
        [0.05, 0.05, 1.0]
    ])
    ic = np.array([0.05, 0.05, 0.05])

    # Markowitz
    w_mark = markowitz_ic_weights(ic, corr, shrinkage=0.10)
    assert len(w_mark) == 3
    assert np.isclose(np.sum(w_mark), 1.0)
    assert np.all(w_mark >= 0.0)
    # The orthogonal factor 2 must receive a higher weight than factors 0 and 1
    assert w_mark[2] > w_mark[0]

    # López de Prado Hierarchical Factor Parity
    w_hrp = deprado_factor_parity_weights(ic, corr)
    assert len(w_hrp) == 3
    assert np.isclose(np.sum(w_hrp), 1.0)
    assert np.all(w_hrp >= 0.0)
    # Factor 2 should also receive higher cluster weight than redundant 0 & 1
    assert w_hrp[2] > w_hrp[0]


def test_sector_composite_engine_pipeline():
    dates = pd.date_range("2024-01-01", periods=12, freq="ME")
    tickers = ["AAPL", "MSFT", "GOOGL", "NVDA", "ORCL"]
    records = []
    
    for d in dates:
        for t in tickers:
            records.append({
                "date": d,
                "Ticker": t,
                "sector": "Technology",
                "gpoa": np.random.uniform(0.1, 0.5),
                "roc": np.random.uniform(0.1, 0.3),
                "acc": np.random.uniform(-0.1, 0.1),
                "issue": np.random.uniform(-0.05, 0.02),
                "fcfp": np.random.uniform(0.02, 0.08),
                "ebit_ev": np.random.uniform(0.04, 0.12),
                "ep": np.random.uniform(0.03, 0.07),
                "mom_12_1": np.random.uniform(-0.1, 0.4),
                "low_vol": np.random.uniform(2.0, 5.0),
                "low_beta": np.random.uniform(0.5, 1.5),
                "fwd_1m": np.random.normal(0.01, 0.05),
            })
    df_panel = pd.DataFrame(records)
    
    engine = SectorCompositeEngine(df_panel, fwd_col="fwd_1m")
    res = engine.run_sector_pipeline("Technology", tickers)
    
    assert res["sector"] == "Technology"
    assert res["n_tickers"] == 5
    assert "Score_Markowitz" in res["latest_rankings"].columns
    assert "Score_DePrado" in res["latest_rankings"].columns
    assert "Score_Equal" in res["latest_rankings"].columns
    assert len(res["latest_rankings"]) == 5
