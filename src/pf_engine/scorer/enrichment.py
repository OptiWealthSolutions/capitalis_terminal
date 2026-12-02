"""
Scorer enrichment: LSE bulk fundamentals (instead of per-ticker yfinance .info) and Fama-French
factor exposures (OLS, see src/pf_engine/factor_pricing) as scoring inputs.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from src.pf_engine.factor_pricing.exposures import estimate_exposures
from src.pf_engine.factor_pricing.factors import region_for

logger = logging.getLogger(__name__)

# Scorer column <- LSE universe column (units already match the scorer: fractions, D/E as a ratio)
_LSE_COLUMNS = {
    "Name": "longName", "Sector": "sector", "Country": "country",
    "trailingPE": "trailingPE", "priceToBook": "priceToBook", "debtToEquity": "debtToEquity",
    "dividendYield": "dividendYield", "returnOnEquity": "returnOnEquity", "returnOnAssets": "returnOnAssets",
    "earningsGrowth": "earningsGrowth", "operatingMargins": "operatingMargins", "currentRatio": "currentRatio",
    "returnOnInvestedCapital": "returnOnInvestedCapital", "grossMargins": "grossMargins",
    "freeCashFlowYield": "freeCashFlowYield", "incomeQuality": "incomeQuality",
    "netDebtToEBITDA": "netDebtToEBITDA", "assetGrowth": "assetGrowth", "revenueGrowth": "revenueGrowth",
    "enterpriseToEbitda": "enterpriseToEbitda", "marketCapUSD": "marketCapUSD", "currency": "currency",
    "shareIssuance": "shareIssuance",
}

FACTOR_COLUMNS = ["FF_Model", "FF_ExpRet", "FF_StylePremium", "FF_IdioVol", "FF_R2", "FF_OOS_R2",
                  "FF_AlphaT", "FF_AlphaQ", "beta_MKT", "beta_SMB", "beta_HML", "beta_RMW", "beta_CMA", "beta_MOM"]

_SUFFIX_CCY = {"L": "GBp", "TO": "CAD", "V": "CAD", "PA": "EUR", "DE": "EUR", "AS": "EUR", "MI": "EUR", "MC": "EUR",
               "BR": "EUR", "LS": "EUR", "HE": "EUR", "VI": "EUR", "IR": "EUR", "SW": "CHF", "ST": "SEK", "CO": "DKK",
               "OL": "NOK", "T": "JPY", "HK": "HKD", "AX": "AUD"}


def lse_fundamentals(tickers: list[str]) -> pd.DataFrame:
    """Fundamentals for the tickers the LSE universe covers (index = ticker). Empty when unavailable."""
    try:
        from backend import lse_fundamentals as lf
        if not lf.enabled() and not lf.UNIVERSE_PATH.exists():
            return pd.DataFrame()
        uni = lf.build_universe().set_index("symbol")
    except Exception as exc:
        logger.warning("scorer: LSE universe unavailable (%s), yfinance fundamentals only", exc)
        return pd.DataFrame()
    hit = [t for t in tickers if t in uni.index]
    if not hit:
        return pd.DataFrame()
    sub = uni.loc[hit]
    out = pd.DataFrame({dst: sub[src] if src in sub.columns else np.nan for dst, src in _LSE_COLUMNS.items()},
                       index=sub.index)
    price = pd.to_numeric(sub.get("currentPrice"), errors="coerce")
    pe = pd.to_numeric(sub["trailingPE"], errors="coerce")
    out["trailingEps"] = (price / pe).where(pe > 0)
    out["forwardPE"] = np.nan
    out["fundamentals_source"] = "lse"
    return out


def currency_of(ticker: str, known: dict[str, str] | None = None) -> str:
    if known and isinstance(known.get(ticker), str):
        return known[ticker]
    t = ticker.upper()
    if "." in t:
        return _SUFFIX_CCY.get(t.rsplit(".", 1)[1], "USD")
    return "USD"


def _to_usd(close: pd.DataFrame, currencies: dict[str, str]) -> pd.DataFrame:
    """Converts local-currency closes to USD with ECB reference rates (scale factors such as GBp drop out of returns)."""
    majors = {("GBP" if c == "GBp" else c) for c in currencies.values()} - {"USD"}
    if not majors:
        return close
    from backend.decision_data import ecb_pairs
    try:
        fx = ecb_pairs([f"{c}USD=X" for c in majors], "10y")
    except Exception as exc:
        logger.warning("scorer: FX for factor regressions failed (%s); non-USD lines regressed in local currency", exc)
        return close
    fx.index = pd.to_datetime(fx.index)
    out = close.copy()
    for t, c in currencies.items():
        m = "GBP" if c == "GBp" else c
        col = f"{m}USD=X"
        if m != "USD" and t in out.columns and col in fx.columns:
            out[t] = out[t] * fx[col].reindex(out.index).ffill()
    return out


def factor_exposures(close_local: pd.DataFrame, currencies: dict[str, str]) -> tuple[pd.DataFrame, dict]:
    """Fama-French exposures per ticker (scorer column names) and diagnostics by region."""
    if close_local is None or close_local.empty:
        return pd.DataFrame(columns=FACTOR_COLUMNS), {}
    close_local = close_local.loc[:, close_local.count() >= 300]
    usd = _to_usd(close_local, currencies)
    regions = {t: region_for(t) for t in usd.columns}
    try:
        table, diags = estimate_exposures(usd, regions)
    except Exception as exc:
        logger.warning("scorer: factor regressions failed (%s)", exc)
        return pd.DataFrame(columns=FACTOR_COLUMNS), {"error": str(exc)}
    if table.empty:
        return pd.DataFrame(columns=FACTOR_COLUMNS), diags
    out = pd.DataFrame(index=table.index)
    out["FF_Model"] = table["model"]
    out["FF_ExpRet"] = table["exp_return_ann"]
    out["FF_StylePremium"] = table["style_premium_ann"]
    out["FF_IdioVol"] = table["idio_vol_ann"]
    out["FF_R2"] = table["adj_r2"]
    out["FF_OOS_R2"] = table["oos_r2"]
    out["FF_AlphaT"] = table["alpha_t"]
    out["FF_AlphaQ"] = table["alpha_q"]
    for f in ("MKT", "SMB", "HML", "RMW", "CMA", "MOM"):
        out[f"beta_{f}"] = table[f"beta_{f}"]
    return out, diags
