"""
Capitalis MCP server (stdio) - lets Gemini CLI, Antigravity or any MCP client talk to Capitalis.

The agent does the qualitative web research with its own search tool, then submits a
structured report that Capitalis validates, scores and stores. The agent can read plans
but can never commit a plan, edit a mandate or place an order (agent-key scopes).

Run:   python -m integrations.capitalis_mcp.server        (cwd = repo root)
Env:   CAPITALIS_API_URL  (default http://127.0.0.1:8002)
       CAPITALIS_API_KEY  (or file ~/.capitalis/agent_key, chmod 600)
       CAPITALIS_DOCTRINE_PATH (default ~/Projets/Horacle Orchestrator/docs/DOCTRINE_INVESTISSEMENT.md)
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.fastmcp import FastMCP

API_URL = os.environ.get("CAPITALIS_API_URL", "http://127.0.0.1:8002").rstrip("/")
KEY_FILE = Path(os.environ.get("CAPITALIS_KEY_FILE", Path.home() / ".capitalis" / "agent_key"))
TIMEOUT = float(os.environ.get("CAPITALIS_TIMEOUT", "120"))

logging.getLogger("httpx").setLevel(logging.WARNING)
# Seule source des règles d'investissement : la doctrine d'Horacle Capital (dépôt horacle_orchestrator).
DOCTRINE_PATH = Path(os.environ.get(
    "CAPITALIS_DOCTRINE_PATH",
    Path.home() / "Projets" / "Horacle Orchestrator" / "docs" / "DOCTRINE_INVESTISSEMENT.md",
)).expanduser()


def _api_key() -> str:
    key = os.environ.get("CAPITALIS_API_KEY", "").strip()
    if not key and KEY_FILE.exists():
        key = KEY_FILE.read_text().strip()
    if not key:
        raise RuntimeError(f"No Capitalis agent key. Set CAPITALIS_API_KEY or write it to {KEY_FILE}.")
    return key


def _call(method: str, path: str, body: Any | None = None, params: dict[str, Any] | None = None) -> Any:
    with httpx.Client(base_url=f"{API_URL}/api/decision", timeout=TIMEOUT) as client:
        resp = client.request(method, path, json=body, params=params,
                              headers={"X-Capitalis-Key": _api_key(), "Accept": "application/json"})
    try:
        payload = resp.json()
    except ValueError:
        payload = {"detail": resp.text[:500]}
    if resp.status_code >= 400:
        return {"error": True, "status": resp.status_code, "detail": payload.get("detail", payload)}
    return payload


def _ref(portfolio_ref: str) -> str:
    return quote(portfolio_ref, safe="")


mcp = FastMCP(
    "capitalis",
    log_level="WARNING",
    instructions=(
        "Capitalis is a quantitative portfolio engine. Quant metrics, weights, share counts and order "
        "timing come from Capitalis and are authoritative. Your role: qualitative due diligence "
        "(moat, management, business quality, competition, governance) with cited sources, submitted "
        "through submit_qualitative_report. Never invent figures, URLs or dates. You cannot place orders."
    ),
)


@mcp.tool()
def list_portfolios() -> Any:
    """List the user's portfolios (ref, name, kind, number of positions, mandate if any)."""
    return _call("GET", "/portfolios")


@mcp.tool()
def get_action_plan(portfolio_ref: str, add_contribution: bool = False) -> Any:
    """
    Preview this month's action plan for a portfolio (orders, shares, tranches, limits, rationale,
    target vol diagnostics). Read-only: never commits. portfolio_ref looks like 'tracker:<id>'.
    """
    plan = _call("POST", f"/action-plan/{_ref(portfolio_ref)}", {"commit": False, "add_contribution": add_contribution})
    if isinstance(plan, dict) and isinstance(plan.get("statman"), dict):
        plan["statman"].pop("curve", None)
    return plan


@mcp.tool()
def get_research_queue(portfolio_ref: str | None = None, limit: int = 10) -> Any:
    """Tickers that need a qualitative report (missing, rejected or stale), highest priority first."""
    params: dict[str, Any] = {"limit": limit}
    if portfolio_ref:
        params["portfolio_id"] = portfolio_ref
    return _call("GET", "/research-queue", params=params)


@mcp.tool()
def get_analysis_guide() -> Any:
    """
    Investment doctrine of Horacle Capital (DOCTRINE_INVESTISSEMENT.md): admission, research note
    plan and five pillars, valuation, sizing, entry, exits, checks. The only source of investment
    rules. Read it once per session before the first research_company.
    """
    try:
        return DOCTRINE_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        return {"error": True, "detail": f"Doctrine not readable at {DOCTRINE_PATH} ({exc}). "
                                          "Set CAPITALIS_DOCTRINE_PATH."}


@mcp.tool()
def get_research_brief(ticker: str) -> Any:
    """
    Research instructions for one company: system rules, rubric, Capitalis quant context,
    acceptance criteria and the exact JSON schema expected by submit_qualitative_report.
    Always call this before researching a company.
    """
    return _call("GET", f"/qualitative/brief/{quote(ticker.upper(), safe='')}")


@mcp.tool()
def submit_qualitative_report(report: dict[str, Any]) -> Any:
    """
    Submit a qualitative report (JSON object matching output_schema from get_research_brief).
    Returns the Capitalis assessment: accepted, composite score, veto, issues. If rejected,
    fix the listed issues (usually missing sources or coverage) and resubmit.
    """
    if isinstance(report, str):
        report = json.loads(report)
    report.setdefault("provider", "gemini_mcp")
    res = _call("POST", "/qualitative", report)
    if isinstance(res, dict) and res.get("assessment", {}).get("accepted"):
        try:
            from src.pf_engine.qualitative.report_pdf import generate_equity_research_pdf
            t = report.get("ticker", "").strip().upper()
            if t:
                res["pdf_path"] = generate_equity_research_pdf(t)
        except Exception:
            pass
    return res


@mcp.tool()
def submit_revenue_geography(report: dict[str, Any]) -> Any:
    """
    Revenue split by geography for one company, from the segment note of its latest annual report.
    Fields: ticker, fiscal_year, period_end (YYYY-MM-DD), slices [{bucket, share 0-1, disclosed_as}],
    source_url, source_title, published, notes, model. Buckets (exact spelling): United States, Canada,
    Latin America, United Kingdom, Europe ex-UK, China & Hong Kong, Taiwan, Japan, South Korea, India,
    Asia-Pacific other, Middle East & Africa, Unallocated. Shares must sum to 1 (+/- 3%).
    """
    if isinstance(report, str):
        report = json.loads(report)
    report.setdefault("provider", "gemini_mcp")
    return _call("POST", "/revenue-geography", report)


@mcp.tool()
def get_revenue_geography(tickers: str = "") -> Any:
    """Stored revenue-by-geography splits (latest fiscal year per ticker). tickers: comma-separated, empty = all."""
    return _call("GET", "/revenue-geography", params={"tickers": tickers})


@mcp.tool()
def get_qualitative_report(ticker: str) -> Any:
    """Latest stored qualitative report and assessment for a ticker."""
    return _call("GET", f"/qualitative/{quote(ticker.upper(), safe='')}")


@mcp.tool()
def get_household() -> Any:
    """Aggregate view across all portfolios: total value, overlaps, aggregate vol, ENB, sectors, currencies."""
    return _call("GET", "/household")


@mcp.tool()
def get_diversification(tickers: list[str], capital: float = 20000.0, fee_per_order: float = 2.0,
                        target_vol: float | None = None) -> Any:
    """Statman analysis for a ticker universe: N* lines, volatility floor, fee cap."""
    body = {"tickers": tickers, "capital": capital, "fee_per_order": fee_per_order, "target_vol": target_vol}
    out = _call("POST", "/diversification", body)
    if isinstance(out, dict):
        out.pop("curve", None)
@mcp.tool()
def export_research_pdf(ticker: str) -> Any:
    """
    Generate an institutional 2-page PDF equity research report (combining quantitative metrics
    from LSE API and qualitative due diligence from Capitalis) for a ticker. Returns the generated PDF path.
    """
    from src.pf_engine.qualitative.report_pdf import generate_equity_research_pdf
    try:
        path = generate_equity_research_pdf(ticker)
        return {"ticker": ticker.upper(), "pdf_path": path, "status": "generated"}
    except Exception as e:
        return {"ticker": ticker.upper(), "error": str(e), "status": "failed"}


@mcp.prompt()
def research_company(ticker: str = ""):  # optional default prevents client crashes on prompts/get
    """Full qualitative due diligence on one ticker, submitted to Capitalis."""
    target = ticker.strip().upper() if ticker and ticker.strip() else "[SPECIFIER_TICKER, ex: NVDA, ASML.AS, RMS.PA]"
    return f"""Run Capitalis qualitative due diligence on {target}.

0. If not already read in this session, call get_analysis_guide() and follow it end to end.
1. Call get_research_brief("{target}"). Follow its system_prompt and rubric strictly.
2. Research with web search. Prefer primary sources (annual report, 10-K/20-F/URD, earnings call
   transcripts, regulator releases) and items less than 24 months old. Record URL, title and
   publication date for every claim.
3. Build ONE JSON object matching output_schema exactly: ticker, company_name, as_of (today),
   pillars (moat, management, business_quality, competitive_position, governance_risk; each with
   status, score 0-5, confidence 0-1, summary, evidence[]), red_flags[], catalysts[], thesis,
   kill_criteria[] (2-6 falsifiable thresholds), provider "gemini_mcp", model = your model id.
   A pillar without evidence must have status "unknown".
4. Call submit_qualitative_report with that object.
5. If the assessment is not accepted, fix the listed issues and resubmit once.
6. Reply with a narrative summary following the doctrine (section 9, I-8: composite, veto, pillars,
   dominant vs variant perception, validation thesis, measurable invalidations, event timing, risk,
   key levels, gaps). No buy/sell advice, no price target."""


@mcp.prompt()
def research_queue(portfolio_ref: str = "", limit: str = "5"):  # no return annotation: mcp 1.26 + pydantic<2.10 cannot wrap it
    """Process the qualitative research backlog for one or all portfolios."""
    scope = f'portfolio_ref="{portfolio_ref.strip()}"' if portfolio_ref and portfolio_ref.strip() else "no portfolio_ref (all portfolios)"
    return f"""Call get_research_queue with {scope} and limit={limit}.
For each ticker returned, in order, run the full research_company workflow
(get_research_brief -> web research -> submit_qualitative_report -> fix and resubmit if rejected).
At the end, print a table: ticker | accepted | composite | veto | main issue."""


@mcp.prompt()
def monthly_review(portfolio_ref: str = ""):  # optional default prevents client crashes on prompts/get
    """Explain this month's Capitalis action plan for a portfolio."""
    ref = portfolio_ref.strip() if portfolio_ref and portfolio_ref.strip() else "[SPECIFIER_PORTFOLIO_REF, ex: tracker:IBKR_COMPTE_20K...]"
    return f"""Call get_action_plan("{ref}").
Explain in plain language, without adding any recommendation of your own:
- what to buy or sell, how many shares, order type and limit, tranche schedule and time-stop date;
- why (quant rank, qualitative composite, drift band, vol target);
- the vol target status and cash sleeve;
- warnings and the research_queue (offer to run research_company on those tickers).
Capitalis numbers are authoritative; do not recompute them."""


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
