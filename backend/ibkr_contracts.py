"""
Interactive Brokers tradability registry.

- US exchange listings (NYSE, NASDAQ, AMEX, NYSE Arca, Cboe BZX): every NMS security is routable at IBKR,
  so a common stock or ETF listed there is tradable by construction (basis "us_listed").
- Any other listing (LSE, TSX, Euronext, Xetra, BME, Borsa Italiana, SIX, Nasdaq Nordic, ASX, TSE, HKEX):
  verified contract by contract through IBKR contract search (conid, IBKR exchange, symbol) and stored in
  data/ibkr/contracts.json (basis "verified").
- OTC / Pink sheets (LVMUY style ADRs) and unverified non-US listings are not assumed tradable.

The backend has no live IBKR session (the broker router is mocked): verifications are posted to the
registry by an agent that has IBKR access (Claude with the IBKR connector) or entered by the user.
"""

from __future__ import annotations

import json
import threading
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "data" / "ibkr" / "contracts.json"
_LOCK = threading.Lock()

US_NMS_EXCHANGES = {"NYSE", "NASDAQ", "AMEX", "NYSEARCA", "ARCA", "BATS", "CBOE", "NYSE ARCA", "NYSEAMERICAN", "US"}
OTC_EXCHANGES = {"OTC", "PNK", "PINK", "OTCQX", "OTCQB", "OTCMKTS", "VALUE"}

# Yahoo suffix -> IBKR exchange codes accepted as the same listing
SUFFIX_TO_IBKR: dict[str, set[str]] = {
    "L": {"LSE", "LSEETF"}, "IL": {"LSEIOB1"}, "TO": {"TSE"}, "V": {"VENTURE"}, "PA": {"SBF"}, "AS": {"AEB"},
    "BR": {"ENEXT.BE"}, "LS": {"BVL"}, "DE": {"IBIS", "IBIS2", "FWB", "FWB2", "GETTEX"}, "F": {"FWB", "FWB2"},
    "MC": {"BM"}, "MI": {"BVME", "BVME.ETF"}, "SW": {"EBS"}, "ST": {"SFB"}, "CO": {"CPH"}, "HE": {"HEX"},
    "OL": {"OSE"}, "VI": {"VSE"}, "IR": {"ISED"}, "AX": {"ASX"}, "T": {"TSEJ"}, "HK": {"SEHK"},
}


def load() -> dict[str, dict[str, Any]]:
    try:
        return json.loads(REGISTRY_PATH.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def record(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Upserts verifications: {ticker, available, conid?, exchange?, symbol?, description?, currency?}."""
    with _LOCK:
        reg = load()
        today = date.today().isoformat()
        for e in entries:
            t = str(e["ticker"]).strip().upper()
            exchange = str(e.get("exchange") or "").upper() or None
            suffix = t.rsplit(".", 1)[1] if "." in t else ""
            if e.get("available") and suffix in SUFFIX_TO_IBKR and exchange and exchange not in SUFFIX_TO_IBKR[suffix]:
                raise ValueError(f"{t}: IBKR exchange {exchange} is not the {suffix} listing")
            reg[t] = {
                "available": bool(e.get("available")),
                "conid": e.get("conid"),
                "exchange": exchange,
                "symbol": e.get("symbol"),
                "description": e.get("description"),
                "currency": e.get("currency"),
                "verified_at": today,
                "source": e.get("source", "ibkr_contract_search"),
            }
        REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
        REGISTRY_PATH.write_text(json.dumps(reg, indent=2, sort_keys=True))
        return reg


def availability(tickers: list[str], exchange_of: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    """
    ticker -> {available: True | False | None, basis, conid}. None = unknown (needs an IBKR verification).
    `exchange_of` gives the listing exchange (LSE profiles / vault catalog). A plain ticker is admitted only
    when its US NMS listing is confirmed there: an unknown listing is not assumed tradable.
    """
    reg = load()
    exchange_of = {k.upper(): (v or "").upper() for k, v in (exchange_of or {}).items() if isinstance(v, str)}
    out: dict[str, dict[str, Any]] = {}
    for raw in tickers:
        t = raw.strip().upper()
        if t in reg:
            r = reg[t]
            out[t] = {"available": r["available"], "basis": "verified", "conid": r.get("conid"),
                      "exchange": r.get("exchange")}
            continue
        if t.startswith("^") or t.endswith("=X"):
            out[t] = {"available": False, "basis": "not_a_security", "conid": None, "exchange": None}
            continue
        listed = exchange_of.get(t, "")
        if listed in OTC_EXCHANGES:
            out[t] = {"available": None, "basis": "otc_unverified", "conid": None, "exchange": listed}
        elif "." not in t or t.rsplit(".", 1)[1] in ("A", "B", "C"):
            if listed in US_NMS_EXCHANGES:
                out[t] = {"available": True, "basis": "us_listed", "conid": None, "exchange": listed}
            elif not listed and len(t) == 5 and t[-1] in ("Y", "F"):
                # 5-letter tickers ending in Y (ADR) or F (foreign ordinary) are OTC by convention
                out[t] = {"available": None, "basis": "otc_unverified", "conid": None, "exchange": None}
            else:
                out[t] = {"available": None, "basis": "unverified", "conid": None, "exchange": listed or None}
        else:
            out[t] = {"available": None, "basis": "unverified", "conid": None, "exchange": listed or None}
    return out
