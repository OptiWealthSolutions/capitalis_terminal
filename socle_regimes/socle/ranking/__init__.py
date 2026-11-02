"""§6 Module classement : score composite et sélection par secteur (R14)."""

from __future__ import annotations

import pandas as pd

from .. import data


def momentum_12_1(symbols, asof: pd.Timestamp, cfg: dict) -> pd.Series:
    """Rendement total sur 12 mois en excluant le dernier mois : P(t-1) / P(t-12) - 1, fins de mois."""
    rk = cfg["ranking"]
    px = data.monthly_prices(symbols, asof, kind="tr")
    if px.empty:
        return pd.Series(dtype=float)
    last = pd.Period(asof, "M")
    if px.index[-1] < last:
        last = px.index[-1]
    skip, look = rk["momentum_skip_recent_months"], rk["momentum_lookback_months"]
    a, b = last - skip, last - look
    if a not in px.index or b not in px.index:
        return pd.Series(dtype=float)
    return px.loc[a] / px.loc[b] - 1


def composite(df: pd.DataFrame, mom: pd.Series, cfg: dict) -> pd.DataFrame:
    """composite = 0,5 × score/10 + 0,3 × décote bornée [0, 1] + 0,2 × rang centile du momentum 12-1."""
    w = cfg["ranking"]["weights"]
    out = df.copy()
    out["momentum_12_1"] = mom.reindex(out.index)
    out["momentum_pct"] = out["momentum_12_1"].rank(pct=True)
    out["quality_norm"] = out["score"] / 10
    out["composite"] = (w["quality"] * out["quality_norm"] + w["price"] * out["discount"].fillna(0)
                        + w["momentum"] * out["momentum_pct"].fillna(0))
    return out


def top_per_sector(df: pd.DataFrame, cfg: dict, sector_col: str = "sector_key") -> pd.DataFrame:
    """R14 — dans chaque secteur, les 1 ou 2 meilleurs composites."""
    n = max(cfg["weighting"]["names_per_sector"])
    return (df.sort_values("composite", ascending=False).groupby(sector_col, group_keys=False).head(n)
            .sort_values("composite", ascending=False))
