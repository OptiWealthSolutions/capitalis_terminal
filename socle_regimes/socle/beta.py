"""Bêta du portefeuille cible et de chaque poche face au MSCI World en EUR (IWDA, clôtures IBKR).

Rendements mensuels EUR des lignes du jour sur la fenêtre `montecarlo.start` -> dernier mois clos (mêmes séries que
les projections). Bêta d'une poche = bêta de son rendement pondéré interne ; contribution = poids × bêta ; la somme
des contributions est le bêta du portefeuille (le tampon de cash compte pour 0). Les titres d'aujourd'hui appliqués
au passé : la sensibilité au marché est fiable, la performance passée ne l'est pas (biais de sélection).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import data, risk, roles

BENCH = "IWDA"
POCKETS = [("croissance_monde", "Croissance monde"), ("croissance_energie", "Énergie (R3)"),
           ("antifragile_or", "Or"), ("obligations_etat", "Obligations d'État"),
           ("obligations_gave", "Obligations : panier Gave"), ("satellite", "Satellites"),
           ("cash_monetaire", "Fonds monétaire")]


def bench_eur() -> pd.Series:
    """Rendements mensuels du MSCI World en EUR (IWDA, ETF capitalisant coté en EUR)."""
    return data.ibkr_monthly(BENCH).pct_change(fill_method=None).dropna()


def stats(r: pd.Series, m: pd.Series) -> dict:
    """Bêta, corrélation, bêta baissier (mois où le marché baisse) et volatilité annuelle de `r` face à `m`."""
    x = pd.concat([r, m], axis=1, keys=["r", "m"]).dropna()
    if len(x) < 12:
        return {"beta": None, "corr": None, "beta_down": None, "vol": None, "n": len(x)}
    c = np.cov(x["r"], x["m"], ddof=1)
    d = x[x["m"] < 0]
    bd = np.cov(d["r"], d["m"], ddof=1) if len(d) >= 12 else None
    return {"beta": float(c[0, 1] / c[1, 1]), "corr": float(x["r"].corr(x["m"])),
            "beta_down": None if bd is None else float(bd[0, 1] / bd[1, 1]),
            "vol": float(x["r"].std(ddof=1) * np.sqrt(12)), "n": len(x)}


def run(o: dict, cfg: dict, window_short: int = 36) -> dict:
    lines = o["lines"].copy()
    lines["pocket"] = np.where(lines["block"] == "satellite", "satellite", lines["role"])
    cur = data.universe().drop_duplicates("symbol").set_index("symbol")["currency"].to_dict()
    cur.update(roles.mode_a_currencies(cfg, history=True))
    R = risk.lines_returns_eur(lines, cur, cfg["montecarlo"]["start"], o["month"])
    m = bench_eur().reindex(R.index)
    w = lines.groupby("symbol")["weight"].sum()
    port = (R[w.index] * w).sum(axis=1)
    windows = {"full": R.index, "short": R.index[-window_short:]}
    out = {"bench": BENCH, "bench_name": "MSCI World en EUR (IWDA)", "start": str(R.index[0]), "end": str(R.index[-1]),
           "months": len(R), "window_short": window_short, "pockets": [], "lines": []}
    out["portfolio"] = {k: stats(port.loc[ix], m.loc[ix]) for k, ix in windows.items()}
    out["portfolio"]["weight"] = float(w.sum())
    for key, label in POCKETS:
        lp = lines[lines["pocket"] == key]
        if lp.empty:
            continue
        wp = lp.groupby("symbol")["weight"].sum()
        rp = (R[wp.index] * wp).sum(axis=1) / wp.sum()
        row = {"key": key, "label": label, "weight": float(wp.sum()), "n": len(wp)}
        for k, ix in windows.items():
            s = stats(rp.loc[ix], m.loc[ix])
            row[k] = s
            row[k + "_contrib"] = None if s["beta"] is None else float(wp.sum() * s["beta"])
        out["pockets"].append(row)
    buf = 1 - float(w.sum())
    if buf > 1e-6:
        z = {"beta": 0.0, "corr": None, "beta_down": 0.0, "vol": 0.0, "n": len(R)}
        out["pockets"].append({"key": "tampon", "label": "Tampon de cash", "weight": buf, "n": 0, "full": z,
                               "short": z, "full_contrib": 0.0, "short_contrib": 0.0})
    names = dict(POCKETS)
    for sym, wt in w.items():
        s = stats(R[sym], m)
        pk = " + ".join(names.get(p, p) for p in lines.loc[lines["symbol"] == sym, "pocket"].unique())
        out["lines"].append({"symbol": sym, "pocket": pk, "weight": float(wt), "beta": s["beta"], "corr": s["corr"],
                             "vol": s["vol"]})
    out["lines"].sort(key=lambda r: -r["weight"])
    return out
