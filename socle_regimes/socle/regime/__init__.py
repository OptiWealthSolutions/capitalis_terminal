"""§3 Module régime : ratios de Gave, quadrant, choix antifragile (R4-R6)."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

QUADRANTS = {  # (S_energie, S_monnaie) -> (clé, libellé, score)   §3.2
    (1, 1): ("boom_deflation", "Boom déflationniste", 2),
    (1, -1): ("boom_inflation", "Boom inflationniste", 0),
    (-1, 1): ("bust_deflation", "Bust déflationniste", 0),
    (-1, -1): ("bust_inflation", "Bust inflationniste", -2),
}


def bond_tr(y0: float, y1: float, n: float = 10) -> float:
    """Rendement mensuel d'une obligation au pair émise au taux y0 (maturité n ans), revalorisée au taux y1 (§3.1)."""
    m = n - 1 / 12
    v = (1 + y1 / 2) ** (-2 * m)
    price = (y0 / y1) * (1 - v) + v if y1 > 0 else 1 + y0 * m
    return price - 1 + y0 / 12


def bond_tr_index(y10_pct: pd.Series, n: float = 10) -> pd.Series:
    """Indice de rendement total à duration constante reconstruit depuis le taux 10 ans (en %)."""
    y = y10_pct.dropna().values / 100
    idx = np.ones(len(y))
    for i in range(1, len(y)):
        idx[i] = idx[i - 1] * (1 + bond_tr(y[i - 1], y[i], n))
    return pd.Series(idx, index=y10_pct.dropna().index)


def above_ma(ratio: pd.Series, window: int) -> pd.Series:
    """+1 si le ratio est au-dessus de sa moyenne mobile simple de `window` mois, −1 sinon, NaN avant la fenêtre."""
    ma = ratio.rolling(window).mean()
    return pd.Series(np.where(ratio > ma, 1.0, -1.0), index=ratio.index).where(ma.notna())


@dataclass
class Regime:
    month: pd.Period
    s_energie: int
    s_monnaie: int
    quadrant: str
    label: str
    score: int
    control_alert: bool                 # SP500/or sous sa MM : marché baissier au sens de Gave (alerte seulement)
    antifragile: str                    # R4 : "gold" ou "bonds"
    values: dict = field(default_factory=dict)
    changed: bool = False
    previous: str | None = None


def ratios(macro: pd.DataFrame) -> pd.DataFrame:
    tr = bond_tr_index(macro["y10"])
    return pd.DataFrame({"energie": macro["spx"] / macro["wti"],
                         "monnaie": tr / macro["gold"].reindex(tr.index),
                         "controle": macro["spx"] / macro["gold"]}).dropna()


def signals(macro: pd.DataFrame, window: int) -> pd.DataFrame:
    r = ratios(macro)
    out = pd.DataFrame(index=r.index)
    for c in r:
        out[c] = r[c]
        out[c + "_ma"] = r[c].rolling(window).mean()
        out["s_" + c] = above_ma(r[c], window)
    return out


def antifragile_choice(s_monnaie: int) -> str:
    """R4 — or si S_monnaie = −1, obligations si +1. Jamais les deux."""
    return "gold" if s_monnaie < 0 else "bonds"


def quadrant(s_energie: int, s_monnaie: int) -> tuple[str, str, int]:
    """§3.2 — table des quadrants."""
    return QUADRANTS[(int(s_energie), int(s_monnaie))]


def regime_at(macro: pd.DataFrame, month: pd.Period, window: int) -> Regime:
    """Régime calculé avec les clôtures du mois `month` (appliqué au mois suivant, R5)."""
    sig = signals(macro, window)
    if month not in sig.index:
        raise ValueError(f"pas de données de fin de mois pour {month}")
    row = sig.loc[month]
    se, sm = int(row["s_energie"]), int(row["s_monnaie"])
    key, label, score = quadrant(se, sm)
    prev = sig.index[sig.index < month]
    prev_key = quadrant(int(sig.loc[prev[-1], "s_energie"]), int(sig.loc[prev[-1], "s_monnaie"]))[0] if len(prev) else None
    vals = {c: float(row[c]) for c in sig.columns}
    for c in ("energie", "monnaie", "controle"):
        vals[c + "_gap"] = vals[c] / vals[c + "_ma"] - 1
    return Regime(month, se, sm, key, label, score, bool(row["s_controle"] < 0), antifragile_choice(sm), vals,
                  changed=prev_key is not None and prev_key != key, previous=prev_key)


def history(macro: pd.DataFrame, window: int) -> pd.DataFrame:
    sig = signals(macro, window).dropna()
    sig["quadrant"] = [quadrant(int(a), int(b))[0] for a, b in zip(sig["s_energie"], sig["s_monnaie"])]
    return sig
