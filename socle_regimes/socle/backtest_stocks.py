"""Variante du backtest (§12) : rôle croissance en panier d'actions au lieu de l'indice, base 40/30/30.

- « règle rejouée » : chaque fin décembre 2014-2025, `roles.growth_basket` sur l'univers d'aujourd'hui (sociétés
  encore cotées : biais du survivant) avec capitalisations ramenées à la date (capitalisation du jour × cours à la
  date / cours du jour, nombre d'actions supposé constant), fondamentaux SEC point-in-time ; une société sans
  fondamentaux publiés à la date n'est pas admise (hors US avant le premier exercice LSE déposé). Panier tenu un an,
  parts égales rééquilibrées chaque mois dans chaque poche.
- « panier du jour » : les titres choisis le 2026-11-02 tenus depuis 2015 (biais rétrospectif complet).
Rendements EUR : rendement total pour les US, cours seuls hors US.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import backtest, data, regime, risk, roles, screening
from .config import ROOT


def pit_universe(asof: pd.Timestamp, today: pd.Timestamp, cfg: dict) -> pd.DataFrame:
    u = screening.universe(cfg, grid=False).copy()
    ratio = {}
    for t in u.index:
        a, b = data.last_price(t, asof), data.last_price(t, today)
        if a and b and (asof - a[1]).days < 10 and b[0] > 0:
            ratio[t] = a[0] / b[0]
    u = u.loc[list(ratio)]
    u["mcap_eur"] = u["mcap_eur"] * pd.Series(ratio)
    return u


def basket_at(asof: pd.Timestamp, today: pd.Timestamp, cfg: dict) -> dict:
    """Panier à la date. Panel SEC depuis fin 2013 : avant 5 ans d'historique, la grille ne peut pas atteindre le
    score minimal ; règle allégée = éliminatoires de bilan calculables seulement (score et « invérifiable » ignorés)."""
    scr = screening.screen(asof, cfg)
    scr.loc[scr["fund_source"] == "aucun fondamental exploitable", "base_check_1y"] = False   # pas de bilan à la date
    first = data.sec_panel().index.get_level_values("date").min()
    light = asof < first + pd.DateOffset(years=cfg["screening"]["universe"]["history_years_required"])
    if light:
        sec = scr["fund_source"] == "SEC point-in-time"
        scr.loc[sec, "score"] = scr.loc[sec, "score"].fillna(0).clip(lower=cfg["roles_mode_B"]["growth"]["min_score"])
        scr.loc[sec, "el_unverifiable"] = False
    b = roles.growth_basket(asof, cfg, scr, u=pit_universe(asof, today, cfg))
    return {"world": b["world"], "energy": b["energy"], "light": bool(light)}


def monthly_eur(symbols: list[str], end: pd.Period) -> pd.DataFrame:
    fx = risk.fx_month_end()
    eu = data.ibkr_monthly("EURUSD")
    fx = pd.concat([pd.DataFrame({"USD": 1 / eu[eu.index < fx.index[0]]}), fx]).sort_index()
    cur = data.universe().drop_duplicates("symbol").set_index("symbol")["currency"].to_dict()
    out = {}
    for s in symbols:
        d = data.daily_prices(s, "tr", proxy=False)
        if d is None:
            continue
        m = d.groupby(data._per(d.index)).last()
        c = str(cur.get(s, "USD")).replace("GBp", "GBP")
        if c not in fx:
            continue
        out[s] = (m * fx[c].reindex(m.index)).pct_change(fill_method=None)
    return pd.DataFrame(out).loc[:end]


def run(cfg: dict, end: pd.Period, today: pd.Timestamp, plan_lines: pd.DataFrame) -> dict:
    start = pd.Period(cfg["backtest"]["start"], "M") - 1
    R, _ = backtest.sleeve_returns(start, end)
    hist = regime.history(backtest.macro_long(), cfg["regime"]["ma_window_months"]).loc[start:R.index[-1]]
    sm = hist["s_monnaie"].astype(int)
    anti = sm.map(lambda s: "gold" if s < 0 else "bonds")
    sw = anti.ne(anti.shift(1))
    sw.iloc[0] = False
    T = pd.DataFrame({m: backtest.base_weights(x, cfg) for m, x in sm.items()}).T
    band = cfg["rebalancing"]["base_band_relative"]
    baskets = {}
    for y in range(R.index[0].year, R.index[-1].year + 1):
        baskets[y] = basket_at(pd.Timestamp(f"{y - 1}-12-31"), today, cfg)
    syms = sorted({s for b in baskets.values() for k in ("world", "energy") for s in b[k]} | set(plan_lines["symbol"]))
    M = monthly_eur(syms, end).reindex(R.index)
    rule = R.copy()
    for k in ("world", "energy"):
        rule[k] = [M.loc[m, [s for s in baskets[m.year][k] if s in M]].mean() for m in R.index]
    now = R.copy()
    for k, role in (("world", "croissance_monde"), ("energy", "croissance_energie")):
        names = [s for s in plan_lines.loc[plan_lines["role"] == role, "symbol"] if s in M]
        now[k] = M[names].mean(axis=1)
    rule = rule.fillna(R)
    now = now.fillna(R)
    bench, rf = R["world"], R["mmf"]
    out = {"baskets": {y: b for y, b in baskets.items()}, "variants": {}}
    for name, X in (("indice", R), ("regle_rejouee", rule), ("panier_du_jour", now)):
        net = backtest.simulate(T, X, cfg, band, True, sw)
        gross = backtest.simulate(T, X, cfg, band, False, sw)
        mm = backtest.metrics(net["value"], bench, rf)
        mm["cagr_pre_tax"] = backtest.metrics(gross["value"], bench, rf)["cagr"]
        mm["vol_pre_tax"] = backtest.metrics(gross["value"], bench, rf)["vol"]
        mm["sharpe_pre_tax"] = backtest.metrics(gross["value"], bench, rf)["sharpe"]
        mm["world_cagr"] = float((1 + X["world"]).prod() ** (12 / len(X)) - 1)
        mm["energy_cagr"] = float((1 + X["energy"]).prod() ** (12 / len(X)) - 1)
        mm["taxes"] = net["taxes"]
        mm["final_liquidation"] = net["final_liquidation"]
        out["variants"][name] = {"metrics": mm, "series": net["value"],
                                 "annual": {y: float(net["value"][net["value"].index.year == y].iloc[-1] /
                                                     (net["value"][net["value"].index.year < y].iloc[-1] if (net["value"].index.year < y).any() else 1) - 1)
                                            for y in sorted(set(R.index.year))}}
    return out
