"""§8 Module timing : filtre marché (R16), alerte titre (R17), conditions d'achat (R18), tranches (R19)."""

from __future__ import annotations

import pandas as pd


def below_ma(monthly_close: pd.Series, months: int) -> bool | None:
    """True si la dernière clôture de fin de mois est sous la moyenne des `months` dernières clôtures."""
    s = monthly_close.dropna()
    if len(s) < months:
        return None
    return bool(s.iloc[-1] < s.tail(months).mean())


def market_filter(index_monthly: pd.Series, cfg: dict) -> dict:
    """R16 — indice actions monde sous sa moyenne 10 mois : aucun nouvel achat satellite."""
    n = cfg["timing"]["market_filter"]["ma_months"]
    s = index_monthly.dropna()
    ma = s.tail(n).mean()
    return {"close": float(s.iloc[-1]), "ma": float(ma), "month": str(s.index[-1]),
            "triggered": bool(s.iloc[-1] < ma)}


def stock_alert(monthly_close: pd.Series, cfg: dict) -> bool | None:
    """R17 — ligne satellite sous sa propre moyenne 10 mois : « en alerte »."""
    return below_ma(monthly_close, cfg["timing"]["stock_filter"]["ma_months"])


def r18_conditions(row: pd.Series, above_ma10: bool | None, r16_triggered: bool, cfg: dict,
                   val_ok: bool | None = None) -> dict:
    """R18 — quatre conditions simultanées. c2 = R13 adoucie : P/E sous sa médiane 5 ans (`val_ok`, cf. relval) ;
    sans historique (`val_ok` None), repli sur le prix maximal absolu et demi-poids (`half_weight`)."""
    c1 = bool(row["score"] >= cfg["screening"]["entry_score_min"] and not row["eliminated"])
    fallback = val_ok is None
    c2 = bool(pd.notna(row["max_price"]) and row["price"] <= row["max_price"]) if fallback else bool(val_ok)
    c3 = bool(above_ma10) or bool(pd.notna(row["discount"]) and row["discount"] >= cfg["timing"]["contrarian_discount_min"])
    c4 = not r16_triggered
    return {"c1_score": c1, "c2_price": c2, "c3_trend_or_discount": c3, "c4_market": c4,
            "half_weight": fallback and c2, "buy": c1 and c2 and c3 and c4}


def tranches(amount: float, start: pd.Timestamp, cfg: dict) -> list[tuple[pd.Timestamp, float]]:
    """R19 — 4 tranches égales, une par semaine (jours ouvrés)."""
    n = cfg["timing"]["entry_tranches"]
    step = cfg["timing"]["entry_tranche_interval_days"]
    out = []
    for i in range(n):
        d = start + pd.Timedelta(days=step * i)
        while d.weekday() >= 5:
            d += pd.Timedelta(days=1)
        out.append((d, amount / n))
    return out
