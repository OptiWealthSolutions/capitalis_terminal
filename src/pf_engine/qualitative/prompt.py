"""
Research brief shared by every producer (server-side Gemini, Gemini CLI, Antigravity, any MCP client).
Quant facts are injected so the model never has to produce numbers itself.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from .schema import PILLAR_RUBRIC, QualReport

SYSTEM_PROMPT = """You are a buy-side equity research analyst performing QUALITATIVE due diligence.
Hard rules:
1. Quantitative metrics are provided by Capitalis. Do not restate, recompute or invent financial figures.
2. Every claim must cite a real, specific source you actually consulted (filing, earnings call, regulator,
   reputable press). No source -> mark the pillar status "unknown". Never fabricate a URL or a date.
3. Prefer primary sources (10-K/20-F/URD, earnings transcripts, regulator releases) and items < 24 months old.
4. Score each pillar 0-5 with an honest confidence 0-1. Uncertainty is acceptable; false precision is not.
5. Red flags: severity "high" only for material, documented issues (restatement, fraud allegation with
   evidence, going-concern doubt, auditor resignation, major unresolved litigation, covenant breach).
6. Kill criteria must be observable and falsifiable (metric + threshold + horizon),
   e.g. "Gross margin below 40% for two consecutive quarters".
7. Write in English, concise, analyst tone. No investment recommendation, no price target."""


def rubric_text() -> str:
    return "\n".join(f"- {k}: {v}" for k, v in PILLAR_RUBRIC.items())


def quant_context_text(ctx: dict[str, Any]) -> str:
    if not ctx:
        return "No quantitative context available."
    return json.dumps(ctx, ensure_ascii=False, default=str, indent=None)


def research_prompt(ticker: str, company_name: str | None, quant_ctx: dict[str, Any], today: date) -> str:
    name = f" ({company_name})" if company_name else ""
    return f"""Date: {today.isoformat()}
Company: {ticker}{name}

Capitalis quantitative context (authoritative, do not contradict, do not repeat):
{quant_context_text(quant_ctx)}

Research the company and assess these pillars:
{rubric_text()}

Also identify: red flags (with severity), 6-12 month catalysts, a 3-sentence investment thesis
(what must be true), and 2-6 falsifiable kill criteria.
For every claim, note the source and its publication date."""


def structuring_prompt(ticker: str, research_text: str, sources: list[dict[str, str]], today: date) -> str:
    listing = "\n".join(f"[{s['id']}] {s.get('title') or ''} {s.get('uri') or ''}".strip() for s in sources)
    return f"""Convert the research notes below into the JSON schema.
Rules:
- Use ONLY the numbered sources. evidence.source_id must be one of: {", ".join(s["id"] for s in sources) or "none"}.
- A claim without a matching source is not allowed: drop it, and if a pillar is left without evidence set status "unknown".
- published: the source publication date if stated in the notes, else null. Never guess. Today is {today.isoformat()}.
- Do not add facts absent from the notes.

Ticker: {ticker}

Sources:
{listing or "(none)"}

Research notes:
{research_text}"""


def build_brief(ticker: str, company_name: str | None, quant_ctx: dict[str, Any], today: date) -> dict[str, Any]:
    """Payload handed to external agents (MCP / Gemini CLI): instructions + rubric + schema."""
    return {
        "ticker": ticker,
        "company_name": company_name,
        "as_of": today.isoformat(),
        "system_prompt": SYSTEM_PROMPT,
        "task": research_prompt(ticker, company_name, quant_ctx, today),
        "quant_context": quant_ctx,
        "rubric": PILLAR_RUBRIC,
        "acceptance": {
            "min_distinct_sources": 3,
            "min_pillar_weight_coverage": 0.6,
            "evidence_must_have": ["claim", "source_url"],
            "high_severity_red_flag_effect": "ticker vetoed from all action plans",
        },
        "output_schema": QualReport.model_json_schema(),
    }
