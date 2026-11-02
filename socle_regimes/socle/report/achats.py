"""Achats du jour : montants, quantités, conversion EUR.USD, frais IBKR, spread, par compte.

Cotations lues dans data/quotes_AAAAMMJJ.json (relevé IBKR en lecture seule). Aucun ordre n'est transmis.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from .. import roles
from ..config import ROOT

FX_AUTO = 0.0003          # IBKR : 0,03 % ajouté au taux, sans commission
FX_MANUAL_BP = 0.00002    # 0,2 point de base de la valeur
FX_MANUAL_MIN_USD = 2.0
US_FRAC_PCT, US_FRAC_MIN = 0.01, 0.01
US_WHOLE_PER_SHARE, US_WHOLE_MIN, US_WHOLE_CAP = 0.005, 1.0, 0.01
NL_PCT, NL_MIN_FRAC = 0.0005, 1.25
EU_WHOLE_MIN = 3.0        # ETF / ETC UCITS (mode A) : actions entières, 0,05 % min 3 EUR (grille Euronext NL, appliquée par hypothèse à Xetra)
ROLE_FR = {"croissance_monde": "Croissance monde", "croissance_energie": "Énergie", "antifragile_or": "Or",
           "defense": "Satellite défense", "obligations_gave": "Gave", "obligations_etat": "Obligations d'État (ETF)",
           "cash_monetaire": "Monétaire EUR (ETF)", "qualite_croissance": "Satellite qualité-croissance",
           "actifs_reels": "Satellite actifs réels", "defensif": "Satellite défensif"}


def latest_quotes() -> dict | None:
    fs = sorted((ROOT / "data").glob("quotes_*.json"))
    return json.loads(fs[-1].read_text(encoding="utf-8")) if fs else None


def _f(x, nd=4):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if math.isfinite(v) else None


def _regime_check(cur: dict, qt: dict) -> dict:
    raw = pd.read_csv(ROOT / "data" / "raw" / "DCOILWTICO.csv")
    raw.columns = ["d", "wti"]
    raw["wti"] = pd.to_numeric(raw["wti"], errors="coerce")
    raw = raw.dropna()
    spot = dict(zip(raw["d"], raw["wti"]))
    cl = qt["cl"]["CLZ6_close"]
    common = [d for d in cl if d in spot]
    basis = {d: round(spot[d] - cl[d], 2) for d in common}
    thr = float(cur["wti_threshold"])
    last = max(cl)
    cl_last = cl[last]
    b_min, b_last = min(basis.values()), basis[max(basis)]
    return {"threshold": round(thr, 2), "cl_last_date": last, "cl_last": cl_last,
            "spot_last_date": raw["d"].iloc[-1], "spot_last": float(raw["wti"].iloc[-1]),
            "basis": basis, "basis_last": b_last, "basis_min": b_min,
            "est_low": round(cl_last + b_min, 2), "est_last": round(cl_last + b_last, 2),
            "breakeven_basis": round(thr - cl_last, 2),
            "sign": "S_énergie −1 (WTI au-dessus du seuil)" if cl_last + b_min > thr else "à confirmer",
            "robust": bool(cl_last + b_min > thr)}


def compute(cur: dict, u: pd.DataFrame, qt: dict) -> dict:
    scr = cur["screen"]
    accs = cur["accounts"]
    fx = qt["fx"]
    mid, bid = fx["last"], fx["bid"]
    orders = cur["orders"]
    etf = set(roles.mode_a_currencies(cur["cfg"])) if cur.get("mode") == "A" else set()
    names = {str(i["symbol"]): i["name"] for lst in cur["cfg"]["roles_mode_A"]["instruments"].values() for i in lst}
    rows_src = []
    for x in orders.itertuples():
        if x.block == "base" or x.block == "satellite":
            rows_src.append(x)
    out = {}
    tot = {"rows": {}, "sum": {}}
    for acc, cap in accs.items():
        # 1) lignes
        lines = []
        for x in rows_src:
            q = qt["quotes"].get(x.symbol)
            if q is None:
                continue
            sat = x.block == "satellite"
            eur = float(x.per_account_eur[acc]) / (4.0 if sat else 1.0)
            if eur <= 0:
                continue
            ui = u.loc[x.symbol] if x.symbol in u.index else None
            sr = scr.loc[x.symbol] if x.symbol in scr.index else None
            lines.append({"x": x, "q": q, "eur": eur, "sat": sat, "ui": ui, "sr": sr})
        usd_eur = sum(l["eur"] for l in lines if l["x"].currency == "USD")
        usd_tot = usd_eur * bid
        manual = max(FX_MANUAL_BP * usd_tot, FX_MANUAL_MIN_USD) / mid + usd_eur * (mid - bid) / mid
        auto = usd_eur * ((mid - bid) / mid + FX_AUTO)
        method = "manuelle" if manual <= auto else "automatique"
        fx_cost = min(manual, auto)
        rate = bid if method == "manuelle" else bid * (1 - FX_AUTO)
        rows = []
        for l in lines:
            x, q, eur, ui, sr = l["x"], l["q"], l["eur"], l["ui"], l["sr"]
            usd_line = x.currency == "USD"
            ccy_amt = eur * rate if usd_line else eur
            ask, bd = q["ask"], q["bid"]
            m = (ask + bd) / 2
            shares = math.floor(ccy_amt / ask) if x.symbol in etf else math.floor(ccy_amt / ask * 1e4) / 1e4
            spent = shares * ask
            if usd_line:
                comm_ccy = max(US_FRAC_MIN, US_FRAC_PCT * spent)
                comm_eur = comm_ccy / mid
                n = math.floor(shares)
                alt = None
                if n >= 1:
                    c = min(max(US_WHOLE_PER_SHARE * n, US_WHOLE_MIN), US_WHOLE_CAP * n * ask)
                    alt = {"qty": n, "spent_eur": round(n * ask / rate, 2), "comm_eur": round(c / mid, 2),
                           "left_eur": round(eur - n * ask / rate, 2)}
                fxc = fx_cost * (eur / usd_eur)
            else:
                comm_ccy = max(EU_WHOLE_MIN if x.symbol in etf else NL_MIN_FRAC, NL_PCT * spent)
                comm_eur = comm_ccy
                alt = None
                fxc = 0.0
            spr_pct = (ask - bd) / m
            spr_cost = shares * (ask - m) / (mid if usd_line else 1.0) if usd_line else shares * (ask - m)
            tot_cost = fxc + comm_eur + spr_cost
            mp = None if sr is None else _f(sr.get("max_price"), 2)
            rows.append({
                "t": x.symbol, "n": names.get(x.symbol) or (str(ui["longName"]) if ui is not None else x.symbol),
                "role": ROLE_FR.get(x.role, x.role) + (" (tranche 1/4)" if l["sat"] else ""),
                "ccy": x.currency, "cond": bool(l["sat"]),
                "w": _f(eur / cap, 5), "eur": _f(eur, 2), "usd": _f(ccy_amt, 2) if usd_line else None,
                "rate": _f(rate, 5) if usd_line else None,
                "bid": bd, "ask": ask, "last": q["last"], "data": q["data"], "spr": _f(spr_pct, 5),
                "qty": shares, "spent_eur": _f(spent / rate if usd_line else spent, 2),
                "fx": _f(fxc, 2), "comm": _f(comm_eur, 2), "sprc": _f(spr_cost, 2), "cost": _f(tot_cost, 2),
                "cost_pct": _f(tot_cost / eur, 5), "maxp": mp,
                "above": None if mp is None else bool(ask > mp),
                "score": None if sr is None else _f(sr.get("score"), 0), "alt": alt})
        rows.sort(key=lambda r: (r["cond"], -r["eur"]))
        s = {k: round(sum((r[k] or 0) for r in rows if not r["cond"]), 2) for k in ("eur", "usd", "fx", "comm", "sprc", "cost")}
        out[acc] = {"capital": cap, "rows": rows, "fx": {"method": method, "rate": _f(rate, 5), "manual_eur": _f(manual, 2),
                    "auto_eur": _f(auto, 2), "usd_eur": _f(usd_eur, 2), "usd": _f(usd_tot, 2)}, "sum": s,
                    "alt_comm": round(sum((r["alt"]["comm_eur"] if r["alt"] else r["comm"]) for r in rows if not r["cond"]), 2)}
    # total : somme des trois comptes, ligne par ligne
    keys = ("eur", "usd", "qty", "fx", "comm", "sprc", "cost", "spent_eur")
    agg = {}
    for acc, d in out.items():
        for r in d["rows"]:
            a = agg.setdefault((r["t"], r["cond"]), {**{k: 0.0 for k in keys}, "base": r})
            for k in keys:
                a[k] += r[k] or 0
    rows = []
    for t, a in agg.items():
        b = dict(a["base"])
        for k in keys:
            b[k] = round(a[k], 4 if k == "qty" else 2)
        b["w"] = _f(b["eur"] / sum(accs.values()), 5)
        b["cost_pct"] = _f(b["cost"] / b["eur"], 5)
        b["usd"] = b["usd"] if b["ccy"] == "USD" else None
        b["alt"] = None
        rows.append(b)
    rows.sort(key=lambda r: (r["cond"], -r["eur"]))
    out["TOTAL"] = {"capital": sum(accs.values()), "rows": rows,
                    "fx": {"method": "par compte", "rate": _f(bid, 5), "manual_eur": None, "auto_eur": None, "usd_eur": None, "usd": None},
                    "sum": {k: round(sum(out[a]["sum"][k] for a in accs), 2) for k in ("eur", "usd", "fx", "comm", "sprc", "cost")},
                    "alt_comm": round(sum(out[a]["alt_comm"] for a in accs), 2)}
    above = [r["t"] for r in out[next(iter(accs))]["rows"] if r["above"] and not r["cond"]]
    known = [r["t"] for r in out[next(iter(accs))]["rows"] if r["above"] is not None and not r["cond"]]
    return {"asof": qt["asof_utc"], "session": qt["session"], "fx": qt["fx"], "fees": qt["fees"],
            "accounts": out, "order": list(accs) + ["TOTAL"], "regime_check": _regime_check(cur, qt),
            "above_max": above, "n_known_max": len(known)}
