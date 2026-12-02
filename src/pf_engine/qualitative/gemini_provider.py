"""
Server-side Gemini provider (REST, no SDK dependency).

Pass 1 - research : Google Search grounding, free text, sources from groundingMetadata.
Pass 2 - structure: JSON schema constrained output; evidence references source ids only,
                    mapped back to grounded URLs here -> the model cannot invent a URL.

Env: GEMINI_API_KEY (required), GEMINI_RESEARCH_MODEL, GEMINI_STRUCTURE_MODEL.
"""

from __future__ import annotations

import copy
import json
import logging
import os
from datetime import date
from typing import Any

import httpx

from .prompt import SYSTEM_PROMPT, research_prompt, structuring_prompt
from .schema import PILLAR_NAMES, DraftReport, Evidence, Pillar, Pillars, QualReport, RedFlag

logger = logging.getLogger(__name__)

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_RESEARCH_MODEL = "gemini-3.8-flash"
DEFAULT_STRUCTURE_MODEL = "gemini-3.8-flash"


class QualProviderError(RuntimeError):
    pass


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Resolves $ref/$defs and drops 'title' keys: the most portable JSON-schema subset."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(copy.deepcopy(defs[node["$ref"].split("/")[-1]]))
            return {k: walk(v) for k, v in node.items() if k not in ("$defs", "title")}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


class GeminiQualProvider:
    name = "gemini_api"

    def __init__(
        self,
        api_key: str | None = None,
        research_model: str | None = None,
        structure_model: str | None = None,
        timeout: float = 120.0,
    ) -> None:
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        if not self.api_key:
            raise QualProviderError("GEMINI_API_KEY is not configured.")
        self.research_model = research_model or os.environ.get("GEMINI_RESEARCH_MODEL", DEFAULT_RESEARCH_MODEL)
        self.structure_model = structure_model or os.environ.get("GEMINI_STRUCTURE_MODEL", DEFAULT_STRUCTURE_MODEL)
        self.timeout = timeout

    def _generate(self, model: str, body: dict[str, Any]) -> dict[str, Any]:
        url = f"{API_ROOT}/{model}:generateContent"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json=body, headers={"x-goog-api-key": self.api_key})
        except httpx.HTTPError as exc:
            raise QualProviderError(f"Gemini transport error: {exc.__class__.__name__}") from exc
        if resp.status_code != 200:
            logger.warning("Gemini %s HTTP %s: %s", model, resp.status_code, resp.text[:500])
            raise QualProviderError(f"Gemini HTTP {resp.status_code}")
        return resp.json()

    @staticmethod
    def _text(payload: dict[str, Any]) -> str:
        cands = payload.get("candidates") or []
        if not cands:
            raise QualProviderError("Gemini returned no candidate.")
        parts = (cands[0].get("content") or {}).get("parts") or []
        return "".join(p.get("text", "") for p in parts).strip()

    @staticmethod
    def _sources(payload: dict[str, Any]) -> list[dict[str, str]]:
        cands = payload.get("candidates") or []
        meta = (cands[0].get("groundingMetadata") if cands else None) or {}
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        for chunk in meta.get("groundingChunks") or []:
            web = chunk.get("web") or {}
            uri = web.get("uri")
            if not uri or uri in seen:
                continue
            seen.add(uri)
            out.append({"id": f"S{len(out) + 1}", "uri": uri, "title": web.get("title") or ""})
        return out

    def research(self, ticker: str, company_name: str | None, quant_ctx: dict[str, Any], today: date) -> QualReport:
        r1 = self._generate(self.research_model, {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": research_prompt(ticker, company_name, quant_ctx, today)}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.2},
        })
        notes = self._text(r1)
        sources = self._sources(r1)
        if not sources:
            raise QualProviderError("Research pass returned no grounded source.")

        schema = _inline_refs(DraftReport.model_json_schema())
        r2 = self._generate(self.structure_model, {
            "contents": [{"role": "user", "parts": [{"text": structuring_prompt(ticker, notes, sources, today)}]}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
            },
        })
        try:
            draft = DraftReport.model_validate(json.loads(self._text(r2)))
        except Exception as exc:
            raise QualProviderError(f"Structured pass invalid: {exc.__class__.__name__}") from exc
        return self._materialize(ticker, draft, sources, today)

    def _materialize(self, ticker: str, draft: DraftReport, sources: list[dict[str, str]], today: date) -> QualReport:
        by_id = {s["id"]: s for s in sources}

        def ev(d) -> Evidence | None:
            src = by_id.get(d.source_id.strip().upper())
            if not src or len(d.claim.strip()) < 8:
                return None
            return Evidence(claim=d.claim.strip()[:600], source_url=src["uri"],
                            source_title=src["title"][:300] or None, published=d.published)

        pillars: dict[str, Pillar] = {}
        for name in PILLAR_NAMES:
            dp = getattr(draft.pillars, name)
            evidence = [e for e in (ev(x) for x in dp.evidence) if e is not None][:12]
            assessed = dp.status == "assessed" and dp.score is not None and bool(evidence)
            pillars[name] = Pillar(
                status="assessed" if assessed else "unknown",
                score=dp.score if assessed else None,
                confidence=dp.confidence if assessed else 0.0,
                summary=(dp.summary or "")[:800],
                evidence=evidence if assessed else [],
            )

        red_flags = []
        for rf in draft.red_flags[:15]:
            e = ev(rf.evidence)
            if e is not None:
                red_flags.append(RedFlag(severity=rf.severity, category=rf.category, evidence=e))

        kill = [k.strip()[:300] for k in draft.kill_criteria if k.strip()][:6]
        if len(kill) < 2:
            raise QualProviderError("Structured pass produced fewer than 2 kill criteria.")
        thesis = draft.thesis.strip()[:600]
        if len(thesis) < 20:
            raise QualProviderError("Structured pass produced no usable thesis.")

        return QualReport(
            ticker=ticker,
            company_name=draft.company_name,
            as_of=today,
            pillars=Pillars(**pillars),
            red_flags=red_flags,
            catalysts=[c.strip()[:300] for c in draft.catalysts if c.strip()][:8],
            thesis=thesis,
            kill_criteria=kill,
            provider=self.name,
            model=self.research_model,
        )
