"""
Fundamentals universe and reference collections from London Strategic Edge (LSE Data 3.0).

Bulk exports (one file per collection, refreshed when older than max_age_days) replace per-ticker
yfinance `.info` calls, which trip Yahoo rate limits on any real universe:

    GET https://download.londonstrategicedge.com/v3/reference/export?dataset=..&from=..&format=parquet
    (200 = file streamed, 202 = job: poll /v3/jobs/<id>, then /v3/jobs/<id>/file)

Collections used: stock_fundamentals, company_profiles, financial_reports (TTM ratios / metrics, FY and
quarterly statements, growth), dividends, stock_splits. Files live in data/lse/ (git-ignored: the LSE
licence forbids redistribution).

Coverage measured 2026-10-27: TTM ratios for US (~13k listings incl. SPACs, filtered out by size and
revenue), UK (.L ~1.4k), Canada (.TO ~0.8k). Continental Europe and Asia: FY statements only for
~150 large caps (used as fallback). Units follow the screener UI: margins, returns and yields as
fractions, debtToEquity as a ratio.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "lse"
V3_URL = os.environ.get("LSE_V3_URL", "https://download.londonstrategicedge.com/v3").rstrip("/")
UNIVERSE_PATH = DATA_DIR / "universe.parquet"
_LOCK = threading.Lock()          # the key allows one download at a time
_frames: dict[str, tuple[float, pd.DataFrame]] = {}
_index: dict[str, tuple[float, dict[str, Any]]] = {}

# dataset -> (file, export params builder, max age days)
_COLLECTIONS: dict[str, tuple[str, Any, int]] = {
    "stock_fundamentals": ("stock_fundamentals.parquet", lambda today: {}, 7),
    "company_profiles": ("company_profiles.parquet", lambda today: {}, 7),
    "financial_reports_recent": ("financial_reports_recent.parquet",
                                 lambda today: {"from": (today - timedelta(days=45)).isoformat()}, 7),
    "financial_reports_fy": ("financial_reports_fy.parquet",
                             lambda today: {"from": (today - timedelta(days=480)).isoformat()}, 7),
    "dividends": ("dividends.parquet", lambda today: {"from": (today - timedelta(days=12 * 365)).isoformat()}, 3),
    "stock_splits": ("stock_splits.parquet", lambda today: {}, 7),
}


class LSEExportError(RuntimeError):
    pass


def _key() -> str:
    return os.environ.get("LSE_API_KEY", "").strip()


def enabled() -> bool:
    return bool(_key())


def _dataset_name(collection: str) -> str:
    return "financial_reports" if collection.startswith("financial_reports") else collection


def export_reference(collection: str, dest: Path, params: dict[str, Any], timeout: float = 900.0) -> Path:
    """Downloads one reference collection to `dest` (streamed file or prepared job)."""
    headers = {"X-API-Key": _key()}
    query = {"dataset": _dataset_name(collection), "format": "parquet", **params}
    deadline = time.time() + timeout
    with _LOCK, httpx.Client(timeout=300.0, headers=headers, follow_redirects=True) as client:
        while True:
            resp = client.get(f"{V3_URL}/reference/export", params=query)
            if resp.status_code == 429 and time.time() < deadline:
                wait = float(resp.headers.get("Retry-After", "5") or 5)
                time.sleep(min(max(wait, 2.0), 30.0))
                continue
            break
        if resp.status_code == 200:
            content = resp.content
        elif resp.status_code == 202:
            job = resp.json()
            job_id = job.get("job_id") or str(job.get("status_url", "")).rsplit("/", 1)[-1]
            status = job.get("status")
            while status not in ("ready", "failed", "error", "expired"):
                if time.time() > deadline:
                    raise LSEExportError(f"{collection}: export job timed out")
                time.sleep(3.0)
                status = client.get(f"{V3_URL}/jobs/{job_id}").json().get("status")
            if status != "ready":
                raise LSEExportError(f"{collection}: export job {status}")
            file_resp = client.get(f"{V3_URL}/jobs/{job_id}/file")
            if file_resp.status_code != 200:
                raise LSEExportError(f"{collection}: file HTTP {file_resp.status_code}")
            content = file_resp.content
        else:
            raise LSEExportError(f"{collection}: HTTP {resp.status_code} {resp.text[:160]}")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(content)
    tmp.replace(dest)
    return dest


def ensure(collection: str, force: bool = False) -> Path | None:
    """Path of a fresh local copy of `collection`; downloads when missing or stale. None when unavailable."""
    fname, params_fn, max_age = _COLLECTIONS[collection]
    path = DATA_DIR / fname
    fresh = path.exists() and (time.time() - path.stat().st_mtime) < max_age * 86400
    if fresh and not force:
        return path
    if not enabled():
        return path if path.exists() else None
    try:
        return export_reference(collection, path, params_fn(date.today()))
    except Exception as exc:
        logger.warning("LSE export %s failed (%s)%s", collection, exc, ": using stale copy" if path.exists() else "")
        return path if path.exists() else None


def frame(collection: str, columns: list[str] | None = None) -> pd.DataFrame:
    """In-process cached DataFrame of a collection (reloaded when the file changes)."""
    path = ensure(collection)
    if path is None:
        return pd.DataFrame()
    key = f"{collection}:{','.join(columns or [])}"
    mtime = path.stat().st_mtime
    hit = _frames.get(key)
    if hit and hit[0] == mtime:
        return hit[1]
    df = pd.read_parquet(path, columns=columns)
    _frames[key] = (mtime, df)
    return df


def rows_for(collection: str, symbol: str) -> list[dict[str, Any]] | None:
    """Rows of a symbol in a reference collection (lower-case keys). None when the collection is unavailable."""
    df = frame(collection)
    if df.empty or "symbol" not in df.columns:
        return None
    mtime = _frames[f"{collection}:"][0]
    hit = _index.get(collection)
    if not hit or hit[0] != mtime:
        hit = (mtime, df.groupby(df["symbol"].astype(str).str.upper()).indices)
        _index[collection] = hit
    pos = hit[1].get(symbol.upper())
    if pos is None:
        return []
    sub = df.iloc[pos]
    return [{str(k).lower(): v for k, v in r.items()} for r in sub.to_dict(orient="records")]


# ---------------------------------------------------------------------------
# Universe
# ---------------------------------------------------------------------------

_TTM_RATIOS = {
    "priceToEarningsRatioTTM": "trailingPE", "priceToBookRatioTTM": "priceToBook",
    "priceToSalesRatioTTM": "priceToSalesTrailing12Months", "priceToEarningsGrowthRatioTTM": "pegRatio",
    "forwardPriceToEarningsGrowthRatioTTM": "forwardPEG", "grossProfitMarginTTM": "grossMargins",
    "operatingProfitMarginTTM": "operatingMargins", "netProfitMarginTTM": "profitMargins",
    "ebitdaMarginTTM": "ebitdaMargins", "currentRatioTTM": "currentRatio", "quickRatioTTM": "quickRatio",
    "debtToEquityRatioTTM": "debtToEquity", "interestCoverageRatioTTM": "interestCoverage",
    "dividendYieldTTM": "dividendYield", "dividendPayoutRatioTTM": "payoutRatio",
    "priceToFreeCashFlowRatioTTM": "priceToFreeCashFlow",
}
_TTM_METRICS = {
    "marketCap": "marketCap", "returnOnEquityTTM": "returnOnEquity", "returnOnAssetsTTM": "returnOnAssets",
    "returnOnInvestedCapitalTTM": "returnOnInvestedCapital", "returnOnCapitalEmployedTTM": "returnOnCapitalEmployed",
    "evToEBITDATTM": "enterpriseToEbitda", "earningsYieldTTM": "earningsYield",
    "freeCashFlowYieldTTM": "freeCashFlowYield", "netDebtToEBITDATTM": "netDebtToEBITDA",
    "incomeQualityTTM": "incomeQuality", "stockBasedCompensationToRevenueTTM": "sbcToRevenue",
    "capexToRevenueTTM": "capexToRevenue",
}
_FY_RATIOS = {k.replace("TTM", ""): v for k, v in _TTM_RATIOS.items()}
_FY_METRICS = {k.replace("TTM", ""): v for k, v in _TTM_METRICS.items()}
_GROWTH = {"revenueGrowth": "revenueGrowth", "epsdilutedGrowth": "earningsGrowth",
           "threeYRevenueGrowthPerShare": "revenueGrowth3Y", "assetGrowth": "assetGrowth",
           "freeCashFlowGrowth": "freeCashFlowGrowth",
           "weightedAverageSharesDilutedGrowth": "shareIssuance"}
_US_EXCHANGES = {"NYSE", "NASDAQ", "AMEX", "US", "NYSEARCA", "BATS", "CBOE"}
_SUFFIX_CCY = {"L": "GBp", "TO": "CAD", "V": "CAD", "PA": "EUR", "DE": "EUR", "AS": "EUR", "MI": "EUR", "MC": "EUR",
               "BR": "EUR", "LS": "EUR", "HE": "EUR", "VI": "EUR", "IR": "EUR", "SW": "CHF", "ST": "SEK", "CO": "DKK",
               "OL": "NOK", "T": "JPY", "HK": "HKD", "AX": "AUD", "KS": "KRW", "NS": "INR", "TW": "TWD"}


def _json_table(rows: pd.DataFrame, mapping: dict[str, str]) -> pd.DataFrame:
    """Parses the JSON `data` column of financial_reports rows into the mapped columns, one row per symbol."""
    if rows.empty:
        return pd.DataFrame(columns=list(mapping.values()))
    rows = rows.sort_values("date").drop_duplicates("symbol", keep="last")
    parsed = [json.loads(d) if isinstance(d, str) else {} for d in rows["data"]]
    out = pd.DataFrame([{v: p.get(k) for k, v in mapping.items()} for p in parsed], index=rows["symbol"].to_numpy())
    return out.apply(pd.to_numeric, errors="coerce")


def _yoy_quarter_growth(fy: pd.DataFrame) -> pd.DataFrame:
    """Latest quarter vs the same quarter one year earlier (revenue, diluted EPS): growth fallback."""
    inc = fy[(fy["report_type"] == "income") & fy["period"].isin(["Q1", "Q2", "Q3", "Q4"])].copy()
    if inc.empty:
        return pd.DataFrame(columns=["revenueGrowth", "earningsGrowth"])
    parsed = [json.loads(d) if isinstance(d, str) else {} for d in inc["data"]]
    inc["revenue"] = pd.to_numeric([p.get("revenue") for p in parsed], errors="coerce")
    inc["eps"] = pd.to_numeric([p.get("epsDiluted") for p in parsed], errors="coerce")
    inc["date"] = pd.to_datetime(inc["date"])
    inc = inc.sort_values("date")
    last = inc.groupby("symbol").tail(1).set_index("symbol")
    prior = inc.merge(last[["date"]].rename(columns={"date": "last_date"}), left_on="symbol", right_index=True)
    gap = (prior["last_date"] - prior["date"]).dt.days
    prior = prior[(gap > 330) & (gap < 400)].groupby("symbol").tail(1).set_index("symbol")
    joined = last[["revenue", "eps"]].join(prior[["revenue", "eps"]], rsuffix="_prev", how="inner")
    out = pd.DataFrame(index=joined.index)
    out["revenueGrowth"] = joined["revenue"] / joined["revenue_prev"].where(joined["revenue_prev"] > 0) - 1.0
    out["earningsGrowth"] = (joined["eps"] - joined["eps_prev"]) / joined["eps_prev"].abs().where(joined["eps_prev"].abs() > 0)
    return out


_ECB_CCY = {"EUR", "JPY", "BGN", "CZK", "DKK", "GBP", "HUF", "PLN", "RON", "SEK", "CHF", "ISK", "NOK", "TRY", "AUD",
            "BRL", "CAD", "CNY", "HKD", "IDR", "ILS", "INR", "KRW", "MXN", "MYR", "NZD", "PHP", "SGD", "THB", "ZAR"}


def _fx_to_usd(currencies: set[str]) -> dict[str, float]:
    """USD per one unit of each currency (GBp handled as GBP / 100), from ECB reference rates."""
    try:
        from .decision_data import ecb_pairs
        majors = {("GBP" if c == "GBp" else c) for c in currencies if c and c != "USD"} & _ECB_CCY
        pairs = [f"{c}USD=X" for c in majors]
        fx = ecb_pairs(pairs, "6mo") if pairs else pd.DataFrame()
        last = {p[:3]: float(fx[p].dropna().iloc[-1]) for p in pairs if p in fx.columns and fx[p].notna().any()}
    except Exception as exc:
        logger.warning("FX for universe failed (%s): non-USD sizes left unconverted", exc)
        last = {}
    out = {"USD": 1.0}
    for c in currencies:
        if c == "GBp" and "GBP" in last:
            out[c] = last["GBP"] / 100.0
        elif c in last:
            out[c] = last[c]
        elif c in _APPROX_USD_PER:
            out[c] = _APPROX_USD_PER[c]
    return out


# Currencies the ECB does not publish. Only used to size companies (market cap / ADV filters), never to
# convert prices or returns: a few percent of error cannot move a company across a size threshold.
_APPROX_USD_PER = {"TWD": 1 / 32.0}
_ADR_PROFILES_PATH = Path(__file__).resolve().parent.parent / "data" / "reference" / "adr_profiles.json"


def _adr_profiles() -> dict[str, dict[str, str]]:
    try:
        return {k: v for k, v in json.loads(_ADR_PROFILES_PATH.read_text()).items() if not k.startswith("_")}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _to_capitalis_symbol(symbol: str, exchange: str | None) -> str:
    """LSE spelling -> Yahoo-style ticker used across Capitalis (US share classes BRK.B -> BRK-B)."""
    s = symbol.strip().upper()
    if "." in s and (exchange.upper() if isinstance(exchange, str) else "") in _US_EXCHANGES:
        root, suf = s.rsplit(".", 1)
        if suf in ("A", "B", "C"):
            return f"{root}-{suf}"
    return s


def build_universe(force: bool = False) -> pd.DataFrame:
    """One row per listed company: identity, size, liquidity, valuation, quality, leverage, growth."""
    if UNIVERSE_PATH.exists() and not force:
        age = time.time() - UNIVERSE_PATH.stat().st_mtime
        inputs = [DATA_DIR / _COLLECTIONS[c][0] for c in ("financial_reports_recent", "stock_fundamentals")]
        if age < 86400 and all(p.exists() and p.stat().st_mtime <= UNIVERSE_PATH.stat().st_mtime for p in inputs):
            return pd.read_parquet(UNIVERSE_PATH)

    sf = frame("stock_fundamentals")
    cp = frame("company_profiles")
    recent = frame("financial_reports_recent")
    fy = frame("financial_reports_fy")
    if recent.empty and fy.empty:
        raise LSEExportError("No LSE financial reports available.")

    ttm = recent[recent["period"] == "TTM"]
    ratios = _json_table(ttm[ttm["report_type"] == "ratios"], _TTM_RATIOS)
    metrics = _json_table(ttm[ttm["report_type"] == "metrics"], _TTM_METRICS)
    base = ratios.join(metrics, how="outer")
    base["fundamentals_basis"] = "TTM"

    # FY fallback for companies without TTM rows (continental Europe, Asia large caps)
    if not fy.empty:
        fy_r = fy[(fy["period"] == "FY") & fy["report_type"].isin(["ratios", "metrics"]) & ~fy["symbol"].isin(base.index)]
        if not fy_r.empty:
            fyr = _json_table(fy_r[fy_r["report_type"] == "ratios"], _FY_RATIOS).join(
                _json_table(fy_r[fy_r["report_type"] == "metrics"], _FY_METRICS), how="outer")
            fyr["fundamentals_basis"] = "FY"
            base = pd.concat([base, fyr])
        growth = _json_table(fy[(fy["report_type"] == "growth") & (fy["period"] == "FY")], _GROWTH)
        qyoy = _yoy_quarter_growth(fy)
        growth = growth.combine_first(qyoy)
        base = base.join(growth, how="left")
    for col in _GROWTH.values():
        if col not in base.columns:
            base[col] = np.nan

    ident = pd.DataFrame(index=base.index)
    if not sf.empty:
        s = sf.drop_duplicates("symbol", keep="last").set_index("symbol")
        for src, dst in (("name", "longName"), ("exchange", "exchange"), ("currency", "currency"), ("sector", "sector"),
                         ("industry", "industry"), ("country", "country"), ("beta", "beta"),
                         ("current_price", "currentPrice"), ("revenue_ttm", "revenueTTM"),
                         ("market_cap", "marketCapNow")):
            ident[dst] = s[src].reindex(ident.index) if src in s.columns else np.nan
    if not cp.empty:
        p = cp.drop_duplicates("symbol", keep="last").set_index("symbol")
        for src, dst in (("company_name", "longName"), ("exchange", "exchange"), ("currency", "currency"),
                         ("sector", "sector"), ("industry", "industry"), ("country", "country"), ("beta", "beta"),
                         ("price", "currentPrice"), ("average_volume", "averageVolume"), ("isin", "isin"),
                         ("is_etf", "is_etf"), ("is_fund", "is_fund"), ("is_adr", "is_adr"),
                         ("is_actively_trading", "is_actively_trading")):
            if src in p.columns:
                v = p[src].reindex(ident.index)
                ident[dst] = v if dst not in ident.columns else ident[dst].where(ident[dst].notna(), v)
    # US-listed ADRs covered by financial_reports but missing an LSE profile (most Asian ADRs)
    profiles = _adr_profiles()
    for sym, prof in profiles.items():
        if sym in ident.index:
            for col, val in prof.items():
                if col in ("override", "marketCapCurrency"):
                    continue
                if col not in ident.columns:
                    ident[col] = np.nan
                if prof.get("override") or pd.isna(ident.at[sym, col]):
                    ident.at[sym, col] = val
    # Financial statements (and therefore marketCap) are in the reporting currency, which differs from the
    # quote currency for ADRs (TSM: TWD, TM: JPY) and some foreign listings (NVO: DKK).
    rep = pd.concat([recent, fy])[["symbol", "date", "reported_currency"]].dropna(subset=["reported_currency"])
    rep_ccy = rep.sort_values("date").drop_duplicates("symbol", keep="last").set_index("symbol")["reported_currency"]
    base["reportCurrency"] = rep_ccy.reindex(base.index)
    for sym, prof in profiles.items():
        if prof.get("marketCapCurrency") and sym in base.index:
            base.at[sym, "reportCurrency"] = prof["marketCapCurrency"]
    uni = ident.join(base, how="left")

    for c in ("beta", "currentPrice", "averageVolume", "revenueTTM", "marketCapNow"):
        if c in uni.columns:
            uni[c] = pd.to_numeric(uni[c], errors="coerce")

    # FY-basis multiples are struck at the fiscal year-end price: rescale them by current / FY-end market cap.
    uni["valuation_rescaled"] = False
    if "marketCapNow" in uni.columns:
        fy_rows = (uni["fundamentals_basis"] == "FY") & (uni["marketCapNow"] > 0) & (uni["marketCap"] > 0)
        scale = (uni["marketCapNow"] / uni["marketCap"]).where(fy_rows)
        for c in ("trailingPE", "priceToBook", "priceToSalesTrailing12Months", "priceToFreeCashFlow", "pegRatio",
                  "enterpriseToEbitda"):
            uni[c] = uni[c].where(~fy_rows, uni[c] * scale)
        for c in ("earningsYield", "freeCashFlowYield", "dividendYield"):
            uni[c] = uni[c].where(~fy_rows, uni[c] / scale)
        uni.loc[fy_rows, "marketCap"] = uni.loc[fy_rows, "marketCapNow"]
        uni.loc[fy_rows, "valuation_rescaled"] = True
    for c in ("is_etf", "is_fund", "is_adr", "is_actively_trading"):
        uni[c] = pd.to_numeric(uni[c], errors="coerce") if c in uni.columns else np.nan
    # Hygiene: a company profile (sector) marks a real common stock. Rows without one are CDRs, preferreds,
    # notes, units or delisted lines that share the parent's market cap.
    uni = uni[(uni["is_etf"] != 1) & (uni["is_fund"] != 1) & (uni["is_actively_trading"] != 0) & uni["sector"].notna()]

    suffix = pd.Series(uni.index, index=uni.index).str.extract(r"\.([A-Z]{1,3})$")[0]
    inferred = suffix.map(_SUFFIX_CCY)
    uni["currency"] = uni["currency"].where(uni["currency"].notna(), inferred)
    uni["currency"] = uni["currency"].where(uni["currency"].notna() | suffix.notna(), "USD")
    fx = _fx_to_usd(set(uni["currency"].dropna().unique()) | set(uni["reportCurrency"].dropna().unique()))
    # market cap is in major units of the reporting currency; price and volume are in quote units
    major = uni["reportCurrency"].where(uni["reportCurrency"].notna(), uni["currency"].replace({"GBp": "GBP"}))
    fx_major = major.map(lambda c: fx.get(c, fx.get("GBp", np.nan) * 100 if c == "GBP" else np.nan))
    fx_quote = uni["currency"].map(fx)
    uni["marketCapUSD"] = uni["marketCap"] * fx_major
    uni["avgDollarVolumeM"] = uni["averageVolume"] * uni["currentPrice"] * fx_quote / 1e6

    from .lse_client import _ISO2_COUNTRY
    uni["country"] = uni["country"].map(
        lambda c: _ISO2_COUNTRY.get(c.upper(), c) if isinstance(c, str) and len(c) == 2 else c)
    uni.index = [_to_capitalis_symbol(s, e) for s, e in zip(uni.index, uni["exchange"])]
    uni.index.name = "symbol"
    uni = uni[~uni.index.duplicated(keep="first")].reset_index()
    uni["shortName"] = uni["longName"]
    uni["fundamentals_as_of"] = date.today().isoformat()
    uni["data_source"] = "lse"
    uni = uni.replace([np.inf, -np.inf], np.nan)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    uni.to_parquet(UNIVERSE_PATH, index=False)
    logger.info("LSE universe built: %d companies (%d with TTM)", len(uni), int((uni["fundamentals_basis"] == "TTM").sum()))
    return uni
