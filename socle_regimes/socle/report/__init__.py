"""Rapport mensuel (§13) : markdown + CSV dans socle_regimes/reports/AAAA-MM/."""

from __future__ import annotations

import json

import pandas as pd

from ..config import ROOT

QUAD_FR = {"boom_deflation": "Boom déflationniste", "boom_inflation": "Boom inflationniste",
           "bust_deflation": "Bust déflationniste", "bust_inflation": "Bust inflationniste"}


def _pct(x, d=1):
    return "n/d" if x is None or pd.isna(x) else f"{100 * x:.{d}f} %"


def _eur(x):
    return "n/d" if x is None or pd.isna(x) else f"{x:,.0f} €".replace(",", " ")


def render(o: dict, scenario: dict | None = None) -> str:
    r, c = o["regime"], o["regime_control"]
    v = r.values
    L = [f"# Socle & Régimes — rapport du {o['date']:%Y-%m-%d}",
         f"Décision prise avec les clôtures de fin {o['month']} (§3.1). Outil de décision : aucun ordre n'est envoyé (§0.1).", ""]
    L += ["## 1. Régime (§3)", "",
          "| Ratio | Valeur | MM 84 mois | Écart | Signal |", "|---|---|---|---|---|",
          f"| S&P 500 / WTI (énergie) | {v['energie']:.3f} | {v['energie_ma']:.3f} | {_pct(v['energie_gap'])} | {r.s_energie:+d} |",
          f"| TR 10 ans / or (monnaie) | {v['monnaie']:.5f} | {v['monnaie_ma']:.5f} | {_pct(v['monnaie_gap'])} | {r.s_monnaie:+d} |",
          f"| S&P 500 / or (contrôle) | {v['controle']:.3f} | {v['controle_ma']:.3f} | {_pct(v['controle_gap'])} | "
          f"{'alerte' if r.control_alert else 'ok'} |", "",
          f"**Quadrant : {r.label} (score {r.score:+d})**" + (f" — changement depuis {QUAD_FR.get(r.previous)}" if r.changed else ""),
          f"- R4 antifragile : **{'or' if r.antifragile == 'gold' else 'obligations'}** (S_monnaie = {r.s_monnaie:+d}).",
          f"- Seuil de bascule S_energie : WTI fin de mois = {o['wti_threshold']:.1f} $ ; au-dessus -> −1.",
          f"- WTI fin {o['month']} : {o['macro_info']['wti']['source']}.",
          f"- Contrôle sur moyennes mensuelles (séries research/, dernier mois {c.month}) : {c.label}.", ""]
    for n in o["notes"]:
        if n.startswith("Signal"):
            L.append(f"- **{n}**")
    L += ["", "## 2. Base (§2, §4.2 mode B)", "", "| Rôle | Cible (% total) |", "|---|---|"]
    for k, w in o["base_targets"].items():
        L.append(f"| {k} | {_pct(w)} |")
    g = o["gold_role"]
    if g:
        el = g["eligibility"]
        L += ["", f"Rôle or : k = min(1, vol36(or) / vol36(panier)) = **{g['k']:.2f}** ; actions or = "
              f"{_pct(o['base_targets']['antifragile_gold'] * g['equity_share'])} du total, reste en cash.", "",
              "| Titre | Sous-panier | Corr. or 36 m | Bêta marché 36 m | Vol. | R7 |", "|---|---|---|---|---|---|"]
        for t, e in el.iterrows():
            L.append(f"| {t} | {e.bucket} | {e.corr_gold:.2f} | {e.beta_market:.2f} | {_pct(e.vol, 0)} | "
                     f"{'oui' if e.eligible else 'non : ' + e.reason} |")
        for n in g["notes"]:
            L.append(f"- {n}")
    b = o["growth_basket"]
    g = o["cfg"]["roles_mode_B"]["growth"]
    L += ["", f"Croissance (§4.2, panier de {len(b['world'])} + {len(b['energy'])} actions à poids égaux) : plus grandes "
          f"capitalisations sans éliminatoire réel, score ≥ {g['min_score']} si notées SEC, bilan du dernier exercice "
          f"vérifié sinon, banques exemptées, au plus {g['max_per_sector']} par secteur.", "",
          "| Panier | Titre | Société | Secteur | Capi. (Md€) | Score | DN/EBITDA | Source | Statut | Motif |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for x in b["review"].itertuples():
        L.append(f"| {x.bucket} | {x.symbol} | {x.longName} | {x.sector_key} | {x.mcap_eur / 1e9:,.0f} | "
                 f"{'' if pd.isna(x.score) else f'{x.score:.0f}'} | "
                 f"{'' if x.net_debt_ebitda is None or pd.isna(x.net_debt_ebitda) else f'{x.net_debt_ebitda:.2f}'} | "
                 f"{x.source} | {x.status} | {x.reason} |")
    gv = o.get("bonds_defensives")
    if gv is not None:
        L += ["", "Rôle obligations (R4, S_monnaie = +1) : 50 % cash + 50 % panier Gave (bêta 36 m ≤ 0,5, vol ≤ 22 %, "
              "corrélation la moins négative aux variations du VIX).", "",
              "| Titre | Société | Bêta | Vol. | Corr. ΔVIX |", "|---|---|---|---|---|"]
        for t, x in gv[gv["chosen"]].iterrows():
            L.append(f"| {t} | {x.longName} | {x.beta:.2f} | {_pct(x.vol, 0)} | {x.corr_dvix:+.2f} |")
    L += [""]
    L += ["Bande R21 : portefeuille vide, construction initiale (pas de contrôle de bande ce mois).", ""]

    L += ["## 3. Satellites (§4.3, §5-8)", "",
          f"Poche active (R6) : **{o['pocket']['name']}**, secteurs {', '.join(o['pocket']['sectors'])}.",
          f"R16 : ACWI {o['r16']['close']:.2f} vs MM 10 mois {o['r16']['ma']:.2f} -> "
          f"{'déclenchée, aucun achat' if o['r16']['triggered'] else 'non déclenchée'}.", ""]
    L += _candidates_table(o["pocket_candidates"])
    if not len(o["chosen"]):
        L += ["", "Aucun titre de la poche ne remplit R18 : la poche reste en cash ce mois (revue au prochain 1er jour ouvré)."]
    scr = o["screen"]
    us = scr[scr["score"].notna()]
    n_lse = int(us["fund_source"].eq("LSE 1-2 ans").sum())
    L += ["", f"Entonnoir : univers §5.1 {len(scr)} titres, dont {len(us)} notés ({len(us) - n_lse} SEC point-in-time, "
          f"{n_lse} LSE 1-2 ans) ; "
          f"{int((~us['eliminated'].astype(bool)).sum())} sans éliminatoire ; {int(us['r11_entry_ok'].astype(bool).sum())} "
          f"avec score ≥ 7 (R11) ; {int((us['r11_entry_ok'].astype(bool) & us['r13_price_ok'].astype(bool)).sum())} sous leur prix maximal (R13)."]
    if scenario:
        L += ["", f"### Scénario : si S_energie = +1 (WTI fin de mois < {o['wti_threshold']:.1f} $) -> poche "
              f"{scenario['pocket']['name']}", ""]
        L += _candidates_table(scenario["pocket_candidates"], only_buy=False)
        if len(scenario["satellite_weights"]):
            L += ["", "Poids satellites du scénario (" + scenario.get("weight_method", "") + ") : " +
                  ", ".join(f"{t} {_pct(w)}" for t, w in scenario["satellite_weights"].items())]

    L += ["", "## 4. Ordres proposés (montants consolidés)", "",
          f"Capital : {_eur(sum(o['accounts'].values()))} ({', '.join(f'{k} {_eur(c)}' for k, c in o['accounts'].items())}). "
          "Prix : dernière clôture locale ; passer des ordres à cours limité proches du cours en séance.", "",
          "| Bloc | Rôle | Titre | Poids | Montant | Cours | Date cours | Qté (fract.) | Règles | Garde-fous |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for _, x in o["orders"].iterrows():
        L.append(f"| {x.block} | {x.role} | {x.symbol} | {_pct(x.weight, 2)} | {_eur(x.amount_eur)} | {x.price:.2f} {x.currency} | "
                 f"{'n/d' if pd.isna(x.price_date) else f'{x.price_date:%Y-%m-%d}'} | {x.shares:.2f} | {x.rules} | {'; '.join(x.blocks) if x.blocks else 'ok'} |")
    L += ["", f"Cash total : {_pct(o['cash_weight'])} = " + " + ".join(f"{k} {_pct(w)}" for k, w in o["cash_breakdown"].items()),
          "", "Calendrier R19 (satellites ; tranches égales hebdomadaires) : " +
          ", ".join(f"{d:%Y-%m-%d}" for d in o["tranche_dates"]), ""]

    ob, o0 = o["objective"], o["objective_no_alpha"]
    L += ["## 5. Risque et objectif (§10)", "",
          "| Hypothèse | Médiane 10 ans | Mauvais cas 1/10 | P(≥ 4,5 %) | P(≥ 10 %) | P(≥ 12 %) | P(≥ 15 %) | Pire chute médiane | Pire chute 1/10 |",
          "|---|---|---|---|---|---|---|---|---|"]
    for lab, x in (("satellites +3 pts", ob), ("satellites = actions", o0)):
        L.append(f"| {lab} | {_pct(x['median'])} | {_pct(x['p10'])} | {_pct(x['p_floor'], 0)} | {_pct(x['p_10'], 0)} | "
                 f"{_pct(x['p_12'], 0)} | {_pct(x['p_15'], 0)} | {_pct(x['mdd_median'])} | {_pct(x['mdd_p10'])} |")
    L += ["", "Bootstrap par blocs de 12 mois, 1972-2026, 20 000 tirages, graine 42, inflation recentrée 2,5 % (proxy mode A).",
          "R24 : pas encore d'historique propre (portefeuille non investi).", "",
          "## 6. Journal des décisions", ""]
    L += [f"- {j['date']} {j['symbol']} {j['amount_eur']} € — {j['rules']}" for j in o["journal"]] or ["Aucune décision validée."]
    return "\n".join(L) + "\n"


def _candidates_table(df: pd.DataFrame, only_buy: bool = False) -> list[str]:
    if df is None or not len(df):
        return ["Aucun titre de la poche avec score ≥ 7 et sans éliminatoire."]
    L = ["| Titre | Nom | Catégorie | Score | Cours | Prix max | Décote | Momentum 12-1 | Composite | Sous MM10 | R18 |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for t, x in df.iterrows():
        if only_buy and not x.get("buy"):
            continue
        why = [lab for k, lab in (("c1_score", "score"), ("c2_price", "prix > max"), ("c3_trend_or_discount", "tendance"),
                                ("c4_market", "R16")) if not x.get(k, True)]
        L.append(f"| {t} | {x.longName} | {x.category} | {x.score:.0f} | {x.price:.2f} | {x.max_price:.2f} | {_pct(x.discount, 0)} | "
                 f"{_pct(x.momentum_12_1, 0)} | {x.composite:.2f} | {'oui' if x.get('below_ma10') else 'non'} | "
                 f"{'ACHAT' if x.get('buy') else 'non (' + ', '.join(why) + ')'} |")
    return L


def write(o: dict, scenario: dict | None = None) -> dict:
    d = ROOT / "reports" / f"{o['date']:%Y-%m}"
    d.mkdir(parents=True, exist_ok=True)
    md = d / f"rapport_{o['date']:%Y%m%d}.md"
    md.write_text(render(o, scenario), encoding="utf-8")
    o["orders"].drop(columns=["per_account_eur"]).to_csv(d / "ordres.csv", index=False)
    pa = pd.DataFrame([{"block": x.block, "role": x.role, "symbol": x.symbol, **x.per_account_eur}
                       for _, x in o["orders"].iterrows()])
    pa.to_csv(d / "ordres_par_compte.csv", index=False)
    cols = ["longName", "sector", "industry", "category", "score", "eliminated", "price", "max_price",
            "max_price_binding", "discount", "roce_used", "ev_ebit", "peg", "net_debt_ebitda", "interest_cover"]
    o["screen"][[c for c in cols if c in o["screen"].columns]].to_csv(d / "screening.csv")
    o["all_ranked"].to_csv(d / "classement_score7.csv")
    (d / "plan.json").write_text(json.dumps(plan(o), ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return {"markdown": md, "dir": d}


def _val_plan(o: dict, x) -> dict:
    """R13 adoucie pour la veille : cours / pe_eps comparé à pe_med ; sans pe_med, repli prix maximal."""
    ch = o.get("chosen")
    if x.block != "satellite" or ch is None or x.symbol not in ch.index:
        return {}
    c = ch.loc[x.symbol]
    f = lambda v: None if v is None or pd.isna(v) else float(v)
    return {"pe_med": f(c.get("pe_med")), "pe_eps": f(c.get("pe_eps")), "val_method": c.get("val_method")}


def plan(o: dict) -> dict:
    """Ce que la veille hebdomadaire contrôle jusqu'au prochain rapport mensuel : cibles, seuils de bascule,
    prix maximaux, calendrier des tranches."""
    r = o["regime"]
    v = r.values
    scr = o["screen"]
    lines = []
    for _, x in o["orders"].iterrows():
        row = scr.loc[x.symbol] if x.symbol in scr.index else None
        lines.append({"block": x.block, "role": x.role, "symbol": x.symbol, "weight": float(x.weight),
                      "amount_eur": float(x.amount_eur), "price": float(x.price), "currency": x.currency,
                      "max_price": None if row is None or pd.isna(row.get("max_price")) else float(row["max_price"]),
                      "score": None if row is None or pd.isna(row.get("score")) else float(row["score"]),
                      **_val_plan(o, x)})
    return {"date": f"{o['date']:%Y-%m-%d}", "month": str(o["month"]), "quadrant": o["quadrant"],
            "antifragile": o["antifragile"],
            "regime": {"energie_gap": v["energie_gap"], "monnaie_gap": v["monnaie_gap"],
                       "energie_ma": v["energie_ma"], "monnaie_ma": v["monnaie_ma"], "monnaie": v["monnaie"],
                       "wti_threshold": o["wti_threshold"],
                       "gold_threshold": v["monnaie"] * float(o["macro_gold"]) / v["monnaie_ma"],
                       "gold_month_end": float(o["macro_gold"])},
            "r16": o["r16"], "base_targets": o["base_targets"], "cash_breakdown": o["cash_breakdown"],
            "cash_weight": o["cash_weight"], "accounts": o["accounts"], "lines": lines,
            "pocket": o["pocket"]["name"], "tranche_dates": [f"{t:%Y-%m-%d}" for t in o["tranche_dates"]],
            "growth_review": o["growth_basket"]["review"].to_dict("records")}
