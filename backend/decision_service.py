"""
Decision engine service layer: resolves user-scoped inputs (portfolios, mandate, scorer
universe, qualitative reports, execution state, market data) and calls the pure engine.
Routers stay thin; the engine stays free of DB/HTTP.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import math
import sys
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core import config as settings
from src.pf_engine.decision.action_plan import (
    ActionPlanInput,
    ExecutionState,
    MandateParams,
    QualSignal,
    build_action_plan,
)
from src.pf_engine.decision.diversification import statman_analysis
from src.pf_engine.decision.household import HouseholdPortfolio, build_household_view
from src.pf_engine.decision.market_data import MarketSnapshot, load_market_snapshot
from src.pf_engine.decision.risk import diversification_ratio, effective_number_of_bets, ledoit_wolf_cov
from src.pf_engine.qualitative.prompt import build_brief
from src.pf_engine.qualitative.schema import QualReport
from src.pf_engine.qualitative.scoring import assess_report, sanitize_report

from . import decision_store as store
from .cache.memory_cache import MARKET_DATA_TTL, cache
from .database import db_context
from .routers.portfolio import _PF_DB_PATH, _TRACKER_DB_PATH, _YFINANCE_TICKER_MAP
from .schemas.decision import ActionPlanRequest, Mandate
from . import decision_data, lse_client
from .decision_data import decision_downloader
from .yf_safe import safe_ticker_fast_info

logger = logging.getLogger(__name__)

MAX_UNIVERSE = 200
_CCY_TTL = 7 * 24 * 3600

_QUANT_CONTEXT_COLS = [
    "longName", "Sector", "Industry", "Country", "marketCap", "trailingPE", "forwardPE", "priceToBook",
    "grossMargins", "operatingMargins", "profitMargins", "revenueGrowth", "earningsGrowth",
    "returnOnEquity", "debtToEquity", "F_Score", "Total_Score", "CAGR", "Vol_Ann", "Sharpe", "MDD",
]


def _norm(t: str) -> str:
    t = str(t).strip().upper()
    return _YFINANCE_TICKER_MAP.get(t, t)


# ---------------------------------------------------------------------------
# Scorer universe (global file, read-only)
# ---------------------------------------------------------------------------

def scorer_frame() -> pd.DataFrame:
    path = Path(settings.FINAL_SCORED_PATH)
    if not path.exists():
        return pd.DataFrame()
    key = f"decision:scorer:{path.stat().st_mtime_ns}"
    df = cache.get(key)
    if df is None:
        try:
            # Malformed rows (observed in scorer output) are skipped instead of discarding the universe.
            df = pd.read_csv(path, on_bad_lines="skip")
        except Exception as exc:
            logger.warning("decision: scorer file unreadable: %s", exc)
            return pd.DataFrame()
        if "Ticker" not in df.columns:
            return pd.DataFrame()
        df["Ticker"] = df["Ticker"].astype(str).map(_norm)
        df = df.drop_duplicates("Ticker").set_index("Ticker")
        cache.set(key, df, ttl=3600)
    return df


def quant_context(ticker: str) -> tuple[str | None, dict[str, Any]]:
    df = scorer_frame()
    t = _norm(ticker)
    if df.empty or t not in df.index:
        return None, {}
    row = df.loc[t]
    ctx = {}
    for c in _QUANT_CONTEXT_COLS:
        if c in row.index:
            v = row[c]
            if isinstance(v, float) and not math.isfinite(v):
                continue
            if pd.notna(v):
                ctx[c] = round(float(v), 4) if isinstance(v, (int, float)) else str(v)
    name = ctx.pop("longName", None)
    return (str(name) if name else None), ctx


# ---------------------------------------------------------------------------
# Portfolios (strictly scoped by user_id)
# ---------------------------------------------------------------------------

def list_user_portfolios(user_id: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    with db_context(_TRACKER_DB_PATH) as conn:
        rows = conn.execute(
            "SELECT id, name, data FROM tracker_portfolios WHERE user_id = ? ORDER BY created_at DESC", (user_id,)
        ).fetchall()
    for r in rows:
        positions = json.loads(r["data"] or "{}").get("positions", [])
        out.append({"ref": f"tracker:{r['id']}", "id": r["id"], "name": r["name"], "kind": "tracker",
                    "n_positions": len(positions)})
    with db_context(_PF_DB_PATH) as conn:
        rows = conn.execute(
            "SELECT id, name, tickers FROM portfolios WHERE user_id = ? ORDER BY created_at DESC", (user_id,)
        ).fetchall()
    for r in rows:
        out.append({"ref": f"saved:{r['id']}", "id": r["id"], "name": r["name"], "kind": "saved",
                    "n_positions": len(json.loads(r["tickers"]))})
    return out


def parse_ref(ref: str) -> tuple[str | None, str]:
    """'tracker:<id>' | 'saved:<id>' -> (kind, id). Ids collide across the two tables, the prefix disambiguates."""
    kind, sep, pid = ref.partition(":")
    if sep and kind in ("tracker", "saved") and pid:
        return kind, pid
    return None, ref


def load_portfolio(user_id: str, ref: str) -> dict[str, Any]:
    kind, portfolio_id = parse_ref(ref)
    row = None
    if kind in (None, "tracker"):
        with db_context(_TRACKER_DB_PATH) as conn:
            row = conn.execute(
                "SELECT id, name, data FROM tracker_portfolios WHERE user_id = ? AND id = ?", (user_id, portfolio_id)
            ).fetchone()
    if row:
        holdings: dict[str, float] = {}
        entries: dict[str, dict] = {}
        tickers: list[str] = []
        for p in json.loads(row["data"] or "{}").get("positions", []):
            t = _norm(p.get("ticker", ""))
            if not t:
                continue
            tickers.append(t)
            q = float(p.get("shares", 0.0) or 0.0)
            if q > 0:
                prev = holdings.get(t, 0.0)
                holdings[t] = prev + q
                px_in = float(p.get("entry_price") or 0.0)
                if px_in > 0:   # share-weighted average cost across lots, earliest entry date
                    e = entries.get(t)
                    cost = (e["entry_price"] * prev if e else 0.0) + px_in * q
                    dates = [d for d in (e.get("entry_date") if e else None, p.get("entry_date")) if d]
                    entries[t] = {"entry_price": cost / (prev + q), "entry_date": min(dates) if dates else None}
        return {"ref": f"tracker:{row['id']}", "id": row["id"], "name": row["name"], "kind": "tracker",
                "holdings": holdings, "entries": entries, "tickers": list(dict.fromkeys(tickers)), "capital": None}

    if kind in (None, "saved"):
        with db_context(_PF_DB_PATH) as conn:
            row = conn.execute(
                "SELECT id, name, tickers, capital FROM portfolios WHERE user_id = ? AND id = ?", (user_id, portfolio_id)
            ).fetchone()
    if row:
        return {"ref": f"saved:{row['id']}", "id": row["id"], "name": row["name"], "kind": "saved", "holdings": {},
                "tickers": [_norm(t) for t in json.loads(row["tickers"])], "capital": float(row["capital"])}
    raise HTTPException(status_code=404, detail="Portfolio not found.")


# ---------------------------------------------------------------------------
# Market data
# ---------------------------------------------------------------------------

# Suffix inference is reliable except London, where lines quote in GBp OR USD (ETFs).
# Only those are resolved through the provider, to stay far below Yahoo rate limits.
_AMBIGUOUS_SUFFIXES = (".L", ".IL")


def _resolve_currencies(tickers: list[str], overrides: dict[str, str]) -> dict[str, str]:
    out = {k.upper(): v for k, v in overrides.items()}
    todo = []
    for t in tickers:
        if t in out or not t.endswith(_AMBIGUOUS_SUFFIXES):
            continue
        hit = cache.get(f"decision:ccy:{t}")
        if hit:
            out[t] = hit
        else:
            todo.append(t)
    if todo:
        try:
            from . import lse_fundamentals
            for coll in ("stock_fundamentals", "company_profiles"):
                f = lse_fundamentals.frame(coll, columns=["symbol", "currency"])
                if not f.empty:
                    ccy_map = dict(zip(f["symbol"].astype(str).str.upper(), f["currency"]))
                    for t in list(todo):
                        ccy = ccy_map.get(t.upper())
                        if isinstance(ccy, str) and ccy.strip():
                            out[t] = ccy.strip()
                            cache.set(f"decision:ccy:{t}", out[t], ttl=_CCY_TTL)
                            todo.remove(t)
        except Exception:
            pass
    if todo:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(todo))) as pool:
            infos = dict(zip(todo, pool.map(lambda x: safe_ticker_fast_info(x, timeout=8), todo)))
        for t, info in infos.items():
            ccy = (info or {}).get("currency")
            if ccy:
                out[t] = ccy
                cache.set(f"decision:ccy:{t}", ccy, ttl=_CCY_TTL)
    return out


def market_snapshot(tickers: list[str], base_currency: str, overrides: dict[str, str] | None = None) -> MarketSnapshot:
    tickers = sorted(set(_norm(t) for t in tickers if t))
    if not tickers:
        raise HTTPException(status_code=422, detail="Empty universe.")
    key = f"decision:snap:{base_currency}:{date.today().isoformat()}:{hash((tuple(tickers), tuple(sorted((overrides or {}).items()))))}"
    snap = cache.get(key)
    if snap is None:
        ccy = _resolve_currencies(tickers, overrides or {})
        snap = load_market_snapshot(tickers, decision_downloader, base_currency=base_currency, period="2y", currency_of=ccy)
        degraded = len(snap.missing) > 0.2 * len(tickers)
        if not degraded and not any(r.startswith("fx_unavailable") for r in snap.missing.values()):
            cache.set(key, snap, ttl=MARKET_DATA_TTL)
    return snap


def _require_priced(snap: MarketSnapshot, holdings: dict[str, float]) -> None:
    """A held line without FX/price would silently shrink portfolio value and corrupt every order."""
    broken = sorted(t for t in holdings if snap.missing.get(t, "") == "no_data" or
                    snap.missing.get(t, "").startswith(("fx_unavailable", "stale_data")))
    if broken:
        raise HTTPException(
            status_code=503,
            detail=(f"No fresh market data for held line(s) {', '.join(broken)}: provider rate limit, stale "
                    f"fallback series or invalid ticker. Set LSE_API_KEY (primary provider), retry later, "
                    f"or fix the ticker in the tracker."),
        )


# ---------------------------------------------------------------------------
# Qualitative signals
# ---------------------------------------------------------------------------

def qual_signals(user_id: str, tickers: list[str], max_age_days: int, today: date) -> dict[str, QualSignal]:
    reports = store.latest_qual_reports(user_id, tickers)
    out: dict[str, QualSignal] = {}
    for t, r in reports.items():
        rep = r["report"]
        as_of = date.fromisoformat(r["as_of"])
        fresh = (today - as_of).days <= max_age_days
        out[t] = QualSignal(
            composite=r["composite"],
            accepted=bool(r["accepted"]) and fresh,
            veto=bool(r["veto"]),   # veto survives staleness: exclusion is the conservative side
            veto_reasons=r["assessment"].get("veto_reasons", []),
            as_of=as_of,
            thesis=rep.get("thesis", ""),
            kill_criteria=rep.get("kill_criteria", []),
        )
    return out


def ingest_report(user_id: str, report: QualReport, today: date) -> dict[str, Any]:
    report, dropped = sanitize_report(report, today)
    assessment = assess_report(report, today)
    assessment.issues = dropped + assessment.issues
    rid = store.insert_qual_report(
        user_id=user_id,
        ticker=report.ticker,
        as_of=report.as_of,
        provider=report.provider,
        model=report.model,
        composite=assessment.composite,
        accepted=assessment.accepted,
        veto=assessment.veto,
        assessment=assessment.to_dict(),
        payload=report.model_dump(mode="json"),
    )
    return {"id": rid, "ticker": report.ticker, "assessment": assessment.to_dict()}


def research_brief(ticker: str, today: date) -> dict[str, Any]:
    name, ctx = quant_context(ticker)
    return build_brief(_norm(ticker), name, ctx, today)


# ---------------------------------------------------------------------------
# Action plan
# ---------------------------------------------------------------------------

def _mandate_params(m: Mandate) -> MandateParams:
    fields = MandateParams.__dataclass_fields__
    return MandateParams(**{k: v for k, v in m.model_dump().items() if k in fields})


def _countries(scorer: pd.DataFrame, universe: list[str]) -> pd.Series:
    """Registered-office country: scorer file first, LSE catalog as fallback (PEA eligibility)."""
    base = scorer["Country"].dropna() if "Country" in scorer.columns else pd.Series(dtype=object)
    out = {t: base[t] for t in universe if t in base.index}
    if lse_client.enabled():
        for t in universe:
            if t not in out:
                try:
                    c = lse_client.country_of(t)
                except lse_client.LSEError:
                    break
                if c:
                    out[t] = c
    return pd.Series(out, dtype=object)


def exchange_of(tickers: list[str]) -> dict[str, str]:
    """
    Listing exchange per ticker from the raw LSE reference collections (profiles, fundamentals), then the
    LSE vault catalog for US stocks / ETFs (SPY, GLD...). Unknown stays absent: never assumed US-listed.
    """
    out: dict[str, str] = {}
    try:
        from . import lse_fundamentals
        for coll in ("company_profiles", "stock_fundamentals"):
            f = lse_fundamentals.frame(coll, columns=["symbol", "exchange"])
            for sym, ex in zip(f["symbol"], f["exchange"]):
                if isinstance(sym, str) and isinstance(ex, str) and ex:
                    out.setdefault(lse_fundamentals._to_capitalis_symbol(sym, ex), ex.upper())
    except Exception as exc:
        logger.info("exchange_of: LSE collections unavailable (%s)", exc)
    missing = [t for t in tickers if t not in out and "." not in t]
    if missing and lse_client.enabled():
        try:
            idx = lse_client._index()
            for t in missing:
                sym = lse_client.resolve_symbol(t)
                if sym and str(idx.get(sym, {}).get("dataset", "")).lower() in ("stocks", "etf"):
                    out[t] = "US"
        except Exception as exc:
            logger.info("exchange_of: LSE catalog unavailable (%s)", exc)
    return {t: out[t] for t in tickers if t in out}


def _ibkr_blocked(tickers: list[str]) -> dict[str, str]:
    """Tickers not confirmed tradable at Interactive Brokers (new buys blocked, holdings frozen)."""
    from . import ibkr_contracts
    avail = ibkr_contracts.availability(tickers, exchange_of(tickers))
    return {t: f"ibkr_{a['basis']}" for t, a in avail.items() if a["available"] is not True}


def _universe(pf: dict[str, Any], m: Mandate) -> list[str]:
    cands = list(pf["holdings"]) + pf["tickers"] + list(m.target_weights) + m.candidates
    if m.use_scorer_universe and m.scorer_top_k > 0:
        df = scorer_frame()
        if not df.empty and "Total_Score" in df.columns:
            cands += list(df["Total_Score"].astype(float).sort_values(ascending=False).head(m.scorer_top_k).index)
    return list(dict.fromkeys(_norm(t) for t in cands))[:MAX_UNIVERSE]


def compute_action_plan(user_id: str, ref: str, req: ActionPlanRequest, allow_commit: bool) -> dict[str, Any]:
    pf = load_portfolio(user_id, ref)
    portfolio_id = pf["ref"]
    row = store.get_mandate(user_id, portfolio_id)
    if not row:
        raise HTTPException(status_code=404, detail="No mandate for this portfolio. Create one first.")
    m = Mandate(**row["mandate"])

    cash = req.cash_override if req.cash_override is not None else m.cash_balance
    if req.add_contribution:
        cash += m.monthly_contribution
    if pf["kind"] == "saved" and not pf["holdings"] and cash <= 0 and pf["capital"]:
        cash = pf["capital"]
    if not pf["holdings"] and cash <= 0:
        raise HTTPException(status_code=422, detail="Portfolio has no priced holdings and no cash. Set mandate.cash_balance.")

    universe = _universe(pf, m)
    bench = m.benchmark.upper()
    snap = market_snapshot(universe + [bench], m.base_currency, m.currency_overrides)
    _require_priced(snap, pf["holdings"])
    df = scorer_frame()
    today = date.today()
    bench_returns = snap.log_returns()[bench] if bench in snap.prices.columns else None
    buy_blocked = _ibkr_blocked(universe) if m.require_ibkr else {}
    exec_rows = store.active_execution_plans(user_id, portfolio_id)

    inp = ActionPlanInput(
        portfolio_id=pf["ref"],
        portfolio_name=pf["name"],
        mandate=_mandate_params(m),
        holdings=pf["holdings"],
        cash=float(cash),
        candidates=universe,
        core=pf["tickers"],
        snapshot=snap,
        today=today,
        scores=df["Total_Score"].astype(float) if "Total_Score" in df.columns else pd.Series(dtype=float),
        sectors=df["Sector"] if "Sector" in df.columns else pd.Series(dtype=object),
        countries=_countries(df, universe),
        qual=qual_signals(user_id, universe, m.qual_max_age_days, today),
        execution_state={
            t: ExecutionState(date.fromisoformat(r["started_at"][:10]), float(r["anchor_price_local"]))
            for t, r in exec_rows.items()
        },
        last_risky_target=row["last_risky_target"],
        benchmark_returns=bench_returns,
        style_premia=df["FF_StylePremium"].astype(float) if "FF_StylePremium" in df.columns else pd.Series(dtype=float),
        model_expected_returns=df["FF_ExpRet"].astype(float) if "FF_ExpRet" in df.columns else pd.Series(dtype=float),
        buy_blocked=buy_blocked,
        entries=pf.get("entries", {}),
    )
    inp.candidates = [t for t in inp.candidates if t != bench]
    try:
        plan = build_action_plan(inp)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    served = decision_data.sources(universe)
    plan["data_sources"] = {
        "primary": "lse" if lse_client.enabled() else "yahoo",
        "counts": {k: sum(1 for v in served.values() if v == k) for k in sorted(set(served.values()))},
        "by_ticker": served,
    }
    if lse_client.enabled() and any(v != "lse" for v in served.values()):
        plan["warnings"].append("lse_fallback_used:" + ",".join(sorted(t for t, v in served.items() if v != "lse"))[:400])
    plan["mandate"] = m.model_dump()
    plan["portfolio_kind"] = pf["kind"]
    plan["committed"] = False

    if req.commit:
        if not allow_commit:
            raise HTTPException(status_code=403, detail="Agent keys cannot commit plans.")
        buys = [
            {
                "ticker": o["ticker"],
                "started_at": o["tranche_plan"]["started_at"],
                "anchor_price_local": o["tranche_plan"]["anchor_price_local"],
                "total_shares": o["shares"],
                "n_tranches": o["tranche_plan"]["n_tranches"],
            }
            for o in plan["orders"] if o["side"] == "BUY" and o["tranche_plan"]
        ]
        store.commit_execution_plans(user_id, portfolio_id, buys, {b["ticker"] for b in buys})
        store.set_last_risky_target(user_id, portfolio_id, plan["risk"]["vol_target"]["risky_target"])
        plan["journal_id"] = store.journal_plan(user_id, portfolio_id, plan)
        plan["committed"] = True
    return plan


# ---------------------------------------------------------------------------
# Diversification / household / research queue
# ---------------------------------------------------------------------------

def diversification(tickers: list[str], eps: float, capital: float, fee: float, n_tranches: int,
                    max_fee_drag: float, target_vol: float | None, base_currency: str) -> dict[str, Any]:
    snap = market_snapshot(tickers, base_currency)
    rets = snap.log_returns()
    if rets.shape[1] < 2:
        raise HTTPException(status_code=422, detail="Need at least 2 tickers with 6 months of history.")
    res = statman_analysis(rets, eps=eps, investable_capital=capital, fee_per_order=fee,
                           n_tranches=n_tranches, max_fee_drag=max_fee_drag, target_vol=target_vol)
    cov = ledoit_wolf_cov(rets).to_numpy()
    ew = np.full(cov.shape[0], 1.0 / cov.shape[0])
    out = res.to_dict()
    out["equal_weight"] = {
        "diversification_ratio": round(diversification_ratio(ew, cov), 3),
        "effective_number_of_bets": round(effective_number_of_bets(ew, cov), 2),
    }
    out["missing"] = snap.missing
    return out


def household(user_id: str) -> dict[str, Any]:
    mandates = {r["portfolio_id"]: r for r in store.list_mandates(user_id)}
    books: list[HouseholdPortfolio] = []
    for ref in list_user_portfolios(user_id):
        has_mandate = ref["ref"] in mandates
        if ref["kind"] == "saved" and not has_mandate:
            continue
        pf = load_portfolio(user_id, ref["ref"])
        m = Mandate(**mandates[ref["ref"]]["mandate"]) if has_mandate else None
        cash = m.cash_balance if m else 0.0
        if not pf["holdings"] and cash <= 0:
            continue
        books.append(HouseholdPortfolio(
            portfolio_id=pf["ref"], name=pf["name"], holdings=pf["holdings"], cash=cash,
            target_vol=m.target_vol if m else None, envelope=m.envelope if m else None,
        ))
    if not books:
        return {"total_value": 0.0, "cash": 0.0, "invested": 0.0, "portfolios": [], "lines": [],
                "overlaps": [], "risk": None, "sectors": [], "currencies": [], "unpriced": []}
    tickers = sorted({t for b in books for t in b.holdings})
    if not tickers:
        raise HTTPException(status_code=422, detail="No holdings to aggregate.")
    snap = market_snapshot(tickers, "EUR")
    _require_priced(snap, {t: 1.0 for t in tickers})
    df = scorer_frame()
    return build_household_view(books, snap, df["Sector"] if "Sector" in df.columns else None)


def research_queue(user_id: str, portfolio_id: str | None, limit: int) -> list[dict[str, Any]]:
    today = date.today()
    mandates = store.list_mandates(user_id)
    if portfolio_id:
        mandates = [r for r in mandates if r["portfolio_id"] == portfolio_id]
    wanted: dict[str, str] = {}
    max_age = 120
    for r in mandates:
        m = Mandate(**r["mandate"])
        max_age = min(max_age, m.qual_max_age_days)
        journal = store.list_journal(user_id, r["portfolio_id"], limit=1)
        try:
            pf = load_portfolio(user_id, r["portfolio_id"])
        except HTTPException:
            continue
        for t in pf["holdings"]:
            wanted.setdefault(t, "holding")
        for t in m.candidates:
            wanted.setdefault(_norm(t), "candidate")
        if journal:
            for o in journal[0]["orders"]:
                wanted.setdefault(o["ticker"], "planned_order")
            for t in journal[0]["research_queue"]:
                wanted.setdefault(t, "plan_selection")
    reports = store.latest_qual_reports(user_id, list(wanted)) if wanted else {}
    priority = {"holding": 0, "planned_order": 1, "plan_selection": 2, "candidate": 3}
    out = []
    for t, why in wanted.items():
        r = reports.get(t)
        if r and r["accepted"] and (today - date.fromisoformat(r["as_of"])).days <= max_age:
            continue
        out.append({
            "ticker": t,
            "reason": why,
            "status": "missing" if not r else ("rejected" if not r["accepted"] else "stale"),
            "last_as_of": r["as_of"] if r else None,
        })
    out.sort(key=lambda x: (priority[x["reason"]], x["ticker"]))
    return out[:limit]
