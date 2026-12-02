"""
Deterministic validation and aggregation of a QualReport.

- Future-dated evidence is discarded (impossible claim).
- Evidence older than stale_days halves the pillar's confidence weight proportionally.
- Report accepted only if >= min_sources distinct sources and >= min_coverage pillar weight assessed.
- Veto = any HIGH red flag backed by valid evidence (conservative direction: exclusion).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from urllib.parse import urlparse

from .schema import PILLAR_NAMES, Evidence, QualReport

PILLAR_WEIGHTS: dict[str, float] = {
    "moat": 0.25,
    "management": 0.20,
    "business_quality": 0.25,
    "competitive_position": 0.15,
    "governance_risk": 0.15,
}

_REDIRECT_HOSTS = {"vertexaisearch.cloud.google.com"}


@dataclass
class QualAssessment:
    accepted: bool
    composite: float | None
    coverage: float
    veto: bool
    veto_reasons: list[str]
    distinct_sources: int
    stale_evidence: int
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def source_key(ev: Evidence) -> str:
    host = (urlparse(str(ev.source_url)).hostname or "").lower().removeprefix("www.")
    if host in _REDIRECT_HOSTS and ev.source_title:
        return ev.source_title.strip().lower().removeprefix("www.")
    return host


def _valid(ev: Evidence, today: date) -> bool:
    return ev.published is None or ev.published <= today


def sanitize_report(report: QualReport, today: date) -> tuple[QualReport, list[str]]:
    """
    Returns the report as it will be stored: future-dated evidence removed, pillars left
    without evidence downgraded to 'unknown', red flags without valid evidence dropped.
    """
    data = report.model_dump()
    issues: list[str] = []
    for name in PILLAR_NAMES:
        pillar = data["pillars"][name]
        kept = [e for e in pillar["evidence"] if e["published"] is None or e["published"] <= today]
        if len(kept) != len(pillar["evidence"]):
            issues.append(f"{name}:future_dated_evidence_dropped:{len(pillar['evidence']) - len(kept)}")
        pillar["evidence"] = kept
        if pillar["status"] == "assessed" and not kept:
            issues.append(f"{name}:downgraded_to_unknown")
            pillar.update(status="unknown", score=None, confidence=0.0)
    flags = [rf for rf in data["red_flags"] if rf["evidence"]["published"] is None or rf["evidence"]["published"] <= today]
    if len(flags) != len(data["red_flags"]):
        issues.append(f"red_flags:future_dated_dropped:{len(data['red_flags']) - len(flags)}")
    data["red_flags"] = flags
    return QualReport.model_validate(data), issues


def assess_report(
    report: QualReport,
    today: date,
    min_sources: int = 3,
    stale_days: int = 730,
    min_coverage: float = 0.6,
) -> QualAssessment:
    issues: list[str] = []
    sources: set[str] = set()
    stale = 0
    num = den = coverage = 0.0

    for name in PILLAR_NAMES:
        pillar = getattr(report.pillars, name)
        if pillar.status != "assessed" or pillar.score is None:
            continue
        valid = [e for e in pillar.evidence if _valid(e, today)]
        dropped = len(pillar.evidence) - len(valid)
        if dropped:
            issues.append(f"{name}:future_dated_evidence_dropped:{dropped}")
        if not valid:
            issues.append(f"{name}:no_valid_evidence")
            continue
        n_stale = sum(1 for e in valid if e.published and (today - e.published).days > stale_days)
        stale += n_stale
        sources.update(source_key(e) for e in valid)
        conf = pillar.confidence * (1.0 - 0.5 * n_stale / len(valid))
        w = PILLAR_WEIGHTS[name]
        coverage += w
        num += w * conf * pillar.score
        den += w * conf

    veto_reasons: list[str] = []
    for rf in report.red_flags:
        if not _valid(rf.evidence, today):
            issues.append("red_flag:future_dated_evidence_dropped")
            continue
        sources.add(source_key(rf.evidence))
        if rf.severity == "high":
            veto_reasons.append(f"{rf.category}: {rf.evidence.claim[:160]}")

    composite = round(num / den, 3) if den > 0 else None
    if len(sources) < min_sources:
        issues.append(f"insufficient_sources:{len(sources)}<{min_sources}")
    if coverage < min_coverage - 1e-9:
        issues.append(f"insufficient_coverage:{coverage:.2f}<{min_coverage:.2f}")
    if report.as_of > today:
        issues.append("as_of_in_future")

    accepted = (
        len(sources) >= min_sources
        and coverage >= min_coverage - 1e-9
        and composite is not None
        and report.as_of <= today
    )
    return QualAssessment(
        accepted=accepted,
        composite=composite,
        coverage=round(coverage, 3),
        veto=bool(veto_reasons),
        veto_reasons=veto_reasons,
        distinct_sources=len(sources),
        stale_evidence=stale,
        issues=issues,
    )
