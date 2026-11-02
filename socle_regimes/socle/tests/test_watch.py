"""Ajouts du 2026-11-02 : intérêts non publiés, capitalisations en devise locale, veille hebdomadaire."""

import numpy as np
import pandas as pd
import pytest

from socle import config, screening, watch
from socle.tests.test_rules import _metrics

CFG = config.load()


def test_interest_cover_unpublished_with_low_debt_is_not_eliminatory():
    e = screening.eliminatory(_metrics(interest_cover=np.nan, net_debt_ebitda=0.3), CFG)
    assert not e.loc["X", "eliminated"]


def test_interest_cover_unpublished_with_debt_stays_unverifiable():
    e = screening.eliminatory(_metrics(interest_cover=np.nan, net_debt_ebitda=2.0), CFG)
    assert e.loc["X", "el_unverifiable"] and e.loc["X", "eliminated"]


def test_mcap_left_in_local_currency_is_converted(monkeypatch):
    rates = {"USD": 1 / 1.1, "NOK": 1 / 11.0, "EUR": 1.0}
    monkeypatch.setattr(screening.data, "fx_eur", lambda c: rates[c])
    u = pd.DataFrame({"longName": ["Equi", "Equi", "Solo"], "currency": ["NOK", "USD", "NOK"],
                      "marketCap": [1100e9, 100e9, 110e9], "marketCapUSD": [1100e9, 100e9, 110e9]})
    m = screening._mcap_usd(u)
    assert m.iloc[0] == pytest.approx(100e9)          # valeur de la cotation USD de la même société
    assert m.iloc[2] == pytest.approx(110e9 * 1.1 / 11.0)


def _w(plan=None, snap=None):
    base = {"date": "2026-11-02", "quadrant": "bust_inflation", "antifragile": "gold", "lines": [], "tranche_dates": [],
            "regime": {"energie_gap": -0.02, "monnaie_gap": -0.4, "energie_ma": 7.0, "wti_threshold": 105.0,
                       "gold_threshold": 200.0}, "r16": {"triggered": False}}
    base.update(plan or {})
    return watch.Watch(pd.Timestamp("2026-11-09"), base, snap or {"prices": {}, "positions": {}, "cash_eur": {}})


def test_guard_index_drop_blocks_orders():
    w = _w(snap={"prices": {"SPY": 96.0}, "prev_close": {"SPY": 100.0}})
    watch.check_guard(w, CFG)
    assert w.findings and w.findings[0].level == "ACTION"


def test_regime_alert_when_wti_crosses_threshold():
    w = _w(snap={"prices": {"SPY": 700.0, "WTI": 95.0}})       # seuil 700 / 7 = 100 ; WTI sous le seuil -> +1
    watch.check_regime(w)
    assert w.findings[0].level == "ALERTE"


def test_r21_band_and_r22_trim():
    lines = [{"block": "base", "role": "croissance_monde", "symbol": "A", "weight": 0.20},
             {"block": "satellite", "role": "actifs_reels", "symbol": "S", "weight": 0.03}]
    snap = {"prices": {}, "positions": {"acc": {"A": {"value_eur": 300.0}, "S": {"value_eur": 60.0}}},
            "cash_eur": {"acc": 640.0}}
    w = _w({"lines": lines}, snap)
    watch.check_bands(w, CFG)
    txt = " ".join(f.text for f in w.findings)
    assert "croissance_monde" in txt and "S :" in txt          # 30 % contre 20 % ; 6 % > 5 % et > 1,5 × 3 %
