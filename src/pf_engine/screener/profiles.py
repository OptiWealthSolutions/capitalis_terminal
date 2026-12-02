"""
Risk-profile screens: two stages, every rule documented and individually measurable.

Stage 1 (fundamentals, whole universe, bulk LSE data): size, liquidity, quality, safety, value, growth.
Stage 2 (prices, survivors only): realized volatility, drawdown, 12-1 momentum, trend.

Rules can be restricted to or exempt from sectors (leverage and liquidity ratios are meaningless for
banks and insurers), and can be sector-relative (percentile inside the sector, so a value rule does not
just exclude whole sectors). The funnel reports how many names each rule removes, so thresholds are
discussed on evidence rather than intuition.
"""

from __future__ import annotations

import logging
import math
from dataclasses import asdict, dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

FIN = ("Financial Services",)
FIN_RE = ("Financial Services", "Real Estate")
FIN_RE_UTIL = ("Financial Services", "Real Estate", "Utilities")


@dataclass(frozen=True)
class Rule:
    metric: str
    op: str                                  # ">=", "<=", "between"
    value: float | tuple[float, float]
    rationale: str
    stage: int = 1
    exempt_sectors: tuple[str, ...] = ()
    only_sectors: tuple[str, ...] = ()
    sector_percentile: bool = False          # value is a within-sector percentile (0..1)
    missing_passes: bool = False

    @property
    def label(self) -> str:
        v = self.value
        rhs = f"[{v[0]}, {v[1]}]" if isinstance(v, tuple) else f"{v}"
        scope = f" sector pct" if self.sector_percentile else ""
        sect = f" only {','.join(self.only_sectors)}" if self.only_sectors else (
            f" ex {','.join(self.exempt_sectors)}" if self.exempt_sectors else "")
        return f"{self.metric} {self.op} {rhs}{scope}{sect}"


@dataclass
class Profile:
    name: str
    title: str
    description: str
    target_return: tuple[float, float]
    target_vol: tuple[float, float]
    rules: list[Rule] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["rules"] = [{**asdict(r), "label": r.label} for r in self.rules]
        return d


MEDIUM_RISK = Profile(
    name="medium_risk",
    title="Balanced quality (medium risk)",
    description=(
        "Large and mid caps with high, cash-backed profitability, moderate leverage, reasonable valuation, "
        "positive growth, conservative investment and a moderate market beta. Portfolio constraints: annual "
        "95% VaR <= 10% (drift included), risky-sleeve beta <= 0.85 vs MSCI ACWI, diversification ratio >= 1.5, "
        "every line tradable at Interactive Brokers. Expected return: 8-10% central case."
    ),
    target_return=(0.10, 0.20),
    target_vol=(0.12, 0.16),
    rules=[
        Rule("marketCapUSD", ">=", 5e9, "Size: large/mid caps carry lower idiosyncratic risk and trading costs."),
        Rule("avgDollarVolumeM", ">=", 20.0, "Liquidity: at least 20 M USD traded per day."),
        Rule("returnOnInvestedCapital", ">=", 0.10, "Profitability (RMW, Novy-Marx 2013): returns above the cost of capital.",
             exempt_sectors=FIN_RE),
        Rule("returnOnEquity", ">=", 0.12, "Profitability for banks and insurers (ROIC is not meaningful there).",
             only_sectors=FIN),
        Rule("priceToBook", "<=", 0.75, "Financials value: not in the most expensive quartile of the sector (P/B).",
             only_sectors=FIN, sector_percentile=True),
        Rule("earningsGrowth", ">=", 0.0, "Financials: earnings not shrinking.", only_sectors=FIN),
        Rule("grossMargins", ">=", 0.25, "Gross profitability: pricing power.", exempt_sectors=FIN),
        Rule("operatingMargins", ">=", 0.08, "Operating profitability.", exempt_sectors=FIN),
        Rule("incomeQuality", ">=", 0.8, "Earnings backed by cash (accruals anomaly, Sloan 1996): CFO / net income.",
             exempt_sectors=FIN),
        Rule("netDebtToEBITDA", "<=", 2.5, "Leverage (quality, QMJ safety).", exempt_sectors=FIN_RE_UTIL),
        Rule("netDebtToEBITDA", "<=", 5.0, "Leverage for regulated utilities and real estate.",
             only_sectors=("Real Estate", "Utilities")),
        Rule("interestCoverage", ">=", 5.0, "Debt service comfortably covered.", exempt_sectors=FIN, missing_passes=True),
        Rule("trailingPE", "between", (0.0, 40.0), "Profitable and not priced for perfection."),
        Rule("enterpriseToEbitda", "<=", 0.75, "Value: not in the most expensive quartile of its sector.",
             exempt_sectors=FIN, sector_percentile=True),
        Rule("freeCashFlowYield", ">=", 0.02, "Cash generation (value).", exempt_sectors=FIN),
        Rule("revenueGrowth", ">=", 0.03, "Growing top line."),
        Rule("assetGrowth", "<=", 0.25, "Conservative investment (CMA, Cooper-Gulen-Schill 2008).",
             exempt_sectors=FIN, missing_passes=True),
        Rule("beta", "between", (0.4, 1.2), "Moderate market beta: lowers portfolio beta (betting against beta, "
             "Frazzini-Pedersen 2014) and keeps the 10% annual VaR budget reachable with a modest cash sleeve."),
        Rule("vol_1y", "<=", 0.35, "Realized volatility cap.", stage=2),
        Rule("max_drawdown_3y", ">=", -0.45, "Drawdown history compatible with a medium risk mandate.", stage=2),
        Rule("momentum_12_1", ">=", 0.0, "12-1 momentum (Jegadeesh-Titman 1993): avoid persistent losers.", stage=2),
        Rule("price_vs_sma200", ">=", -0.05, "Trend: at most 5% under the 200-day average.", stage=2),
    ],
)

# Evidence-based version of medium_risk. Every rule was tested point-in-time on the 500 largest US companies, Dec
# 2013 - Sep 2026 (scripts/portfolio_lab/lab_screen_rules.py): kept only if it costs no return in either half
# (2014-2019, 2020-2026: t > -1) and adds return (t >= 1) or excludes names >= 15% more volatile. Removed from
# medium_risk because they cost return out of sample: beta band, volatility and drawdown caps, the bank-specific
# ROE / P/B / earnings-growth rules, Altman Z. Survivors (equal weight): 13.0%/yr vs 11.1% for the 500, Sharpe 0.75
# vs 0.58, max drawdown -23% vs -26%, ~43 names a month. Size and liquidity are practical constraints (no effect
# inside the 500, needed on the global universe).
MEDIUM_RISK_V2 = Profile(
    name="medium_risk_v2",
    title="Balanced quality, evidence-based (medium risk)",
    description=(
        "Starting universe for portfolio construction: profitable, cash-generative, moderately levered companies "
        "in an uptrend and not diluting shareholders. Each rule is kept on point-in-time evidence (2014-2026, both "
        "halves); scores and qualitative research then rank inside this universe. The stage-2 trend rules are entry "
        "signals: run the profile without prices to get the universe, apply them when placing orders."
    ),
    target_return=(0.08, 0.12),
    target_vol=(0.13, 0.17),
    rules=[
        Rule("marketCapUSD", ">=", 5e9, "Practical constraint: large/mid caps (trading costs, data quality)."),
        Rule("avgDollarVolumeM", ">=", 20.0, "Practical constraint: at least 20 M USD traded per day (missing volume "
             "passes: the 5 bn USD floor already implies liquidity, and LSE lacks volume for some ADRs).", missing_passes=True),
        Rule("returnOnInvestedCapital", ">=", 0.10, "Profitability (Novy-Marx 2013). Test: +1.0%/yr, t 1.3; 2014-19 t 4.1, "
             "2020-26 t -0.4.", exempt_sectors=FIN_RE),
        Rule("grossMargins", ">=", 0.25, "Gross profitability. Test: +3.1%/yr, t 2.3; 2014-19 t 4.7, 2020-26 t 0.1.",
             exempt_sectors=FIN),
        Rule("operatingMargins", ">=", 0.08, "Operating profitability. Return-neutral, excluded names 26% more volatile.",
             exempt_sectors=FIN),
        Rule("incomeQuality", ">=", 0.8, "Cash-backed earnings (Sloan 1996). Return-neutral, excluded names 34% more volatile.",
             exempt_sectors=FIN),
        Rule("netDebtToEBITDA", "<=", 2.5, "Leverage. Test: +1.0%/yr; excluded names 21% more volatile.",
             exempt_sectors=FIN_RE_UTIL),
        Rule("netDebtToEBITDA", "<=", 5.0, "Leverage for utilities and real estate. Test: +4.3%/yr, t 1.6.",
             only_sectors=("Real Estate", "Utilities")),
        Rule("interestCoverage", ">=", 5.0, "Debt service covered. Test: +1.5%/yr, t 1.7, positive in both halves.",
             exempt_sectors=FIN, missing_passes=True),
        Rule("trailingPE", "between", (0.0, 40.0), "Profitable, not priced for perfection. Return-neutral, excluded names "
             "30% more volatile."),
        Rule("enterpriseToEbitda", "<=", 0.75, "Not in the most expensive quartile of its sector. Excluded names 22% more "
             "volatile.", exempt_sectors=FIN, sector_percentile=True),
        Rule("freeCashFlowYield", ">=", 0.02, "Cash generation. Test: +2.7%/yr, t 1.4, positive in both halves.",
             exempt_sectors=FIN),
        Rule("revenueGrowth", ">=", 0.03, "Growing top line. Test: +1.3%/yr, t 1.4 (2014-19 t 2.9, 2020-26 t 0.0).",
             missing_passes=True),
        Rule("assetGrowth", "<=", 0.25, "Conservative investment (Cooper-Gulen-Schill 2008). Excluded names 31% more volatile.",
             exempt_sectors=FIN, missing_passes=True),
        Rule("shareIssuance", "<=", 0.03, "No heavy dilution (Pontiff-Woodgate 2008). Excluded names 27% more volatile.",
             missing_passes=True),
        Rule("momentum_12_1", ">=", 0.0, "12-1 momentum: avoid persistent losers. Excluded names 16% more volatile.", stage=2),
        Rule("price_vs_sma200", ">=", -0.05, "Trend: at most 5% under the 200-day average. Test: +3.2%/yr, t 1.8, "
             "positive in both halves (strongest rule).", stage=2),
    ],
)

# The user's doctrine of 2026-10-30 for the IBKR accounts: size, valuation, profitability, debt under control.
DOCTRINE_OCT26 = Profile(
    name="doctrine_oct26",
    title="IBKR doctrine (Oct 2026): size, valuation, profitability, controlled debt",
    description="Market cap of at least 5 bn USD (raised from 1 bn on 2026-10-30); P/E between 0 and 27 (financials included since 2026-10-30: the 23 cap for "
                "financials cost return, t -1.7 on the 500-stock panel); ROE of at least 10%; net debt / EBITDA "
                "of at most 3 (6 for real estate and utilities, whose model runs on debt; no debt rule for financials, whose "
                "liabilities are their raw material). A missing value fails the rule.",
    target_return=(0.06, 0.12),
    target_vol=(0.14, 0.22),
    rules=[
        Rule("marketCapUSD", ">=", 5e9, "Size: at least 5 bn USD of market capitalisation."),
        Rule("trailingPE", "between", (0.0, 27.0), "Valuation: positive earnings and P/E of at most 27."),
        Rule("returnOnEquity", ">=", 0.10, "Profitability: return on equity of at least 10%."),
        Rule("netDebtToEBITDA", "<=", 3.0, "Debt under control: net debt below 3 years of EBITDA (net cash passes).",
             exempt_sectors=FIN_RE_UTIL),
        Rule("netDebtToEBITDA", "<=", 6.0, "Debt under control for real estate and utilities: net debt / EBITDA of at most 6.",
             only_sectors=("Real Estate", "Utilities")),
    ],
)

PROFILES: dict[str, Profile] = {MEDIUM_RISK.name: MEDIUM_RISK, MEDIUM_RISK_V2.name: MEDIUM_RISK_V2, DOCTRINE_OCT26.name: DOCTRINE_OCT26}

PRICE_METRICS = ("vol_1y", "max_drawdown_3y", "momentum_12_1", "price_vs_sma200", "pct_from_52w_high")

_SUFFIX_HOME = {"": "united states", "TO": "canada", "V": "canada", "L": "united kingdom", "PA": "france",
                "DE": "germany", "AS": "netherlands", "MI": "italy", "MC": "spain", "BR": "belgium",
                "LS": "portugal", "HE": "finland", "VI": "austria", "IR": "ireland", "SW": "switzerland",
                "ST": "sweden", "CO": "denmark", "OL": "norway", "T": "japan", "HK": "hong kong", "AX": "australia"}
_LEGAL = r"\b(inc|incorporated|corp|corporation|plc|ltd|limited|sa|s\.a|nv|n\.v|ag|se|ab|publ|spa|s\.p\.a|asa|oyj|group|holdings?|co|company|the)\b"


def dedupe_listings(df: pd.DataFrame) -> pd.DataFrame:
    """
    One line per company: an ADR and its home listing (BBVA / BBVA.MC, MFC / MFC.TO, AEG / AGN.AS) count once.
    Keeps the home-market listing (local currency, PEA-relevant for EU issuers), else the most liquid one.
    """
    if df.empty or "longName" not in df.columns:
        return df
    name = (df["longName"].fillna(df["symbol"]).str.lower().str.replace(_LEGAL, " ", regex=True)
            .str.replace(r"[^a-z0-9 ]", " ", regex=True).str.split().str.join(" "))
    suffix = df["symbol"].str.extract(r"\.([A-Z]{1,3})$")[0].fillna("")
    home = suffix.map(_SUFFIX_HOME).fillna("") == df.get("country", pd.Series("", index=df.index)).fillna("").str.lower()
    ranked = df.assign(_name=name, _home=home.astype(int), _liq=df.get("avgDollarVolumeM", 0).fillna(0))
    ranked = ranked.sort_values(["_name", "_home", "_liq"], ascending=[True, False, False])
    kept = ranked.drop_duplicates("_name", keep="first")
    return kept.drop(columns=["_name", "_home", "_liq"]).loc[[i for i in df.index if i in kept.index]]


def _series_metrics(s: pd.Series) -> pd.Series:
    """Metrics on one ticker's own trading days (positional windows count that market's sessions)."""
    s = s.dropna()
    out = {k: np.nan for k in PRICE_METRICS}
    if len(s) < 200:
        return pd.Series(out)
    last = s.iloc[-1]
    rets = np.log(s / s.shift(1)).dropna()
    if len(s) >= 253:
        out["vol_1y"] = float(rets.iloc[-252:].std() * math.sqrt(252))
        out["momentum_12_1"] = float(s.iloc[-22] / s.iloc[-253] - 1.0)
        out["pct_from_52w_high"] = float(last / s.iloc[-252:].max() - 1.0)
    window = s.iloc[-756:]
    out["max_drawdown_3y"] = float((window / window.cummax() - 1.0).min())
    out["price_vs_sma200"] = float(last / s.iloc[-200:].mean() - 1.0)
    return pd.Series(out)


def price_metrics(close: pd.DataFrame) -> pd.DataFrame:
    """
    Price-based metrics from daily closes (columns = tickers). Computed per ticker on its own sessions:
    a frame mixing US, UK and EU listings has ~275 union rows a year, so positional windows taken on the
    shared index would not be 12 months.
    """
    if close.empty:
        return pd.DataFrame(columns=list(PRICE_METRICS))
    return close.sort_index().apply(_series_metrics).T[list(PRICE_METRICS)]


def _mask(df: pd.DataFrame, rule: Rule) -> pd.Series:
    """True = passes. Rows outside the rule's sector scope pass by construction."""
    sector = df.get("sector", pd.Series("", index=df.index)).fillna("")
    in_scope = pd.Series(True, index=df.index)
    if rule.only_sectors:
        in_scope = sector.isin(rule.only_sectors)
    elif rule.exempt_sectors:
        in_scope = ~sector.isin(rule.exempt_sectors)
    if rule.metric not in df.columns:
        return ~in_scope | rule.missing_passes
    x = pd.to_numeric(df[rule.metric], errors="coerce")
    if rule.sector_percentile:
        x = x.where(in_scope).groupby(sector).rank(pct=True)
    if rule.op == ">=":
        ok = x >= rule.value
    elif rule.op == "<=":
        ok = x <= rule.value
    else:
        lo, hi = rule.value  # type: ignore[misc]
        ok = (x >= lo) & (x <= hi)
    ok = ok.where(x.notna(), rule.missing_passes)
    return (~in_scope) | ok.astype(bool)


def apply_rules(df: pd.DataFrame, rules: list[Rule]) -> tuple[pd.DataFrame, list[dict]]:
    """Sequential funnel + standalone pass rate per rule (what each rule removes on its own)."""
    funnel = []
    cur = df
    for r in rules:
        # Masks are computed on the full stage input: a sector percentile must rank a company against
        # its whole sector, not against the few names that survived the previous rules.
        alone = _mask(df, r)
        m = alone.loc[cur.index]
        funnel.append({
            "rule": r.label, "metric": r.metric, "stage": r.stage, "rationale": r.rationale,
            "standalone_pass_rate": round(float(alone.mean()), 3) if len(df) else None,
            "removed_in_sequence": int((~m).sum()), "remaining": int(m.sum()),
        })
        cur = cur[m]
    return cur, funnel


def run_profile(
    universe: pd.DataFrame,
    profile: Profile,
    price_loader: Callable[[list[str]], pd.DataFrame] | None = None,
    max_stage2: int = 400,
    availability: Callable[[list[str]], dict[str, dict]] | None = None,
) -> dict:
    """
    universe: one row per company with column 'symbol' (screen-ready, e.g. backend.lse_fundamentals).
    price_loader(tickers) -> daily closes DataFrame. Stage 2 is skipped when no loader is given.
    """
    uni = universe.set_index("symbol", drop=False)
    s1_rules = [r for r in profile.rules if r.stage == 1]
    s2_rules = [r for r in profile.rules if r.stage == 2]
    stage1, funnel1 = apply_rules(uni, s1_rules)

    stage2 = stage1
    funnel2: list[dict] = []
    missing_prices: list[str] = []
    if price_loader is not None and not stage1.empty and s2_rules:
        tickers = list(stage1.sort_values("marketCapUSD", ascending=False).index[:max_stage2])
        close = price_loader(tickers)
        metrics = price_metrics(close) if not close.empty else pd.DataFrame(index=tickers)
        missing_prices = [t for t in tickers if t not in metrics.index or metrics.loc[t].isna().all()]
        stage2 = stage1.loc[tickers].join(metrics, how="left")
        stage2, funnel2 = apply_rules(stage2, s2_rules)

    unverified: list[str] = []
    if availability is not None and not stage2.empty:
        avail = availability(list(stage2.index))
        ok = pd.Series({t: avail.get(t, {}).get("available") is True for t in stage2.index})
        unverified = sorted(t for t in stage2.index if avail.get(t, {}).get("available") is None)
        funnel2.append({
            "rule": "broker: tradable at Interactive Brokers", "metric": "ibkr_available", "stage": 3,
            "rationale": "US NMS listings by construction, other listings verified contract by contract.",
            "standalone_pass_rate": round(float(ok.mean()), 3), "removed_in_sequence": int((~ok).sum()),
            "remaining": int(ok.sum()),
        })
        stage2 = stage2[ok.reindex(stage2.index).fillna(False).astype(bool)]

    before = len(stage2)
    stage2 = dedupe_listings(stage2)
    return {
        "profile": profile.to_dict(),
        "universe_size": int(len(uni)),
        "stage1_count": int(len(stage1)),
        "duplicates_removed": int(before - len(stage2)),
        "final_count": int(len(stage2)),
        "funnel": funnel1 + funnel2,
        "missing_prices": missing_prices,
        "ibkr_unverified": unverified,
        "result": stage2.reset_index(drop=True),
    }
