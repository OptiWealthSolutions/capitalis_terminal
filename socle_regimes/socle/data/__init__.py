"""Chargeurs de données (§0.3 data/).

Sources, toutes locales (aucun appel réseau ici, le rapport doit être rejouable) :
- socle_regimes/data/ibkr_cache.json : clôtures mensuelles IBKR (SPY, GLD, ACWI, ...) + contrat WTI front, écrit
  depuis le connecteur IBKR ;
- socle_regimes/data/raw/*.csv : FRED (DCOILWTICO, DGS10, GS10) ;
- socle_regimes/research/data : séries mensuelles moyennes de la recherche (contrôle) ;
- data/portfolio_lab/score_ic : panel SEC point-in-time (date de dépôt) + prix journaliers rendement total (US) ;
- data/lse : univers et fondamentaux du dernier exercice (hors US), data/prices : prix journaliers hors US.
"""

from __future__ import annotations

import json
from functools import lru_cache

import numpy as np
import pandas as pd

from ..config import PROJECT, ROOT

RAW = ROOT / "data" / "raw"
RESEARCH = ROOT / "research" / "data"
LAB = PROJECT / "data" / "portfolio_lab" / "score_ic"
LSE = PROJECT / "data" / "lse"
PRICES = PROJECT / "data" / "prices"


def _per(idx) -> pd.PeriodIndex:
    return pd.PeriodIndex(pd.to_datetime(idx), freq="M")


@lru_cache(maxsize=1)
def ibkr_cache() -> dict:
    return json.loads((ROOT / "data" / "ibkr_cache.json").read_text())


def ibkr_monthly(symbol: str) -> pd.Series:
    m = ibkr_cache()["monthly"][symbol]
    return pd.Series(list(m.values()), index=pd.PeriodIndex(list(m), freq="M"), dtype=float).sort_index()


def _fred(series: str) -> pd.Series:
    f = pd.read_csv(RAW / f"{series}.csv")
    f.columns = ["date", "v"]
    f["v"] = pd.to_numeric(f["v"], errors="coerce")
    f = f.dropna()
    return pd.Series(f["v"].values, index=pd.to_datetime(f["date"]))


def vix_month_end() -> pd.Series:
    """VIX de clôture de fin de mois (FRED VIXCLS)."""
    v = _fred("VIXCLS")
    return v.groupby(_per(v.index)).last()


def wti_month_end() -> tuple[pd.Series, dict]:
    """Dernier cours spot WTI de chaque mois (FRED DCOILWTICO). Si FRED s'arrête avant la dernière séance du mois,
    le dernier jour est estimé : clôture du contrat front IBKR + écart spot-futur moyen des jours communs."""
    d = _fred("DCOILWTICO")
    me = d.groupby(_per(d.index)).last()
    info = {"source": "FRED DCOILWTICO", "estimated": False}
    fut = ibkr_cache().get("wti_front_future")
    if fut:
        closes = pd.Series(fut["closes"], dtype=float)
        closes.index = pd.to_datetime(closes.index)
        last_fut = closes.index.max()
        if last_fut > d.index.max():
            common = closes.index.intersection(d.index)
            basis = float((d.loc[common] - closes.loc[common]).mean()) if len(common) else 0.0
            est = float(closes.loc[last_fut]) + basis
            me.loc[pd.Period(last_fut, "M")] = est
            info = {"source": f"FRED DCOILWTICO jusqu'au {d.index.max():%Y-%m-%d}, puis {fut['contract']} IBKR "
                              f"{closes.loc[last_fut]:.2f} + écart spot-futur {basis:+.2f}",
                    "estimated": True, "value": est, "basis": basis, "last_spot_date": f"{d.index.max():%Y-%m-%d}"}
    return me, info


def macro_month_end() -> tuple[pd.DataFrame, dict]:
    """Séries de fin de mois pour le régime (§3.1, §12.8) : SPY (S&P 500), WTI spot, GLD (or), taux 10 ans DGS10."""
    wti, info = wti_month_end()
    y = _fred("DGS10")
    df = pd.DataFrame({"spx": ibkr_monthly("SPY"), "gold": ibkr_monthly("GLD"), "wti": wti,
                       "y10": y.groupby(_per(y.index)).last()})
    return df.dropna(subset=["spx", "gold", "wti", "y10"]).sort_index(), {"wti": info}


def macro_monthly_average() -> pd.DataFrame:
    """Séries de la recherche (moyennes mensuelles Shiller / FRED) : contrôle de cohérence."""
    def ld(f, c):
        x = pd.read_csv(RESEARCH / f)
        return pd.Series(x[c].values, index=_per(x["Date"])).groupby(level=0).last()
    df = pd.DataFrame({"spx": ld("shiller.csv", "SP500"), "gold": ld("gold.csv", "Price"),
                       "wti": ld("wti.csv", "Price"), "y10": ld("gs10.csv", "Rate")})
    g = _fred("GS10")
    df["y10"] = df["y10"].combine_first(g.groupby(_per(g.index)).last())
    return df.dropna().sort_index()


# ---------------------------------------------------------------- prix des titres

@lru_cache(maxsize=2)
def _us_daily(kind: str) -> pd.DataFrame:
    return pd.read_parquet(LAB / f"px_universe_{kind}.parquet")


@lru_cache(maxsize=1)
def _history_proxy() -> dict[str, str]:
    """Mode A : instrument sans historique propre -> série de substitution (ex. 4GLD -> GLD), config.yaml."""
    from ..config import load
    out = {}
    for lst in (load().get("roles_mode_A", {}).get("instruments") or {}).values():
        for i in lst:
            if i.get("history"):
                out[str(i["symbol"])] = i["history"]["symbol"]
    return out


def daily_prices(symbol: str, kind: str = "po", proxy: bool = True) -> pd.Series | None:
    """Clôtures journalières. kind = "po" (cours, pour prix max et moyennes 10 mois) ou "tr" (rendement total, pour
    momentum et covariances). US : fichiers du panel SEC ; hors US : cours LSE (sans dividendes dans les deux cas).
    ETF / ETC du mode A : clôtures mensuelles IBKR (ibkr_cache.json), ou série de substitution si `proxy`."""
    us = _us_daily(kind)
    if symbol in us.columns:
        s = us[symbol].dropna()
        if len(s):
            return s
    f = PRICES / f"{symbol}.parquet"
    if f.exists():
        p = pd.read_parquet(f)
        return p["Close"].dropna()
    m = ibkr_cache()["monthly"]
    key = symbol if symbol in m else (_history_proxy().get(symbol) if proxy else None)
    if key in m:
        s = ibkr_monthly(key)
        s.index = s.index.to_timestamp(how="end").normalize()
        return s
    return None


def monthly_prices(symbols, asof: pd.Timestamp, kind: str = "po") -> pd.DataFrame:
    """Clôtures de fin de mois jusqu'à `asof` inclus (aucune donnée postérieure)."""
    out = {}
    for s in symbols:
        d = daily_prices(s, kind)
        if d is None:
            continue
        d = d[d.index <= asof]
        if len(d):
            out[s] = d.groupby(_per(d.index)).last()
    return pd.DataFrame(out).sort_index()


def last_price(symbol: str, asof: pd.Timestamp) -> tuple[float, pd.Timestamp] | None:
    d = daily_prices(symbol, proxy=False)
    if d is None:
        return None
    d = d[d.index <= asof]
    return (float(d.iloc[-1]), d.index[-1]) if len(d) else None


# ---------------------------------------------------------------- univers et fondamentaux

@lru_cache(maxsize=1)
def universe() -> pd.DataFrame:
    return pd.read_parquet(LSE / "universe.parquet")


@lru_cache(maxsize=1)
def sec_panel() -> pd.DataFrame:
    """Panel US mensuel, valeurs TTM / bilan connues à la date (filtre `filed <= date`, voir lab_score_ic)."""
    p = pd.read_parquet(LAB / "fund_panel.parquet")
    return p.set_index(["Ticker", "date"]).sort_index()


@lru_cache(maxsize=1)
def lse_latest_fy() -> pd.DataFrame:
    """Dernier exercice annuel LSE par symbole, avec sa date de dépôt (hors US)."""
    fy = pd.read_parquet(LSE / "financial_reports_fy.parquet")
    fy = fy[fy["period"] == "FY"].copy()
    fy["fiscal_year"] = pd.to_numeric(fy["fiscal_year"], errors="coerce")
    rows = {}
    for (sym, rt), g in fy.groupby(["symbol", "report_type"]):
        r = g.sort_values("fiscal_year").iloc[-1]
        data = json.loads(r["data"]) if isinstance(r["data"], str) else dict(r["data"])
        rows.setdefault(sym, {})[rt] = data
        rows[sym].setdefault("_filed", r["filing_date"] or r["accepted_date"])
    return pd.Series(rows, dtype=object).to_frame("reports")


def fx_eur(currency: str) -> float:
    """EUR par unité de devise (data/fx_ecb.json). GBp = pence."""
    per_eur = json.loads((ROOT / "data" / "fx_ecb.json").read_text())["per_eur"]
    if currency == "GBp":
        return 1.0 / (per_eur["GBP"] * 100)
    return 1.0 / per_eur[currency] if currency in per_eur else np.nan
