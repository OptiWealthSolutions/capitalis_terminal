"""
Fama-French factor returns (Ken French Data Library), daily, decimal units.

Regions: US (CRSP), Europe, North America, Developed (Bloomberg-based, USD returns).
Files are cached under data/factors/ and refreshed when older than REFRESH_DAYS.
The library publishes with a lag (about one month): estimation windows end at the last factor date.
"""

from __future__ import annotations

import io
import logging
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import requests

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[3]
CACHE_DIR = ROOT / "data" / "factors"
BASE_URL = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp"
REFRESH_DAYS = 20

FACTORS = ["MKT", "SMB", "HML", "RMW", "CMA", "MOM"]

_FILES: dict[str, tuple[str, str]] = {
    "US": ("F-F_Research_Data_5_Factors_2x3_daily_CSV", "F-F_Momentum_Factor_daily_CSV"),
    "Europe": ("Europe_5_Factors_Daily_CSV", "Europe_Mom_Factor_Daily_CSV"),
    "North_America": ("North_America_5_Factors_Daily_CSV", "North_America_Mom_Factor_Daily_CSV"),
    "Developed": ("Developed_5_Factors_Daily_CSV", "Developed_Mom_Factor_Daily_CSV"),
}

_EUROPE_SUFFIXES = {"PA", "DE", "F", "AS", "MI", "MC", "BR", "LS", "HE", "VI", "IR", "SW", "ST", "CO", "OL", "L", "IL", "WA"}
_NORTH_AMERICA_SUFFIXES = {"TO", "V", "NE"}


def region_for(ticker: str) -> str:
    """Factor region of a listing. Plain tickers (US listings, ADRs included) use US factors."""
    t = ticker.strip().upper()
    if "." not in t:
        return "US"
    suffix = t.rsplit(".", 1)[1]
    if suffix in ("A", "B", "C"):          # share classes written BRK.B
        return "US"
    if suffix in _EUROPE_SUFFIXES:
        return "Europe"
    if suffix in _NORTH_AMERICA_SUFFIXES:
        return "North_America"
    return "Developed"


def _parse_ff_csv(text: str) -> pd.DataFrame:
    """Parses a Ken French CSV: first header line holding factor names, then YYYYMMDD rows."""
    lines = text.splitlines()
    header_idx = next(i for i, l in enumerate(lines) if l.strip().startswith(",") and any(c.isalpha() for c in l))
    cols = [c.strip() for c in lines[header_idx].split(",")[1:]]
    rows = []
    for line in lines[header_idx + 1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2 or not (len(parts[0]) == 8 and parts[0].isdigit()):
            if rows:
                break          # end of the daily block (annual blocks or copyright follow)
            continue
        rows.append(parts[: len(cols) + 1])
    frame = pd.DataFrame(rows, columns=["date"] + cols)
    frame["date"] = pd.to_datetime(frame["date"], format="%Y%m%d")
    frame = frame.set_index("date").apply(pd.to_numeric, errors="coerce")
    frame = frame.mask(frame <= -99.99)
    return frame / 100.0


def _download(name: str) -> pd.DataFrame:
    url = f"{BASE_URL}/{name}.zip"
    resp = requests.get(url, timeout=60)
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        member = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
        return _parse_ff_csv(zf.read(member).decode("latin-1"))


def _cached(name: str, max_age_days: int) -> pd.DataFrame:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{name}.parquet"
    fresh = path.exists() and (time.time() - path.stat().st_mtime) < max_age_days * 86400
    if fresh:
        return pd.read_parquet(path)
    try:
        frame = _download(name)
        frame.to_parquet(path)
        return frame
    except Exception as exc:
        if path.exists():
            logger.warning("factors: refresh of %s failed (%s), using cached copy", name, exc)
            return pd.read_parquet(path)
        raise


def load_factors(region: str = "US", max_age_days: int = REFRESH_DAYS) -> pd.DataFrame:
    """Daily factor returns with columns MKT, SMB, HML, RMW, CMA, MOM, RF (decimals)."""
    if region not in _FILES:
        raise ValueError(f"Unknown factor region {region!r}.")
    five, mom = (_cached(n, max_age_days) for n in _FILES[region])
    five = five.rename(columns={"Mkt-RF": "MKT"})
    mom = mom.rename(columns={mom.columns[0]: "MOM"})
    out = five.join(mom[["MOM"]], how="inner")
    return out[FACTORS + ["RF"]].dropna()


def to_weekly(daily: pd.DataFrame, anchor: str = "W-WED") -> pd.DataFrame:
    """Compounds daily simple returns into weekly returns (Wednesday close reduces cross-market asynchronicity)."""
    return (1.0 + daily).resample(anchor).prod(min_count=1) - 1.0


def long_run_premia(region: str = "US", start: str | None = None, end: pd.Timestamp | None = None) -> pd.Series:
    """
    Annualized arithmetic mean of each factor over the available history (up to `end`, never after:
    no look-ahead in walk-forward use). Raw estimates: haircuts are applied by the caller.
    """
    f = load_factors(region)
    if start:
        f = f.loc[start:]
    if end is not None:
        f = f.loc[:end]
    return f[FACTORS].mean() * 252.0


def current_rf(region: str = "US") -> float:
    """Annualized risk-free rate from the last 21 factor days."""
    f = load_factors(region)
    return float(f["RF"].iloc[-21:].mean() * 252.0)
