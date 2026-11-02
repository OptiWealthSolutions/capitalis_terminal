"""Veille hebdomadaire : thèses, rééquilibrage, timing, régime en cours de mois. Aucun ordre n'est envoyé (§0.1).

Entrées :
- `reports/AAAA-MM/plan.json` : cibles et seuils du dernier rapport mensuel ;
- `data/weekly_snapshot.json` : cours et positions IBKR relevés en lecture seule (écrit par la tâche planifiée) ;
- `journal/theses.yaml` : thèse écrite à 18 mois (R20) et critères d'invalidation de chaque ligne satellite.

Le régime ne bascule qu'en fin de mois (R5) : en semaine, la veille ne mesure que la distance aux seuils.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import pandas as pd
import yaml

from .. import data, screening, timing
from ..config import ROOT, load

LEVELS = ("ACTION", "ALERTE", "INFO")


@dataclass
class Finding:
    level: str
    topic: str
    text: str
    rule: str = ""


@dataclass
class Watch:
    date: pd.Timestamp
    plan: dict
    snapshot: dict
    findings: list[Finding] = field(default_factory=list)

    def add(self, level: str, topic: str, text: str, rule: str = "") -> None:
        self.findings.append(Finding(level, topic, text, rule))


# ---------------------------------------------------------------- entrées

def latest_plan(date: pd.Timestamp) -> dict:
    plans = sorted((ROOT / "reports").glob("*/plan.json"))
    plans = [p for p in plans if json.loads(p.read_text())["date"] <= f"{date:%Y-%m-%d}"]
    if not plans:
        raise FileNotFoundError("aucun plan.json : lancer d'abord `python -m socle run --date ...`")
    return json.loads(plans[-1].read_text())


def load_snapshot(path=None) -> dict:
    f = path or ROOT / "data" / "weekly_snapshot.json"
    return json.loads(f.read_text()) if f.exists() else {"prices": {}, "prev_close": {}, "positions": {}, "cash_eur": {}}


def load_theses(path=None) -> dict:
    f = path or ROOT / "journal" / "theses.yaml"
    return (yaml.safe_load(f.read_text()) or {}).get("theses", {}) if f.exists() else {}


def _price(w: Watch, symbol: str) -> float | None:
    p = w.snapshot.get("prices", {}).get(symbol)
    if p is not None:
        return float(p)
    lp = data.last_price(symbol, w.date)
    return lp[0] if lp else None


# ---------------------------------------------------------------- contrôles

def check_guard(w: Watch, cfg: dict) -> None:
    """§11 : pas d'ordre dans les 48 h qui suivent une baisse de l'indice ≥ 3 % en une séance."""
    p, prev = w.snapshot.get("prices", {}).get("SPY"), w.snapshot.get("prev_close", {}).get("SPY")
    if p and prev:
        chg = p / prev - 1
        lim = cfg["timing"]["no_trade_after_index_drop_pct"]
        if chg <= -lim:
            w.add("ACTION", "Garde-fou", f"S&P 500 {chg:+.1%} sur la dernière séance : aucun ordre pendant "
                  f"{cfg['timing']['no_trade_cooldown_hours']} h.", "§11")


def check_regime(w: Watch) -> None:
    """Distance aux seuils de bascule (information ; décision le 1er jour ouvré du mois, R5)."""
    r = w.plan["regime"]
    px = w.snapshot.get("prices", {})
    wti, gld = px.get("WTI"), px.get("GLD")
    if wti:
        spy = px.get("SPY")
        thr = spy / r["energie_ma"] if spy else r["wti_threshold"]
        side = "au-dessus" if wti > thr else "sous"
        cur = -1 if wti > thr else +1
        planned = -1 if r["energie_gap"] < 0 else +1
        lvl = "ALERTE" if cur != planned else "INFO"
        w.add(lvl, "Régime", f"WTI {wti:.2f} $ {side} du seuil {thr:.1f} $ (S_énergie {cur:+d} si le mois clôturait "
              f"ici ; plan du mois : {planned:+d}). Seuil = SPY du relevé / MM 84 mois du ratio.", "R5")
    if gld:
        thr = r["gold_threshold"]
        cur = -1 if gld > thr else +1
        planned = -1 if r["monnaie_gap"] < 0 else +1
        lvl = "ALERTE" if cur != planned else "INFO"
        w.add(lvl, "Régime", f"GLD {gld:.2f} contre seuil {thr:.1f} (S_monnaie {cur:+d} si le mois clôturait ici ; "
              f"plan : {planned:+d}).", "R4, R5")


def check_market(w: Watch, cfg: dict) -> bool:
    """R16 en cours de mois (indicatif) : ACWI sous sa moyenne 10 mois -> plus de nouvel achat satellite."""
    acwi = data.ibkr_monthly("ACWI")
    p = w.snapshot.get("prices", {}).get("ACWI")
    n = cfg["timing"]["market_filter"]["ma_months"]
    if p is None or len(acwi) < n - 1:
        return w.plan["r16"]["triggered"]
    month = pd.Period(w.snapshot.get("date", w.date), "M")
    s = acwi[acwi.index < month].copy()
    s.loc[month] = p
    ma = s.tail(n).mean()
    trig = p < ma
    w.add("ALERTE" if trig else "INFO", "Marché", f"ACWI {p:.2f} contre moyenne 10 mois {ma:.2f} : "
          f"{'sous la moyenne, suspendre les tranches satellites restantes' if trig else 'au-dessus'}.", "R16, R19")
    return trig


def check_tranches(w: Watch, cfg: dict, r16: bool, scr: pd.DataFrame) -> None:
    """R19 : tranche de la semaine, et annulation des tranches restantes si une condition de R18 tombe."""
    sat = [l for l in w.plan["lines"] if l["block"] == "satellite"]
    if not sat:
        w.add("INFO", "Tranches", "Aucune ligne satellite au plan du mois.", "R18")
        return
    dates = [pd.Timestamp(d) for d in w.plan["tranche_dates"]]
    week = [d for d in dates if w.date <= d < w.date + pd.Timedelta(days=7)]
    for l in sat:
        p = _price(w, l["symbol"])
        row = scr.loc[l["symbol"]] if l["symbol"] in scr.index else None
        mp = float(row["max_price"]) if row is not None and pd.notna(row["max_price"]) else l["max_price"]
        sc = float(row["score"]) if row is not None and pd.notna(row["score"]) else l["score"]
        el = bool(row["eliminated"]) if row is not None else False
        fails = []
        if sc is None or sc < cfg["screening"]["entry_score_min"] or el:
            fails.append(f"score {sc}" + (" + éliminatoire" if el else ""))
        if l.get("pe_med") and l.get("pe_eps"):           # R13 adoucie
            if p is None or p / l["pe_eps"] > l["pe_med"]:
                fails.append(f"P/E {p / l['pe_eps']:.1f} > médiane 5 ans {l['pe_med']:.1f}" if p else "cours absent")
        elif p is None or mp is None or p > mp:
            fails.append(f"cours {p} > prix max {mp} (R13 repli)")
        if r16:
            fails.append("R16")
        tr = l["amount_eur"] / cfg["timing"]["entry_tranches"]
        if fails:
            w.add("ACTION", "Tranches", f"{l['symbol']} : annuler les tranches restantes ({'; '.join(fails)}).", "R18, R19")
        elif week:
            val = (f"P/E {p / l['pe_eps']:.1f} ≤ médiane 5 ans {l['pe_med']:.1f}" if l.get("pe_med") and l.get("pe_eps")
                   else f"prix max {mp:.2f}, demi-poids")
            w.add("ACTION", "Tranches", f"{l['symbol']} : tranche de {tr:,.0f} € le {week[0]:%d/%m} (cours {p:.2f}, "
                  f"{val}).".replace(",", " "), "R19")


def current_weights(w: Watch) -> tuple[dict[str, float], float]:
    """Poids actuels par ligne, tous comptes consolidés, et valeur totale (EUR)."""
    pos = w.snapshot.get("positions", {})
    val: dict[str, float] = {}
    for acc in pos.values():
        for sym, x in acc.items():
            val[sym] = val.get(sym, 0.0) + float(x.get("value_eur", 0.0))
    cash = sum(float(v) for v in w.snapshot.get("cash_eur", {}).values())
    total = sum(val.values()) + cash
    return ({k: v / total for k, v in val.items()} if total else {}), total


def check_bands(w: Watch, cfg: dict) -> None:
    """R21 (base, bande relative ±20 % par rôle) et R22 (satellite > 1,5 × cible ou > 5 %)."""
    cw, total = current_weights(w)
    if total <= 0 or not cw:
        w.add("INFO", "Rééquilibrage", "Aucune position relevée sur IBKR : rien à contrôler.", "R21")
        return
    band = cfg["rebalancing"]["base_band_relative"]
    role_t: dict[str, float] = {}
    role_c: dict[str, float] = {}
    for l in w.plan["lines"]:
        role_t[l["role"]] = role_t.get(l["role"], 0.0) + l["weight"]
        role_c[l["role"]] = role_c.get(l["role"], 0.0) + cw.get(l["symbol"], 0.0)
    for role, t in role_t.items():
        c = role_c[role]
        dev = c / t - 1 if t else 0.0
        if abs(dev) > band:
            w.add("ACTION", "Rééquilibrage", f"Rôle {role} : {c:.1%} contre cible {t:.1%} ({dev:+.0%}, bande ±{band:.0%}).",
                  "R21, R23")
    unknown = [s for s in cw if s not in {l["symbol"] for l in w.plan["lines"]}]
    if unknown:
        w.add("ALERTE", "Rééquilibrage", f"Positions hors plan : {', '.join(unknown)}.", "R1")
    lim_x = cfg["rebalancing"]["satellite_line_trim_if_above_x_target"]
    lim = cfg["weighting"]["max_weight_per_name_total"]
    for l in w.plan["lines"]:
        if l["block"] != "satellite":
            continue
        c = cw.get(l["symbol"], 0.0)
        if c > lim_x * l["weight"] or c > lim:
            w.add("ACTION", "Rééquilibrage", f"{l['symbol']} : {c:.1%} (cible {l['weight']:.1%}) -> alléger.", "R22")


def check_theses(w: Watch, cfg: dict, scr: pd.DataFrame) -> None:
    """R12 / R17 / R20 : score, éliminatoires, tendance et critères écrits de chaque thèse satellite."""
    th = load_theses()
    held = {s for acc in w.snapshot.get("positions", {}).values() for s in acc}
    sats = {l["symbol"] for l in w.plan["lines"] if l["block"] == "satellite"} | {s for s in th if s in held}
    for s in sorted(sats):
        t = th.get(s)
        if t is None:
            w.add("ALERTE", "Thèses", f"{s} : thèse à 18 mois non écrite dans journal/theses.yaml.", "R20")
        elif t.get("draft"):
            w.add("ALERTE", "Thèses", f"{s} : thèse en brouillon, à valider (retirer draft: true) avant la tranche.", "R20")
        row =scr.loc[s] if s in scr.index else None
        if row is not None:
            if row["score"] < cfg["screening"]["exit_score_below"]:
                w.add("ACTION", "Thèses", f"{s} : score {row['score']:.0f} < {cfg['screening']['exit_score_below']} -> sortie.", "R12")
            flags = [c[3:] for c in ("el_net_debt_ebitda", "el_interest_cover", "el_fcf_negative", "el_dilution")
                     if bool(row.get(c))]
            if flags:
                w.add("ACTION", "Thèses", f"{s} : éliminatoire apparu ({', '.join(flags)}) -> thèse à revoir, sortie probable.", "R12")
        m = data.monthly_prices([s], (pd.Period(w.date, "M") - 1).to_timestamp(how="end"))
        if s in m:
            if timing.stock_alert(m[s], cfg):
                w.add("ALERTE", "Thèses", f"{s} : clôture mensuelle sous sa moyenne 10 mois -> pas de renforcement, revue.", "R17")
        if t:
            p = _price(w, s)
            entry = t.get("entry_price")
            if p and entry and p / entry - 1 <= -t.get("review_drawdown", 0.25):
                w.add("ALERTE", "Thèses", f"{s} : {p / entry - 1:+.0%} depuis l'entrée -> relire la thèse.", "R20")
            for c in t.get("invalidate_if", []):
                v = row.get(c["metric"]) if row is not None else None
                if v is None or pd.isna(v):
                    continue
                hit = (c.get("below") is not None and v < c["below"]) or (c.get("above") is not None and v > c["above"])
                if hit:
                    w.add("ACTION", "Thèses", f"{s} : {c['metric']} = {v:.3g} franchit le seuil écrit "
                          f"({'<' if c.get('below') is not None else '>'} {c.get('below', c.get('above'))}) -> thèse invalidée.", "R12")
            if pd.Timestamp(t.get("review_by", "2100-01-01")) <= w.date:
                w.add("ALERTE", "Thèses", f"{s} : date de revue de la thèse atteinte ({t['review_by']}).", "R20")


def check_growth(w: Watch, scr: pd.DataFrame) -> None:
    """Rôle croissance : une ligne retenue qui perd son admission est remplacée au prochain rapport mensuel."""
    kept = [r for r in w.plan.get("growth_review", []) if r["status"] == "retenu" and r["source"] == "SEC"]
    for r in kept:
        if r["symbol"] not in scr.index:
            continue
        x = scr.loc[r["symbol"]]
        flags = [c[3:] for c in ("el_net_debt_ebitda", "el_interest_cover", "el_fcf_negative", "el_dilution")
                 if bool(x.get(c))]
        if flags or x["score"] < 5:
            w.add("ALERTE", "Croissance", f"{r['symbol']} ne passe plus l'admission ({', '.join(flags) or 'score ' + str(x['score'])}) "
                  "-> remplacement au prochain rapport mensuel.", "§4.2")


def check_data(w: Watch) -> None:
    syms = [l["symbol"] for l in w.plan["lines"]]
    miss = [s for s in syms if s not in w.snapshot.get("prices", {})]
    if miss and len(miss) < len(syms):
        w.add("INFO", "Données", f"Cours IBKR absents pour {len(miss)} lignes (repli sur la dernière clôture LSE) : "
              f"{', '.join(miss[:12])}{'…' if len(miss) > 12 else ''}.")
    if not w.snapshot.get("prices"):
        w.add("ALERTE", "Données", "Aucun relevé IBKR (data/weekly_snapshot.json absent) : contrôles de régime et de "
              "marché impossibles, cours LSE potentiellement anciens.")


# ---------------------------------------------------------------- exécution et rapport

def run(date: str, snapshot_path=None) -> Watch:
    cfg = load()
    d = pd.Timestamp(date)
    w = Watch(d, latest_plan(d), load_snapshot(snapshot_path))
    asof = (pd.Period(d, "M") - 1).to_timestamp(how="end").normalize()
    scr = screening.screen(asof, cfg)      # fondamentaux : panel SEC de fin de mois (reconstruit chaque mois)
    check_data(w)
    check_guard(w, cfg)
    check_regime(w)
    r16 = check_market(w, cfg)
    check_tranches(w, cfg, r16, scr)
    check_bands(w, cfg)
    check_theses(w, cfg, scr)
    check_growth(w, scr)
    return w


def render(w: Watch) -> str:
    L = [f"# Veille hebdomadaire — {w.date:%Y-%m-%d}",
         f"Plan de référence : rapport du {w.plan['date']} ({w.plan['quadrant']}, antifragile {w.plan['antifragile']}). "
         f"Relevé IBKR : {w.snapshot.get('date', 'absent')}. Aucun ordre n'est envoyé.", ""]
    n = {lv: sum(f.level == lv for f in w.findings) for lv in LEVELS}
    L += [f"**{n['ACTION']} action(s), {n['ALERTE']} alerte(s), {n['INFO']} information(s).**", ""]
    for lv in LEVELS:
        fs = [f for f in w.findings if f.level == lv]
        if not fs:
            continue
        L += [f"## {lv}", "", "| Sujet | Constat | Règle |", "|---|---|---|"]
        L += [f"| {f.topic} | {f.text} | {f.rule} |" for f in fs]
        L.append("")
    return "\n".join(L)


def write(w: Watch):
    d = ROOT / "reports" / f"{w.date:%Y-%m}"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"veille_{w.date:%Y%m%d}.md"
    f.write_text(render(w), encoding="utf-8")
    return f
