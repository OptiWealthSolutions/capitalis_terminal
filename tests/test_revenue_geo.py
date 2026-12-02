from datetime import date

import pytest
from pydantic import ValidationError

from src.pf_engine.qualitative.revenue_geo import RevenueGeography, exposure


def _report(**kw):
    base = dict(ticker="tsm", fiscal_year=2025, period_end=date(2025, 12, 31),
                slices=[{"bucket": "United States", "share": 0.75}, {"bucket": "China & Hong Kong", "share": 0.10},
                        {"bucket": "Taiwan", "share": 0.15}],
                source_url="https://example.com/20f.pdf", source_title="Form 20-F 2025")
    base.update(kw)
    return RevenueGeography(**base)


def test_valid_report_normalizes_ticker():
    r = _report()
    assert r.ticker == "TSM" and len(r.slices) == 3


def test_shares_must_sum_to_one_and_buckets_are_fixed():
    with pytest.raises(ValidationError):
        _report(slices=[{"bucket": "United States", "share": 0.5}])
    with pytest.raises(ValidationError):
        _report(slices=[{"bucket": "Mars", "share": 1.0}])
    with pytest.raises(ValidationError):
        _report(slices=[{"bucket": "Japan", "share": 0.5}, {"bucket": "Japan", "share": 0.5}])


def test_portfolio_exposure_is_weighted_and_reports_missing():
    geo = {"A": {"United States": 1.0}, "B": {"Japan": 0.5, "United States": 0.5}}
    exp, missing = exposure({"A": 0.5, "B": 0.25, "C": 0.25}, geo)
    assert missing == ["C"]
    assert exp["United States"] == pytest.approx(0.5 / 0.75 + 0.125 / 0.75)
    assert exp["Japan"] == pytest.approx(0.125 / 0.75)
    assert exp.sum() == pytest.approx(1.0)
