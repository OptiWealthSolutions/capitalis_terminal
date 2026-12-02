"""
Household view: every portfolio of a user aggregated in base currency.
Surfaces what per-portfolio analysis hides: duplicated lines across envelopes,
aggregate volatility, sector / currency concentration, dominant risk contributors.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .market_data import MarketSnapshot
from .risk import (
    diversification_ratio,
    effective_number_of_bets,
    ewma_cov,
    ledoit_wolf_cov,
    portfolio_vol,
    risk_contributions,
)


@dataclass
class HouseholdPortfolio:
    portfolio_id: str
    name: str
    holdings: dict[str, float]
    cash: float
    target_vol: float | None
    envelope: str | None


def build_household_view(
    portfolios: list[HouseholdPortfolio],
    snapshot: MarketSnapshot,
    sectors: pd.Series | None = None,
) -> dict:
    px = snapshot.last_price_base
    priced = set(snapshot.prices.columns)
    rows: list[dict] = []
    unpriced: set[str] = set()
    for p in portfolios:
        for t, q in p.holdings.items():
            t = t.upper()
            if q <= 0:
                continue
            if t not in priced:
                unpriced.add(t)
                continue
            rows.append({"portfolio_id": p.portfolio_id, "portfolio": p.name, "ticker": t,
                         "value": float(q) * float(px[t])})
    lines = pd.DataFrame(rows, columns=["portfolio_id", "portfolio", "ticker", "value"])
    total_cash = float(sum(p.cash for p in portfolios))
    invested = float(lines["value"].sum()) if not lines.empty else 0.0
    total = invested + total_cash

    returns = snapshot.log_returns()
    per_portfolio: list[dict] = []
    for p in portfolios:
        sub = lines[lines["portfolio_id"] == p.portfolio_id].groupby("ticker")["value"].sum()
        value = float(sub.sum()) + p.cash
        vol = None
        if not sub.empty and value > 0:
            cov = ewma_cov(returns[list(sub.index)])
            vol = portfolio_vol((sub / value).to_numpy(), cov.to_numpy())
        per_portfolio.append({
            "portfolio_id": p.portfolio_id,
            "name": p.name,
            "envelope": p.envelope,
            "value": round(value, 2),
            "cash": round(p.cash, 2),
            "share_of_household": round(value / total, 4) if total > 0 else 0.0,
            "vol_forecast": round(vol, 4) if vol is not None else None,
            "target_vol": p.target_vol,
            "vol_gap": round(vol - p.target_vol, 4) if vol is not None and p.target_vol else None,
            "n_lines": int(len(sub)),
        })

    if lines.empty or total <= 0:
        return {"total_value": round(total, 2), "cash": round(total_cash, 2), "invested": 0.0,
                "portfolios": per_portfolio, "lines": [], "overlaps": [], "risk": None,
                "sectors": [], "currencies": [], "unpriced": sorted(unpriced)}

    agg = lines.groupby("ticker")["value"].sum().sort_values(ascending=False)
    tickers = list(agg.index)
    w = agg / total
    cov_f = ewma_cov(returns[tickers])
    cov_l = ledoit_wolf_cov(returns[tickers])
    rc = risk_contributions(w, cov_f)

    holders = lines.groupby("ticker")["portfolio"].apply(lambda s: sorted(set(s)))
    overlaps = [
        {"ticker": t, "portfolios": holders[t], "value": round(float(agg[t]), 2), "weight": round(float(w[t]), 4)}
        for t in tickers if len(holders[t]) > 1
    ]

    sector_rows: list[dict] = []
    if sectors is not None and not sectors.empty:
        sec = sectors.reindex(tickers).fillna("Unknown")
        by_sec = w.groupby(sec).sum().sort_values(ascending=False)
        sector_rows = [{"sector": k, "weight": round(float(v), 4)} for k, v in by_sec.items()]

    ccy = snapshot.currency.reindex(tickers).fillna(snapshot.base_currency)
    by_ccy = w.groupby(ccy).sum()
    by_ccy[snapshot.base_currency] = by_ccy.get(snapshot.base_currency, 0.0) + total_cash / total
    currency_rows = [{"currency": k, "weight": round(float(v), 4)} for k, v in by_ccy.sort_values(ascending=False).items()]

    wv = w.to_numpy()
    risky_w = (w / w.sum()).to_numpy()
    return {
        "total_value": round(total, 2),
        "cash": round(total_cash, 2),
        "invested": round(invested, 2),
        "portfolios": per_portfolio,
        "lines": [
            {"ticker": t, "value": round(float(agg[t]), 2), "weight": round(float(w[t]), 4),
             "risk_contribution": round(float(rc[t]), 4), "portfolios": holders[t]}
            for t in tickers
        ],
        "overlaps": overlaps,
        "risk": {
            "vol_forecast": round(portfolio_vol(wv, cov_f.to_numpy()), 4),
            "vol_longrun": round(portfolio_vol(wv, cov_l.to_numpy()), 4),
            "diversification_ratio": round(diversification_ratio(risky_w, cov_l.to_numpy()), 3),
            "effective_number_of_bets": round(effective_number_of_bets(risky_w, cov_l.to_numpy()), 2),
            "top_risk_contributors": [
                {"ticker": t, "risk_contribution": round(float(v), 4)}
                for t, v in rc.sort_values(ascending=False).head(5).items()
            ],
        },
        "sectors": sector_rows,
        "currencies": currency_rows,
        "unpriced": sorted(unpriced),
    }
