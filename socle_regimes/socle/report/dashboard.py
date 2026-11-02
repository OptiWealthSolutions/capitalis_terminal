"""Tableau de bord HTML autonome : répartition des 4 scénarios, géographie, devises, VaR / stress, ordres par compte,
données consultables (régime, screening, panier croissance, or, Gave) et règles.

Aucune dépendance externe ; clair / sombre ; tables triables et filtrables. Fichier personnel (licence LSE : ne pas
publier).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .. import backtest, beta, data, montecarlo, risk, roles as roles_mod
from . import achats
from ..config import load

QUADS = ["boom_deflation", "boom_inflation", "bust_deflation", "bust_inflation"]
QUAD = {"boom_deflation": ("Boom déflationniste", "S_énergie +1 · S_monnaie +1"),
        "boom_inflation": ("Boom inflationniste", "S_énergie +1 · S_monnaie −1"),
        "bust_deflation": ("Bust déflationniste", "S_énergie −1 · S_monnaie +1"),
        "bust_inflation": ("Bust inflationniste", "S_énergie −1 · S_monnaie −1")}
POCKET = {"qualite_croissance": "qualité-croissance", "actifs_reels": "actifs réels", "defense": "défense",
          "defensif": "défensif"}
ROLES = [("croissance_energie", "Énergie (R3)", "energy"), ("croissance_monde", "Croissance monde", "growth"),
         ("antifragile_or", "Or : redevances + minières", "gold"),
         ("obligations_gave", "Obligations : panier Gave", "gave"),
         ("obligations_etat", "Obligations d'État 7-10 ans (ETF)", "gave"), ("satellite", "Satellites", "sat"),
         ("cash_monetaire", "Fonds monétaire EUR (ETF)", "cash"), ("cash", "Cash", "cash")]
ROLE_A = {"antifragile_or": "Or physique (ETC)", "croissance_monde": "Croissance monde",
          "croissance_energie": "Énergie (R3)"}
GEO_A = {"growth_world": "Monde (ETF)", "growth_energy": "Monde (ETF énergie)", "cash": "Zone euro (monétaire)",
         "gold": "Or physique", "bonds": "Zone euro (obligations d'État)"}


def _inst_meta(cfg: dict) -> dict[str, dict]:
    """Nom et zone des ETF / ETC du mode A (config.yaml)."""
    out = {}
    for role, lst in cfg["roles_mode_A"]["instruments"].items():
        for i in lst:
            out[str(i["symbol"])] = {"name": i["name"], "geo": GEO_A.get(role, "n/d")}
    return out
COUNTRY_FR = {"United States": "États-Unis", "Canada": "Canada", "United Kingdom": "Royaume-Uni", "Japan": "Japon",
              "Germany": "Allemagne", "France": "France", "Netherlands": "Pays-Bas", "Switzerland": "Suisse",
              "Sweden": "Suède", "Denmark": "Danemark", "Norway": "Norvège", "Finland": "Finlande", "Italy": "Italie",
              "Spain": "Espagne", "Belgium": "Belgique", "Ireland": "Irlande", "Austria": "Autriche",
              "Portugal": "Portugal", "South Africa": "Afrique du Sud", "Australia": "Australie"}
EL = {"el_net_debt_ebitda": "dette", "el_interest_cover": "couverture", "el_fcf_negative": "FCF",
      "el_dilution": "dilution", "el_unverifiable": "invérifiable"}


def _f(x, nd=4):
    """Nombre JSON sûr (NaN / inf -> None)."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if math.isfinite(v) else None


def _scenario(q: str, o: dict, u: pd.DataFrame, cfg: dict) -> dict:
    scr = o["screen"]
    acc = o["accounts"]
    orders = o["orders"]
    roles = []
    for key, label, tok in ROLES:
        if key == "cash":
            cb = o["cash_breakdown"]
            items = [{"t": "Cash", "n": lab, "w": _f(w), "acc": {a: _f(w * c, 2) for a, c in acc.items()},
                      "country": "Cash (EUR)", "ccy": "EUR"}
                     for lab, w in (("Rôle robuste de la base", cb["base_cash"]),
                                    ("Or non investi (1 − k)", cb["or_non_investi (1-k)"]),
                                    ("Moitié cash du rôle obligations", cb.get("obligations_cash", 0.0)),
                                    ("Satellites non investis", cb["satellites_non_investis"]),
                                    ("Tampon en compte (frais, change)", cb.get("tampon", 0.0))) if w > 1e-6]
        else:
            sel = orders[(orders["block"] == "satellite") if key == "satellite" else
                         ((orders["block"] == "base") & (orders["role"] == key))].sort_values("weight", ascending=False)
            items = []
            meta = _inst_meta(cfg)
            for x in sel.itertuples():
                row = scr.loc[x.symbol] if x.symbol in scr.index else None
                ui = u.loc[x.symbol] if x.symbol in u.index else None
                im = meta.get(x.symbol)
                items.append({
                    "t": x.symbol, "n": im["name"] if im else (str(ui["longName"]) if ui is not None else x.symbol),
                    "w": _f(x.weight, 5), "acc": {a: _f(v, 2) for a, v in x.per_account_eur.items()},
                    "country": im["geo"] if im else (COUNTRY_FR.get(ui["country"], ui["country"]) if ui is not None else "n/d"),
                    "ccy": x.currency, "sector": None if ui is None else ui["sector"],
                    "price": _f(x.price), "pdate": None if x.price_date is None or pd.isna(x.price_date) else f"{x.price_date:%Y-%m-%d}",
                    "maxp": None if row is None else _f(row.get("max_price")),
                    "score": None if row is None else _f(row.get("score"), 0),
                    "src": None if row is None else row.get("fund_source"), "rules": x.rules})
        if not items:
            continue
        if key == "satellite":
            label = f"Satellites : poche {POCKET.get(o['pocket']['name'], o['pocket']['name'])}"
        elif o.get("mode") == "A" and key in ROLE_A:
            label = ROLE_A[key]
        roles.append({"key": key, "label": label, "tok": tok, "items": items,
                      "w": _f(sum(i["w"] or 0 for i in items), 5)})
    allitems = [i for r in roles for i in r["items"]]
    geo, ccy = {}, {}
    for i in allitems:
        geo[i["country"]] = geo.get(i["country"], 0) + (i["w"] or 0)
        ccy[i["ccy"]] = ccy.get(i["ccy"], 0) + (i["w"] or 0)
    cur = u["currency"].to_dict()
    cur.update(roles_mod.mode_a_currencies(cfg, history=True))
    rk = risk.target_risk(o["lines"], cur, o["month"], sum(acc.values()), cfg)
    pc = o["pocket_candidates"]
    cands = []
    for t, x in pc.head(15).iterrows():
        why = [lab for k, lab in (("c1_score", "score"), ("c2_price", "valorisation R13"), ("c3_trend_or_discount", "tendance"),
                                  ("c4_market", "R16")) if not x.get(k, True)]
        cands.append({"t": t, "n": x["longName"], "country": COUNTRY_FR.get(x.get("country"), x.get("country")),
                      "sector": x["sector_key"], "cat": x["category"], "score": _f(x["score"], 0),
                      "price": _f(x["price"]), "maxp": _f(x["max_price"]), "disc": _f(x["discount"]),
                      "mom": _f(x.get("momentum_12_1")), "comp": _f(x.get("composite")),
                      "buy": bool(x.get("buy")), "why": ", ".join(why), "src": x.get("fund_source"),
                      "pe_now": _f(x.get("pe_now"), 1), "pe_med": _f(x.get("pe_med"), 1), "pe_pct": _f(x.get("pe_pct")),
                      "vm": x.get("val_method") if isinstance(x.get("val_method"), str) else None,
                      "half": bool(x.get("half_weight")) if pd.notna(x.get("half_weight")) else False})
    return {"q": q, "title": QUAD[q][0], "signals": QUAD[q][1], "roles": roles,
            "invested": _f(1 - o["cash_weight"]), "cash": _f(o["cash_weight"]),
            "geo": sorted(([k, _f(v)] for k, v in geo.items()), key=lambda z: -z[1]),
            "ccy": sorted(([k, _f(v)] for k, v in ccy.items()), key=lambda z: -z[1]),
            "risk": {k: (v if k in ("stress", "series") else (_f(v) if isinstance(v, float) else v)) for k, v in rk.items()},
            "pocket": POCKET.get(o["pocket"]["name"], o["pocket"]["name"]), "cands": cands,
            "notes": [n for n in o["notes"] if not n.startswith("Signal")]}


def _screen_rows(scr: pd.DataFrame) -> list[dict]:
    s = scr[scr["score"].notna()].copy()
    rows = []
    for t, x in s.iterrows():
        flags = [lab for c, lab in EL.items() if bool(x.get(c))]
        rows.append({"t": t, "n": x["longName"], "country": COUNTRY_FR.get(x["country"], x["country"]),
                     "sector": x["sector_key"], "cat": x.get("category"), "score": _f(x["score"], 0),
                     "elim": ", ".join(flags), "price": _f(x.get("price")), "ccy": x.get("currency"),
                     "maxp": _f(x.get("max_price")), "disc": _f(x.get("discount")), "pe": _f(x.get("pe"), 1),
                     "evebit": _f(x.get("ev_ebit"), 1), "nde": _f(x.get("net_debt_ebitda"), 2),
                     "ic": _f(x.get("interest_cover"), 1), "roce": _f(x.get("roce_used")),
                     "epsg": _f(x.get("eps_cagr_5y")), "src": "SEC" if x["fund_source"] == "SEC point-in-time" else "LSE 1-2 ans",
                     "mcap": _f(x.get("mcap_eur", np.nan) / 1e9, 1)})
    return rows


def _rules(o: dict) -> list[dict]:
    r = o["regime"]
    sat = o["lines"][o["lines"]["block"] == "satellite"]
    gr = o["gold_role"]
    n_el = int(gr["eligibility"]["eligible"].sum()) if gr else 0
    return [
        {"id": "R1-R2", "grp": "Architecture", "txt": "Base ≥ 60 % (70 % retenu) ; satellites ≤ 40 % (30 % retenu).", "st": "ok"},
        {"id": "R3", "grp": "Architecture", "txt": "Au moins 20 % du rôle croissance en producteurs d'énergie.", "st": "ok"},
        {"id": "R4", "grp": "Régime", "txt": "Antifragile = or si S_monnaie = −1, obligations si +1 (mode B : 50 % cash + 50 % panier Gave).",
         "st": f"actif : {'or' if o['antifragile'] == 'gold' else 'obligations'}"},
        {"id": "R5", "grp": "Régime", "txt": "Bascule exécutée à la fin du mois du signal, sans attendre de rééquilibrage.", "st": "info"},
        {"id": "R6", "grp": "Régime", "txt": "Le quadrant choisit la poche satellite active.", "st": f"poche {POCKET.get(o['pocket']['name'])}"},
        {"id": "R7-R8", "grp": "Rôles", "txt": "Or : corrélation à l'or ≥ 0,6 et bêta ≤ 0,7 sur 36 mois ; ≥ 3 noms par sous-panier.",
         "st": f"{n_el} titres éligibles" if gr else "inactif"},
        {"id": "R9", "grp": "Rôles", "txt": "Bust déflationniste : rôle obligations 100 % cash.", "st": "info"},
        {"id": "R10", "grp": "Rôles", "txt": "Poche devenue inactive vendue en 4 tranches hebdomadaires.", "st": "non codé"},
        {"id": "R11-R12", "grp": "Sélection", "txt": "Entrée si score ≥ 7/10 sans éliminatoire ; sortie si score < 5 ou thèse invalidée.", "st": "ok"},
        {"id": "R13", "grp": "Sélection", "txt": "Satellites seulement (base sans filtre de valorisation, 2026-11-02) : P/E au plus égal à sa médiane 5 ans (P/E normalisé 8 ans pour les cycliques). Sans historique : prix maximal (min. PEG, EV/EBIT, FCF) et demi-poids.", "st": "adoucie"},
        {"id": "R14", "grp": "Sélection", "txt": "1 ou 2 meilleurs composites par secteur.", "st": "ok"},
        {"id": "R15", "grp": "Pondération", "txt": "5 % du total par entreprise (base comprise), 10 % du total par secteur, plancher 1 %.", "st": "ok"},
        {"id": "R16", "grp": "Timing", "txt": "ACWI sous sa moyenne 10 mois : aucun nouvel achat satellite.",
         "st": "déclenché" if o["r16"]["triggered"] else f"non déclenché ({o['r16']['close']:.2f} > {o['r16']['ma']:.2f})"},
        {"id": "R17", "grp": "Timing", "txt": "Ligne satellite sous sa moyenne 10 mois : alerte, pas de renforcement, revue.", "st": "veille"},
        {"id": "R18", "grp": "Timing", "txt": "Achat si : score ≥ 7, cours ≤ prix max, tendance OK ou décote ≥ 20 %, R16 non déclenché.",
         "st": f"{len(sat)} achat(s)"},
        {"id": "R19", "grp": "Timing", "txt": "Satellites en 4 tranches hebdomadaires ; base en une fois (décision du 2026-11-02).", "st": "ok"},
        {"id": "R20", "grp": "Suivi", "txt": "Thèse écrite à 18 mois (journal/theses.yaml) avant le premier achat.", "st": "à écrire"},
        {"id": "R21", "grp": "Rééquilibrage", "txt": "Base : contrôle mensuel, rééquilibrage si un rôle sort de ±20 % de sa cible.", "st": "veille"},
        {"id": "R22", "grp": "Rééquilibrage", "txt": "Satellite allégé au-delà de 1,5 × sa cible ou 5 % du total.", "st": "veille"},
        {"id": "R23", "grp": "Rééquilibrage", "txt": "Apports, dividendes et ventes vont d'abord au rôle le plus en retard.", "st": "info"},
        {"id": "R24", "grp": "Objectif", "txt": "CAGR glissant 5 ans < 4,5 % : la méthode est remise en cause.", "st": "pas d'historique"},
        {"id": "§11", "grp": "Garde-fous", "txt": "Pas d'ordre 48 h après une séance ≤ −3 % ; jamais au-dessus du prix max ; aucun ordre automatique.", "st": "veille"},
    ]


def _entry_costs(ach: dict | None) -> dict[str, float]:
    """Frais d'entrée du jour par compte (hors tranches satellites conditionnelles), onglet Achats."""
    if not ach:
        return {}
    return {a: float(d["sum"]["cost"]) for a, d in ach["accounts"].items() if a != "TOTAL"}


def build(cur: dict, scen: dict[str, dict], path: Path, alt: tuple[dict, dict[str, dict]] | None = None) -> Path:
    """`alt` : (décision, scénarios) dans l'autre mode (A / B), affichés via le sélecteur de mode."""
    cfg = load()
    u = data.universe().drop_duplicates("symbol").set_index("symbol")
    r = cur["regime"]
    v = r.values
    hist = cur["regime_history"]
    payload = {
        "meta": {"date": f"{cur['date']:%Y-%m-%d}", "month": str(cur["month"]), "current": cur["quadrant"],
                 "accounts": cur["accounts"], "total": sum(cur["accounts"].values()),
                 "overrides": {"IBKR_risk": "3 minières d'or seulement (les plus corrélées à l'or), même montant total"},
                 "envelope": "compte-titres IBKR (CTO)", "base_entry": "base en une fois ; satellites en 4 tranches"},
        "regime": {"rows": [["S&P 500 / WTI (énergie)", _f(v["energie"]), _f(v["energie_ma"]), _f(v["energie_gap"]), r.s_energie],
                            ["TR 10 ans / or (monnaie)", _f(v["monnaie"], 6), _f(v["monnaie_ma"], 6), _f(v["monnaie_gap"]), r.s_monnaie],
                            ["S&P 500 / or (contrôle)", _f(v["controle"]), _f(v["controle_ma"]), _f(v["controle_gap"]),
                             -1 if r.control_alert else 1]],
                   "label": r.label, "wti_threshold": _f(cur["wti_threshold"], 2),
                   "gold_threshold": _f(v["monnaie"] * cur["macro_gold"] / v["monnaie_ma"], 2),
                   "wti_source": cur["macro_info"]["wti"]["source"], "control": cur["regime_control"].label,
                   "history": [[str(i), QUAD.get(x["quadrant"], (x["quadrant"],))[0] if "quadrant" in x else "",
                                int(x["s_energie"]), int(x["s_monnaie"])] for i, x in hist.iterrows()]},
        "scenarios": [_scenario(q, scen[q], u, cfg) for q in QUADS],
        "screen": _screen_rows(cur["screen"]),
        "growth": [{k: (_f(x) if isinstance(x, float) else x) for k, x in rr.items()}
                   for rr in cur["growth_basket"]["review"].to_dict("records")],
        "gold": [] if cur["gold_role"] is None else [
            {"t": t, "bucket": "redevances" if x.bucket == "royalty_streaming" else "minières", "corr": _f(x.corr_gold),
             "beta": _f(x.beta_market), "vol": _f(x.vol), "ok": bool(x.eligible), "reason": x.reason or ""}
            for t, x in cur["gold_role"]["eligibility"].iterrows()],
        "gold_k": None if cur["gold_role"] is None else _f(cur["gold_role"]["k"]),
        "gave": [] if scen["boom_deflation"].get("bonds_defensives") is None else [
            {"t": t, "n": x.longName, "sector": x.sector, "beta": _f(x.beta), "vol": _f(x.vol), "cv": _f(x.corr_dvix),
             "chosen": bool(x.chosen)} for t, x in scen["boom_deflation"]["bonds_defensives"].query("eligible").head(25).iterrows()],
        "rules": _rules(cur),
    }
    qt = achats.latest_quotes()
    payload["achats"] = None if qt is None else achats.compute(cur, u, qt)
    payload["meta"]["mode"] = cur.get("mode", "B")
    payload["modes"] = {payload["meta"]["mode"]: {"scenarios": payload["scenarios"], "achats": payload["achats"],
                                                  "mc": montecarlo.run(cur, cfg, _entry_costs(payload["achats"])),
                                                  "beta": beta.run(cur, cfg)}}
    if alt is not None:
        ca, sa = alt
        ach = None if qt is None else achats.compute(ca, u, qt)
        payload["modes"][ca["mode"]] = {"scenarios": [_scenario(q, sa[q], u, cfg) for q in QUADS], "achats": ach,
                                        "mc": montecarlo.run(ca, cfg, _entry_costs(ach)), "beta": beta.run(ca, cfg)}
    payload["backtest"] = backtest.run(cfg, cur["month"])
    if "quadrant" not in hist.columns:
        from ..regime import quadrant
        payload["regime"]["history"] = [[str(i), QUAD[quadrant(int(x["s_energie"]), int(x["s_monnaie"]))[0]][0],
                                         int(x["s_energie"]), int(x["s_monnaie"])] for i, x in hist.iterrows()]
    tpl = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    path.write_text(tpl.replace("__DATA__", json.dumps(payload, ensure_ascii=False, default=str)), encoding="utf-8")
    return path
