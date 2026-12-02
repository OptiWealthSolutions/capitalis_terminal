"""
Decision engine router: mandates, action plans, Statman diagnostics, household view,
qualitative research (server-side Gemini or external agent via MCP), agent API keys.

Auth: user JWT (get_current_user) or agent key header `X-Capitalis-Key`.
Agent keys are scoped (read, research:write) and can never mutate mandates, commit plans
or spend API budget.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

from .. import decision_service as svc
from .. import decision_store as store
from ..auth.jwt_handler import get_current_user_optional
from ..plan_gate import get_limits, get_plan_for_user
from ..schemas.decision import (
    ActionPlanRequest,
    AgentKeyCreate,
    DiversificationRequest,
    Mandate,
    PortfolioRef,
    QualRunRequest,
)
from src.pf_engine.qualitative.schema import TICKER_PATTERN, QualReport
from src.pf_engine.qualitative.revenue_geo import RevenueGeography

logger = logging.getLogger(__name__)
router = APIRouter()

store.init_decision_db()


# ---------------------------------------------------------------------------
# Principal resolution
# ---------------------------------------------------------------------------

def get_principal(
    x_capitalis_key: str | None = Header(default=None, alias="X-Capitalis-Key"),
    user: dict | None = Depends(get_current_user_optional),
) -> dict[str, Any]:
    if x_capitalis_key:
        key = store.resolve_agent_key(x_capitalis_key.strip())
        if not key:
            raise HTTPException(status_code=401, detail="Invalid or revoked agent key.")
        return {"sub": key["user_id"], "via": "agent", "scopes": key["scopes"]}
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated.", headers={"WWW-Authenticate": "Bearer"})
    return {"sub": user["sub"], "via": "user", "scopes": ["*"]}


def _scope(principal: dict[str, Any], scope: str) -> None:
    if "*" not in principal["scopes"] and scope not in principal["scopes"]:
        raise HTTPException(status_code=403, detail=f"Missing scope '{scope}'.")


def _user_only(principal: dict[str, Any]) -> None:
    if principal["via"] != "user":
        raise HTTPException(status_code=403, detail="This action requires a user session.")


def _feature(principal: dict[str, Any], feature: str) -> None:
    plan = get_plan_for_user(principal["sub"])
    if not get_limits(plan).get(feature, False):
        raise HTTPException(status_code=402, detail=f"Feature '{feature}' not included in plan '{plan}'.")


def _ticker(t: str) -> str:
    t = t.strip().upper()
    if not re.match(TICKER_PATTERN, t):
        raise HTTPException(status_code=422, detail="Invalid ticker.")
    return t


# ---------------------------------------------------------------------------
# Portfolios & mandates
# ---------------------------------------------------------------------------

@router.get("/portfolios", response_model=list[PortfolioRef])
def list_portfolios(principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    mandates = {m["portfolio_id"]: m for m in store.list_mandates(principal["sub"])}
    return [
        PortfolioRef(
            **p,
            has_mandate=p["ref"] in mandates,
            mandate=mandates[p["ref"]]["mandate"] if p["ref"] in mandates else None,
            last_committed_at=mandates[p["ref"]]["last_committed_at"] if p["ref"] in mandates else None,
        )
        for p in svc.list_user_portfolios(principal["sub"])
    ]


@router.get("/mandates/{portfolio_id}")
def get_mandate(portfolio_id: str, principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    pf = svc.load_portfolio(principal["sub"], portfolio_id)
    row = store.get_mandate(principal["sub"], pf["ref"])
    if not row:
        return {"portfolio_id": pf["ref"], "mandate": Mandate().model_dump(), "exists": False}
    return {**row, "exists": True}


@router.put("/mandates/{portfolio_id}")
def put_mandate(portfolio_id: str, body: Mandate, principal: dict = Depends(get_principal)) -> Any:
    """portfolio_id is a ref: 'tracker:<id>' or 'saved:<id>'."""
    _user_only(principal)
    pf = svc.load_portfolio(principal["sub"], portfolio_id)  # ownership check (404 otherwise)
    store.upsert_mandate(principal["sub"], pf["ref"], pf["kind"], body.model_dump())
    return {"status": "saved", "portfolio_id": pf["ref"]}


@router.delete("/mandates/{portfolio_id}")
def delete_mandate(portfolio_id: str, principal: dict = Depends(get_principal)) -> Any:
    _user_only(principal)
    if not store.delete_mandate(principal["sub"], svc.load_portfolio(principal["sub"], portfolio_id)["ref"]):
        raise HTTPException(status_code=404, detail="Mandate not found.")
    return {"status": "deleted", "portfolio_id": portfolio_id}


# ---------------------------------------------------------------------------
# Action plan
# ---------------------------------------------------------------------------

@router.post("/action-plan/{portfolio_id}")
async def action_plan(portfolio_id: str, req: ActionPlanRequest, principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    _feature(principal, "decision_engine")
    return await run_in_threadpool(
        svc.compute_action_plan, principal["sub"], portfolio_id, req, principal["via"] == "user"
    )


@router.get("/journal/{portfolio_id}")
def journal(portfolio_id: str, limit: int = Query(default=12, ge=1, le=60),
            principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    return store.list_journal(principal["sub"], svc.load_portfolio(principal["sub"], portfolio_id)["ref"], limit)


@router.post("/diversification")
async def diversification(req: DiversificationRequest, principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    _feature(principal, "decision_engine")
    return await run_in_threadpool(
        svc.diversification, req.tickers, req.eps, req.capital, req.fee_per_order, req.n_tranches,
        req.max_fee_drag, req.target_vol, req.base_currency,
    )


@router.get("/household")
async def household(principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    _feature(principal, "decision_engine")
    return await run_in_threadpool(svc.household, principal["sub"])


# ---------------------------------------------------------------------------
# Qualitative research
# ---------------------------------------------------------------------------

@router.get("/research-queue")
def research_queue(portfolio_id: str | None = None, limit: int = Query(default=20, ge=1, le=100),
                   principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    return svc.research_queue(principal["sub"], portfolio_id, limit)


@router.get("/qualitative")
def list_reports(principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    return store.list_qual_reports(principal["sub"])


@router.get("/qualitative/brief/{ticker}")
def brief(ticker: str, principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    return svc.research_brief(_ticker(ticker), date.today())


@router.get("/qualitative/{ticker}")
def latest_report(ticker: str, principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    t = _ticker(ticker)
    hit = store.latest_qual_reports(principal["sub"], [t]).get(t)
    if not hit:
        raise HTTPException(status_code=404, detail="No qualitative report for this ticker.")
    return hit


@router.post("/qualitative")
def submit_report(report: QualReport, principal: dict = Depends(get_principal)) -> Any:
    """Ingestion endpoint for external agents (MCP / Gemini CLI). Validated, scored, stored."""
    _scope(principal, "research:write")
    if not report.provider:
        report.provider = "agent" if principal["via"] == "agent" else "manual"
    return svc.ingest_report(principal["sub"], report, date.today())


@router.post("/revenue-geography")
def submit_revenue_geography(body: RevenueGeography, principal: dict = Depends(get_principal)) -> Any:
    """Revenue split by geography from the latest annual report (agents: research:write)."""
    _scope(principal, "research:write")
    payload = body.model_dump(mode="json")
    rid = store.insert_revenue_geography(principal["sub"], body.ticker, body.fiscal_year, payload)
    return {"status": "stored", "id": rid, "ticker": body.ticker, "fiscal_year": body.fiscal_year,
            "buckets": {s.bucket: s.share for s in body.slices}}


@router.get("/revenue-geography")
def get_revenue_geography(tickers: str = Query(default="", max_length=2000), principal: dict = Depends(get_principal)) -> Any:
    names = [t.strip().upper() for t in tickers.split(",") if t.strip()] or None
    return store.latest_revenue_geography(principal["sub"], names)


@router.post("/qualitative/{ticker}/run")
async def run_research(ticker: str, body: QualRunRequest, principal: dict = Depends(get_principal)) -> Any:
    """Server-side Gemini research (consumes GEMINI_API_KEY budget). User session only."""
    _user_only(principal)
    _feature(principal, "ai_research")
    from src.pf_engine.qualitative.gemini_provider import GeminiQualProvider, QualProviderError

    t = _ticker(ticker)
    today = date.today()
    name, ctx = svc.quant_context(t)
    try:
        provider = GeminiQualProvider()
        report = await run_in_threadpool(provider.research, t, body.company_name or name, ctx, today)
    except QualProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {**svc.ingest_report(principal["sub"], report, today), "report": report.model_dump(mode="json")}


# ---------------------------------------------------------------------------
# Interactive Brokers tradability
# ---------------------------------------------------------------------------

class IbkrContract(BaseModel):
    ticker: str = Field(..., min_length=1, max_length=20)
    available: bool
    conid: int | None = None
    exchange: str | None = Field(default=None, max_length=20)
    symbol: str | None = Field(default=None, max_length=30)
    description: str | None = Field(default=None, max_length=200)
    currency: str | None = Field(default=None, max_length=5)


@router.get("/ibkr/contracts")
def ibkr_registry(principal: dict = Depends(get_principal)) -> Any:
    _scope(principal, "read")
    from .. import ibkr_contracts
    return ibkr_contracts.load()


@router.get("/ibkr/availability")
def ibkr_availability(tickers: str = Query(..., min_length=1, max_length=4000),
                      principal: dict = Depends(get_principal)) -> Any:
    """Tradability at IBKR per ticker (comma separated). `needs_verification` lists what to check."""
    _scope(principal, "read")
    names = [_ticker(t) for t in tickers.split(",") if t.strip()]
    avail = svc._ibkr_blocked(names)
    from .. import ibkr_contracts
    full = ibkr_contracts.availability(names, svc.exchange_of(names))
    return {"availability": full, "blocked": avail,
            "needs_verification": sorted(t for t, a in full.items() if a["available"] is None)}


@router.put("/ibkr/contracts")
def ibkr_record(body: list[IbkrContract], principal: dict = Depends(get_principal)) -> Any:
    """Records IBKR contract verifications (conid, IBKR exchange) for non-US listings."""
    _user_only(principal)
    from .. import ibkr_contracts
    try:
        reg = ibkr_contracts.record([c.model_dump() for c in body])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "saved", "count": len(body), "registry_size": len(reg)}


# ---------------------------------------------------------------------------
# Agent keys
# ---------------------------------------------------------------------------

@router.get("/agent-keys/setup")
def agent_setup(principal: dict = Depends(get_principal)) -> Any:
    """Values for the MCP client config snippet. Local paths are only disclosed outside production."""
    _user_only(principal)
    if os.environ.get("ENV", "development") == "production":
        return {"repo_root": "/path/to/capitalis_terminal", "python": "python3", "api_url": "https://api.capitalis.io"}
    root = Path(__file__).resolve().parent.parent.parent
    port = os.environ.get("PORT", "8002")
    return {"repo_root": str(root), "python": sys.executable, "api_url": f"http://127.0.0.1:{port}"}


@router.get("/agent-keys")
def list_keys(principal: dict = Depends(get_principal)) -> Any:
    _user_only(principal)
    return store.list_agent_keys(principal["sub"])


@router.post("/agent-keys")
def create_key(body: AgentKeyCreate, principal: dict = Depends(get_principal)) -> Any:
    """Returns the plaintext key ONCE. Only its SHA-256 hash is stored."""
    _user_only(principal)
    return store.create_agent_key(principal["sub"], body.name, list(dict.fromkeys(body.scopes)))


@router.delete("/agent-keys/{key_id}")
def revoke_key(key_id: str, principal: dict = Depends(get_principal)) -> Any:
    _user_only(principal)
    if not store.revoke_agent_key(principal["sub"], key_id):
        raise HTTPException(status_code=404, detail="Key not found.")
    return {"status": "revoked", "id": key_id}
