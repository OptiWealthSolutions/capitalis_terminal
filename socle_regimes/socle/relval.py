"""R13 adoucie (décision 2026-11-02) : un satellite n'entre que si sa valorisation est au plus égale à sa propre
médiane sur 5 ans. P/E mensuel = cours de fin de mois / BPA TTM connu à la date (panel SEC, filtre filed <= date).
Cycliques : BPA normalisé = moyenne des BPA à m, m-12, ..., m-12(n-1) (n = cyclicals_use_cycle_average_years),
pour ne pas acheter au pic des bénéfices. Sans historique suffisant (hors US, BPA <= 0) : repli sur le prix maximal
absolu (§5.4), ligne à demi-poids. La base n'a plus de filtre de valorisation."""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import data

FALLBACK = "prix max (repli, demi-poids)"


def normalized_eps(eps: pd.Series, years: int) -> pd.Series:
    """Moyenne des BPA à m, m-12, ..., m-12(years-1) ; NaN si l'un manque. `eps` indexé par mois (Period M)."""
    full = eps.reindex(pd.period_range(eps.index.min(), eps.index.max(), freq="M"))
    lags = pd.concat([full.shift(12 * k) for k in range(years)], axis=1)
    return lags.mean(axis=1).where(lags.notna().sum(axis=1) == years)


def relative_pe(ratio: pd.Series, lookback: int, min_points: int) -> dict:
    """P/E du dernier mois contre la médiane des `lookback` derniers mois (dernier inclus). Points à BPA <= 0
    exclus (NaN en entrée). `ok` None si le dernier point manque ou si l'historique a moins de `min_points`."""
    hist = ratio.tail(lookback)
    valid = hist.dropna()
    now = hist.iloc[-1] if len(hist) else np.nan
    if pd.isna(now) or len(valid) < min_points:
        return {"ok": None, "pe_now": None if pd.isna(now) else float(now), "pe_med": None, "pe_pct": None,
                "n": int(len(valid))}
    med = float(valid.median())
    return {"ok": bool(now <= med), "pe_now": float(now), "pe_med": med,
            "pe_pct": float((valid < now).mean()), "n": int(len(valid))}


def eps_series(symbol: str, cyclical: bool, cfg: dict) -> pd.Series | None:
    """BPA mensuel (TTM, ou normalisé pour un cyclique) connu à chaque date ; None hors panel SEC."""
    panel = data.sec_panel()
    if symbol not in panel.index.get_level_values(0):
        return None
    p = panel.loc[symbol]
    eps = (p["ni"] / p["shares"]).where(p["shares"] > 0)
    eps.index = pd.PeriodIndex(eps.index, freq="M")
    eps = eps[~eps.index.duplicated(keep="last")]
    if cyclical:
        eps = normalized_eps(eps, cfg["screening"]["cyclicals_use_cycle_average_years"])
    return eps


def assess(symbol: str, cyclical: bool, month: pd.Period, monthly_close: pd.Series, cfg: dict) -> dict:
    """Test R13 relatif pour un candidat satellite. `eps_used` sert à la veille hebdomadaire (cours / eps_used
    comparé à pe_med)."""
    rv = cfg["timing"]["relative_valuation"]
    method = ("P/E normalisé " + str(cfg["screening"]["cyclicals_use_cycle_average_years"]) + " ans"
              if cyclical else "P/E TTM") + " vs médiane 5 ans"
    eps = eps_series(symbol, cyclical, cfg)
    px = monthly_close.loc[:month].dropna()
    if eps is None or not len(px):
        return {"ok": None, "pe_now": None, "pe_med": None, "pe_pct": None, "n": 0, "eps_used": None,
                "method": FALLBACK}
    eps = eps.reindex(px.index.union(eps.index)).ffill(limit=rv["eps_ffill_months"]).reindex(px.index)
    eps_pos = eps.where(eps > 0)
    out = relative_pe(px / eps_pos, rv["lookback_months"], rv["min_points"])
    out["eps_used"] = None if pd.isna(eps_pos.iloc[-1]) else float(eps_pos.iloc[-1])
    out["method"] = method if out["ok"] is not None else FALLBACK
    return out
