"""Un test (au moins) par règle R1-R24 implémentée. Données synthétiques : aucun fichier de données requis."""

import numpy as np
import pandas as pd
import pytest

from socle import config, rebalancing, regime, risk, roles, screening, timing, weighting

CFG = config.load()


def _months(n, start="2010-01"):
    return pd.period_range(start, periods=n, freq="M")


# ---------------------------------------------------------------- §2

def test_r1_r2_architecture():
    assert roles.check_architecture(0.70, 0.30, CFG) == []
    assert any("R1" in e for e in roles.check_architecture(0.55, 0.30, CFG))
    assert any("R2" in e for e in roles.check_architecture(0.60, 0.41, CFG))


def test_r3_energy_share_of_growth():
    t = roles.base_targets(CFG, "gold", "boom_inflation")
    g = t["growth_world"] + t["growth_energy"]
    assert t["growth_energy"] / g == pytest.approx(CFG["architecture"]["energy_min_share_of_growth"])
    assert sum(t.values()) == pytest.approx(CFG["architecture"]["base_weight"], abs=1e-6)


# ---------------------------------------------------------------- §3

def test_bond_tr_par_bond_flat_rates_earns_coupon():
    assert regime.bond_tr(0.05, 0.05) == pytest.approx(0.05 / 12, abs=1e-4)
    assert regime.bond_tr(0.05, 0.06) < 0 < regime.bond_tr(0.05, 0.04)


def test_above_ma_signal():
    s = pd.Series(np.r_[np.ones(84), 2.0], index=_months(85))
    sig = regime.above_ma(s, 84)
    assert np.isnan(sig.iloc[82]) and sig.iloc[-1] == 1.0
    s2 = pd.Series(np.r_[np.ones(84) * 2, 1.0], index=_months(85))
    assert regime.above_ma(s2, 84).iloc[-1] == -1.0


def test_quadrant_table():
    assert regime.quadrant(1, 1)[2] == 2
    assert regime.quadrant(-1, -1)[2] == -2
    assert regime.quadrant(1, -1)[0] == "boom_inflation"
    assert regime.quadrant(-1, 1)[0] == "bust_deflation"


def test_r4_antifragile_never_both():
    assert regime.antifragile_choice(-1) == "gold"
    assert regime.antifragile_choice(1) == "bonds"
    t = roles.base_targets(CFG, "gold", "boom_inflation")
    assert "antifragile_gold" in t and not any(k.startswith("antifragile_bonds") for k in t)


def test_r5_r6_regime_from_month_end_and_change_flag():
    n = 100
    idx = _months(n)
    spx = pd.Series(np.linspace(100, 200, n), index=idx)
    wti = pd.Series(50.0, index=idx)
    wti.iloc[-1] = 500.0                      # choc pétrolier le dernier mois -> S_energie bascule à −1
    macro = pd.DataFrame({"spx": spx, "wti": wti, "gold": 1000.0, "y10": 4.0})
    r = regime.regime_at(macro, idx[-1], 84)
    assert r.s_energie == -1 and r.changed
    assert CFG["satellite_pockets"][r.quadrant]["name"] in {"defense", "defensif"}


# ---------------------------------------------------------------- §4.2

def test_r9_bonds_role_cash_only_in_deflationary_bust():
    t = roles.base_targets(CFG, "bonds", "bust_deflation")
    assert t["antifragile_bonds_defensives"] == 0
    t2 = roles.base_targets(CFG, "bonds", "boom_deflation")
    assert t2["antifragile_bonds_defensives"] == pytest.approx(t2["antifragile_bonds_cash"])


def test_r7_r8_thresholds_in_config():
    g = CFG["roles_mode_B"]["gold"]
    assert g["eligibility"] == {"min_corr_gold_36m": 0.60, "max_beta_market_36m": 0.70}
    assert g["min_names_per_bucket"] == 3


# ---------------------------------------------------------------- §5

def _metrics(**kw):
    base = dict(net_debt_ebitda=1.0, interest_cover=20.0, fcf_neg_last3=0, fcf_known_last3=3, share_cagr_3y=0.0)
    base.update(kw)
    return pd.DataFrame([base], index=["X"])


@pytest.mark.parametrize("kw,col", [({"net_debt_ebitda": 3.5}, "el_net_debt_ebitda"),
                                    ({"interest_cover": 4.0}, "el_interest_cover"),
                                    ({"fcf_neg_last3": 2}, "el_fcf_negative"),
                                    ({"share_cagr_3y": 0.04}, "el_dilution"),
                                    ({"interest_cover": np.nan, "net_debt_ebitda": 2.0}, "el_unverifiable")])
def test_eliminatory_filters(kw, col):
    e = screening.eliminatory(_metrics(**kw), CFG)
    assert e.loc["X", col] and e.loc["X", "eliminated"]
    assert not screening.eliminatory(_metrics(), CFG).loc["X", "eliminated"]


def _grid_row(**kw):
    r = dict(sector_key="technology", category="valeur_solide", roce_5y=0.30, roce_8y=0.30, gross_margin=0.6,
             gross_margin_8y=0.6, op_margin=0.3, op_margin_8y=0.3, cash_conversion=0.9, cash_conversion_8y=0.9,
             interest_cover=20.0, eps_cagr_5y=0.12, rev_cagr_5y=0.08, peg=1.2, ev_ebit=18.0)
    r.update(kw)
    return pd.DataFrame([r], index=["X"])


def test_grid_full_score_and_ev_ebit_quality_adjustment():
    g = screening.grid(_grid_row(), CFG)
    assert g.loc["X", "score"] == 10                      # EV/EBIT 18 ≤ 20 car ROCE > 25 %
    g2 = screening.grid(_grid_row(roce_5y=0.20), CFG)
    assert not g2.loc["X", "pt_ev_ebit"] and g2.loc["X", "score"] == 8


def test_grid_cyclicals_use_8y_average():
    g = screening.grid(_grid_row(category="cyclique", roce_5y=0.40, roce_8y=0.10, sector_key="energy"), CFG)
    assert g.loc["X", "roce_used"] == 0.10


def test_r11_r12_thresholds():
    assert CFG["screening"]["entry_score_min"] == 7 and CFG["screening"]["exit_score_below"] == 5


def test_r13_max_price_is_minimum_of_applicable():
    m = pd.DataFrame([dict(category="valeur_solide", eps=10.0, eps_norm_8y=10.0, ebit=100.0, ebit_norm_8y=100.0,
                           eps_cagr_5y=0.10, roce_used=0.20, net_debt=0.0, shares=10.0, fcf=50.0)], index=["X"])
    v = screening.valuation(m, CFG)
    assert v.loc["X", "px_peg"] == pytest.approx(1.5 * 10 * 10)            # 150
    assert v.loc["X", "px_ev_ebit"] == pytest.approx(12 * 100 / 10)        # 120
    assert v.loc["X", "px_fcf"] == pytest.approx(5 / 0.035)                # 142,9
    assert v.loc["X", "max_price"] == pytest.approx(120)
    m.loc["X", "category"] = "cyclique"
    assert np.isnan(screening.valuation(m, CFG).loc["X", "px_peg"])       # PEG non applicable aux cycliques


# ---------------------------------------------------------------- §6

def test_r14_top_two_per_sector():
    from socle import ranking
    df = pd.DataFrame({"composite": [0.9, 0.8, 0.7, 0.6], "sector_key": ["a", "a", "a", "b"]}, index=list("wxyz"))
    out = ranking.top_per_sector(df, CFG)
    assert list(out.index) == ["w", "x", "z"]


def test_composite_formula():
    from socle import ranking
    df = pd.DataFrame({"score": [10, 5], "discount": [1.0, 0.0]}, index=["a", "b"])
    out = ranking.composite(df, pd.Series({"a": 0.5, "b": 0.1}), CFG)
    assert out.loc["a", "composite"] == pytest.approx(0.5 + 0.3 + 0.2)
    assert out.loc["b", "composite"] == pytest.approx(0.25 + 0 + 0.2 * 0.5)


# ---------------------------------------------------------------- §7

def test_hrp_weights_sum_to_one_and_favour_low_vol():
    rng = np.random.default_rng(0)
    r = pd.DataFrame(rng.normal(0, [0.02, 0.04, 0.08], size=(36, 3)), columns=list("abc"))
    w, method = weighting.pocket_weights(r, CFG)
    assert method.startswith("HRP") and w.sum() == pytest.approx(1)
    assert w["a"] > w["b"] > w["c"]


def test_r15_caps_and_floor():
    w = pd.Series({"a": 0.08, "b": 0.05, "c": 0.04, "d": 0.005})
    s = pd.Series({"a": "x", "b": "x", "c": "x", "d": "y"})
    out, notes = weighting.apply_caps(w, s, CFG)
    assert out.max() <= 0.05 + 1e-12
    assert out[s[out.index] == "x"].sum() <= CFG["weighting"]["max_weight_per_sector_in_satellites"] + 1e-12
    assert "d" not in out.index and notes


# ---------------------------------------------------------------- §8

def test_r16_market_filter():
    s = pd.Series([100] * 9 + [90.0], index=_months(10))
    assert timing.market_filter(s, CFG)["triggered"]
    assert not timing.market_filter(pd.Series([100] * 9 + [110.0], index=_months(10)), CFG)["triggered"]


def test_r17_stock_alert():
    assert timing.stock_alert(pd.Series([10] * 9 + [8.0], index=_months(10)), CFG) is True
    assert timing.stock_alert(pd.Series([10.0] * 5, index=_months(5)), CFG) is None


def test_r18_conditions_and_contrarian_exception():
    row = pd.Series({"score": 8, "eliminated": False, "price": 80.0, "max_price": 100.0, "discount": 0.2})
    assert timing.r18_conditions(row, above_ma10=False, r16_triggered=False, cfg=CFG)["buy"]   # décote 20 %
    row2 = row.copy(); row2["discount"] = 0.1
    assert not timing.r18_conditions(row2, False, False, CFG)["buy"]
    assert not timing.r18_conditions(row, True, True, CFG)["buy"]                              # R16
    row3 = row.copy(); row3["price"] = 101.0
    assert not timing.r18_conditions(row3, True, False, CFG)["c2_price"]                        # R13


def test_r19_four_weekly_tranches_on_business_days():
    t = timing.tranches(1000, pd.Timestamp("2026-11-02"), CFG)
    assert len(t) == 4 and sum(a for _, a in t) == pytest.approx(1000)
    assert all(d.weekday() < 5 for d, _ in t)
    assert (t[1][0] - t[0][0]).days == 7


# ---------------------------------------------------------------- §9

def test_r21_relative_band():
    tgt = {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3}
    assert not rebalancing.needs_rebalance({"a": 0.27, "b": 0.36, "c": 0.37}, tgt, CFG)
    assert rebalancing.needs_rebalance({"a": 0.26, "b": 0.37, "c": 0.37}, tgt, CFG)


def test_r22_trim():
    t = rebalancing.satellite_trims({"a": 0.031, "b": 0.06, "c": 0.02}, {"a": 0.02, "b": 0.05, "c": 0.02}, CFG)
    assert t["a"] == pytest.approx(0.011) and t["b"] == pytest.approx(0.01) and "c" not in t


def test_r23_cashflow_to_most_lagging_role():
    out = rebalancing.allocate_cashflow(100, {"a": 200, "b": 300, "c": 400}, {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3})
    assert out["a"] == pytest.approx(100) and out["c"] == 0


# ---------------------------------------------------------------- §10-11

def test_r24_failure_criterion():
    bad = pd.Series([0.002] * 60)
    good = pd.Series([0.008] * 60)
    assert risk.failure_criterion(bad, CFG)["triggered"]
    assert not risk.failure_criterion(good, CFG)["triggered"]
    assert not risk.failure_criterion(pd.Series([0.01] * 10), CFG)["available"]


def test_required_satellite_return():
    assert risk.required_satellite_return(0.10, 0.083, CFG) == pytest.approx((0.10 - 0.7 * 0.083) / 0.3)


def test_bootstrap_deterministic():
    x = pd.Series(np.random.default_rng(1).normal(0.007, 0.03, 600))
    small = dict(CFG, objective=dict(CFG["objective"], bootstrap=dict(CFG["objective"]["bootstrap"], n_sims=500)))
    assert risk.block_bootstrap(x, small) == risk.block_bootstrap(x, small)


@pytest.mark.parametrize("kw,needle", [
    ({"price": 110.0, "max_price": 100.0}, "prix maximal"),
    ({"weight_after": 0.06}, "5 %"),
    ({"net_debt_ebitda": 3.5}, "EBITDA"),
    ({"interest_cover": 4.0}, "couverture"),
    ({"rise_6m": 0.6, "score_recomputed": False}, "50 %"),
    ({"antifragile_holds_gold_and_bonds": True}, "R4"),
    ({"index_drop_today": -0.035}, "chaud"),
    ({"news_age_hours": 12}, "48 h"),
    ({"thesis_invalidated": True}, "thèse"),
    ({"short_horizon_money": True}, "2-3 ans"),
    ({"method_change_without_failure": True}, "R24"),
])
def test_pretrade_blocks(kw, needle):
    base = dict(symbol="X", side="BUY", weight_after=0.03, price=90.0, max_price=100.0)
    base.update(kw)
    o = risk.pretrade(risk.OrderCheck(**base), CFG)
    assert any(needle in b for b in o.blocks), o.blocks
    assert risk.pretrade(risk.OrderCheck(symbol="X", side="BUY", weight_after=0.03, price=90.0, max_price=100.0),
                         CFG).blocks == []


def test_journal_requires_fields(tmp_path):
    with pytest.raises(ValueError):
        risk.journal_write({"date": "2026-11-02"}, tmp_path / "j.jsonl")
    e = {"date": "2026-11-02", "symbol": "X", "amount_eur": 100, "rules": "R18", "thesis": "t", "invalidation": "i"}
    risk.journal_write(e, tmp_path / "j.jsonl")
    assert risk.journal_read(tmp_path / "j.jsonl") == [e]


# ---------------------------------------------------------------- R13 adoucie (2026-11-02)

def test_r13_relative_pe_median():
    from socle import relval
    idx = _months(60)
    r = pd.Series(np.linspace(30, 10, 60), index=idx)               # P/E en baisse : dernier point sous la médiane
    v = relval.relative_pe(r, 60, 36)
    assert v["ok"] and v["pe_now"] == pytest.approx(10) and v["pe_pct"] == 0
    assert not relval.relative_pe(r[::-1].set_axis(idx), 60, 36)["ok"]
    short = r.copy(); short.iloc[:30] = np.nan                       # 30 points < 36 : repli
    assert relval.relative_pe(short, 60, 36)["ok"] is None
    neg = r.copy(); neg.iloc[-1] = np.nan                            # BPA courant <= 0 : repli
    assert relval.relative_pe(neg, 60, 36)["ok"] is None


def test_r13_normalized_eps_for_cyclicals():
    from socle import relval
    eps = pd.Series(np.arange(1.0, 121.0), index=_months(120))
    n = relval.normalized_eps(eps, 8)
    assert n.iloc[:84].isna().all()
    assert n.iloc[-1] == pytest.approx(np.mean([120 - 12 * k for k in range(8)]))


def test_r18_uses_relative_valuation_and_fallback_half_weight():
    row = pd.Series({"score": 8, "eliminated": False, "price": 150.0, "max_price": 100.0, "discount": 0.0})
    assert timing.r18_conditions(row, True, False, CFG, val_ok=True)["buy"]          # au-dessus du prix max, P/E bas
    assert not timing.r18_conditions(row, True, False, CFG, val_ok=False)["c2_price"]
    fb = timing.r18_conditions(pd.concat([row.drop("price"), pd.Series({"price": 90.0})]), True, False, CFG, val_ok=None)
    assert fb["buy"] and fb["half_weight"]
    assert not timing.r18_conditions(row, True, False, CFG, val_ok=True)["half_weight"]


def test_pretrade_r13_relative():
    o = risk.pretrade(risk.OrderCheck(symbol="X", side="BUY", weight_after=0.03, price=150.0, max_price=100.0,
                                      valuation_ok=True), CFG)
    assert not any("R13" in b for b in o.blocks)
    o = risk.pretrade(risk.OrderCheck(symbol="X", side="BUY", weight_after=0.03, price=90.0, max_price=100.0,
                                      valuation_ok=False), CFG)
    assert any("médiane" in b for b in o.blocks)


# ---------------------------------------------------------------- mode A (§4.1)

def test_mode_a_instruments_and_currencies():
    inst = roles.mode_a_instruments(CFG)
    assert {"cash", "gold", "bonds", "growth_world", "growth_energy"} <= set(inst)
    assert all(i["currency"] == "EUR" for i in inst.values())                 # UCITS cotés en EUR : pas de change
    assert roles.mode_a_currencies(CFG, history=True)[inst["gold"]["symbol"]] == "USD"   # historique : GLD


def test_r15_name_cap_skips_diversified_funds():
    o = risk.pretrade(risk.OrderCheck(symbol="XEON", side="BUY", weight_after=0.40, is_satellite=False,
                                      diversified_fund=True), CFG)
    assert not any("R15" in b for b in o.blocks)
    o = risk.pretrade(risk.OrderCheck(symbol="X", side="BUY", weight_after=0.40, is_satellite=False), CFG)
    assert any("R15" in b for b in o.blocks)


# ---------------------------------------------------------------- Monte Carlo

def test_montecarlo_bootstrap_and_metrics():
    from socle import montecarlo
    rng = np.random.default_rng(0)
    X = np.array([0.01, -0.02, 0.03, 0.0])
    p = montecarlo.stationary_bootstrap(X, 24, 500, 6, rng)
    assert p.shape == (500, 24) and set(np.unique(p)) <= set(X)        # mois réels seulement
    m = montecarlo.metrics(np.full((10, 12), 0.01), [6, 12])
    assert m["12"]["median"] == pytest.approx(1.01 ** 12 - 1) and m["12"]["p_loss"] == 0
    assert m["12"]["mdd_median"] == 0


def test_montecarlo_recentre_keeps_deviations():
    from socle import montecarlo
    R = pd.DataFrame({"A": [0.1, -0.1, 0.3], "B": [0.0, 0.0, 0.0]})
    out = montecarlo.recentre(R, {"A": 0.01})
    assert out["A"].mean() == pytest.approx(0.01) and out["A"].std() == pytest.approx(R["A"].std())
    assert (out["B"] == 0).all()


def test_montecarlo_gbm_parameter_uncertainty_widens_tails():
    from socle import montecarlo
    rng = np.random.default_rng(1)
    hist = rng.normal(0.005, 0.03, 60)
    p = montecarlo.gbm_paths(hist, 12, 20000, np.random.default_rng(2))
    w = np.prod(1 + p, axis=1)
    assert np.std(np.log(w)) > 0.03 * np.sqrt(12) * 0.95               # au moins la vol sans incertitude


# ---------------------------------------------------------------- bêta et backtest §12

def test_beta_stats_and_zero_for_cash():
    from socle import beta
    rng = np.random.default_rng(3)
    m = pd.Series(rng.normal(0.008, 0.04, 120), index=_months(120))
    s = beta.stats(0.5 * m + 0.001, m)
    assert s["beta"] == pytest.approx(0.5) and s["corr"] == pytest.approx(1.0)
    assert beta.stats(pd.Series(0.001, index=m.index) + 1e-9 * rng.normal(size=120), m)["beta"] == pytest.approx(0, abs=1e-6)


def test_backtest_base_weights_r4_mode_a():
    from socle import backtest
    wg, wb = (backtest.base_weights(x, CFG) for x in (-1, 1))
    s = backtest.base_weights(1, CFG, static=True)
    for w in (wg, wb, s):
        assert w.sum() == pytest.approx(1.0)
    b = CFG["architecture"]["base"]
    assert wg["gold"] == pytest.approx(b["antifragile_gold"]) and wg["bonds"] == 0  # S_monnaie −1 : or
    assert wb["bonds"] == pytest.approx(b["antifragile_bonds"]) and wb["gold"] == 0  # +1 : obligations, jamais les deux
    assert wg["mmf"] + wg["buffer"] == pytest.approx(1 - b["growth"] - b["antifragile_gold"])  # cash = le reste
    assert wg["energy"] == pytest.approx(0.2 * (wg["world"] + wg["energy"]))          # R3
    assert wg["buffer"] == CFG["roles_mode_A"]["cash_buffer"]
    assert s["gold"] == pytest.approx(b["antifragile_gold"] / 2) and s["bonds"] == pytest.approx(b["antifragile_bonds"] / 2)


def test_backtest_point_in_time_switch_applies_next_month():
    """Décision prise fin M (cible M) : le rendement de M+1 se fait avec les poids décidés fin M."""
    from socle import backtest
    idx = _months(4, "2020-01")
    cfg = {**CFG, "costs": {"commission_and_spread_per_trade": 0.0, "tax_rate_cto_gains": 0.0}}
    T = pd.DataFrame([backtest.base_weights(-1, CFG), backtest.base_weights(-1, CFG),
                      backtest.base_weights(1, CFG), backtest.base_weights(1, CFG)], index=idx)
    R = pd.DataFrame(0.0, index=idx[1:], columns=backtest.SLEEVES)
    R.loc[idx[2], "gold"] = 0.10            # mois 3 : or +10 % ; la bascule vers les obligations est décidée fin mois 3
    R.loc[idx[3], "gold"] = -0.50           # mois 4 : l'or s'effondre, mais on n'en détient plus
    sw = pd.Series([False, False, True, False], index=idx)
    out = backtest.simulate(T, R, cfg, 0.2, False, sw)
    v = out["value"]
    assert v[idx[2]] == pytest.approx(1 + T.iloc[0]["gold"] * 0.10)
    assert v[idx[3]] == pytest.approx(v[idx[2]])
    assert [e["reason"] for e in out["events"]] == ["régime"]


def test_backtest_tax_on_realized_gains_only():
    from socle import backtest
    idx = _months(3, "2021-11")
    cfg = {**CFG, "costs": {"commission_and_spread_per_trade": 0.0, "tax_rate_cto_gains": 0.30}}
    w = backtest.base_weights(-1, CFG)
    T = pd.DataFrame([w, w, w], index=idx)
    R = pd.DataFrame(0.0, index=idx[1:], columns=backtest.SLEEVES)
    R.loc[idx[1], "world"] = 0.10           # sous la bande : aucune vente, aucun impôt
    out = backtest.simulate(T, R, cfg, 0.2, True)
    assert out["taxes"] == 0 and out["final_liquidation"] < out["value"].iloc[-1]


def test_backtest_growth_share_variant():
    from socle import backtest
    w = backtest.base_weights(-1, CFG, growth=0.5)
    assert w.sum() == pytest.approx(1.0) and w["world"] + w["energy"] == pytest.approx(0.5)
    assert w["gold"] == pytest.approx(0.25) and w["mmf"] + w["buffer"] == pytest.approx(0.25)


def test_base_split_gold_25_bonds_30():
    """Décision 2026-11-02 : croissance 40 %, or 25 % (cash 35 %), obligations 30 % (cash 30 %)."""
    from socle import roles
    assert roles.base_split(CFG, "gold") == pytest.approx((0.40, 0.35, 0.25))
    assert roles.base_split(CFG, "bonds") == pytest.approx((0.40, 0.30, 0.30))
    t = roles.base_targets(CFG, "gold", "boom_inflation")
    assert sum(t.values()) == pytest.approx(CFG["architecture"]["base_weight"])
