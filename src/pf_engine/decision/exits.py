"""
Exit discipline for held lines. Three layers, from most to least frequent:

1. Review trigger   drawdown from the post-entry peak >= review_drawdown, or no accepted qualitative
                    report younger than thesis_max_age_days. Never sells: forces a thesis re-underwriting.
2. Thesis exit      an accepted qualitative report carries a HIGH red flag (veto). Handled by the plan's
                    veto path (force exit); reported here so every exit reason sits in one place.
3. Ruin stop        the line has lost loss_budget of the portfolio:  w * d = loss_budget  =>
                    d = clip(loss_budget / w, stop_min, stop_max) below the entry price (local currency).
                    Wide on purpose: on 300 random 16-stock US portfolios (2016-2026, after costs and
                    PFU 30%) trailing stops of 15-35% cut after-tax CAGR by 1.6 to 5 points a year;
                    a 48% risk-budget stop cost about 0.4 point. It insures against the fraud / bankruptcy
                    tail that a survivor sample cannot show, not against ordinary drawdowns.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date

import numpy as np
import pandas as pd


@dataclass
class ExitRules:
    review_drawdown: float = 0.20
    loss_budget: float = 0.03
    stop_min: float = 0.25
    stop_max: float = 0.50
    thesis_max_age_days: int = 200


@dataclass
class ExitSignal:
    ticker: str
    action: str                      # hold | review | exit
    reasons: list[str] = field(default_factory=list)
    entry_price_local: float | None = None
    entry_date: str | None = None
    peak_local: float | None = None
    last_local: float | None = None
    drawdown_from_peak: float | None = None
    pnl_from_entry: float | None = None
    stop_distance: float | None = None
    stop_price_local: float | None = None
    review_price_local: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def stop_distance(weight: float, rules: ExitRules) -> float:
    if weight <= 0:
        return rules.stop_max
    return float(np.clip(rules.loss_budget / weight, rules.stop_min, rules.stop_max))


def evaluate_exits(
    holdings: dict[str, float],
    weights: dict[str, float],
    close_local: pd.DataFrame,
    last_local: pd.Series,
    entries: dict[str, dict],
    qual_status: dict[str, dict],
    today: date,
    rules: ExitRules,
) -> dict[str, ExitSignal]:
    """
    holdings: ticker -> shares (only > 0 are evaluated). weights: current weight in the portfolio.
    entries: ticker -> {"entry_price": local price, "entry_date": ISO date}. Missing entry -> no ruin stop,
    the peak is taken over the available history.
    qual_status: ticker -> {"accepted": bool, "veto": bool, "as_of": date | None}.
    """
    out: dict[str, ExitSignal] = {}
    for t, q in holdings.items():
        if q <= 0:
            continue
        sig = ExitSignal(ticker=t, action="hold")
        last = float(last_local.get(t, np.nan))
        if not np.isfinite(last):
            sig.reasons.append("no_price")
            out[t] = sig
            continue
        sig.last_local = round(last, 4)
        e = entries.get(t) or {}
        entry_px = e.get("entry_price")
        entry_dt = e.get("entry_date")
        hist = close_local[t].dropna() if t in close_local else pd.Series(dtype=float)
        if entry_dt:
            try:
                hist = hist[hist.index >= pd.Timestamp(entry_dt)]
            except (ValueError, TypeError):
                pass
        peak = float(max(hist.max() if not hist.empty else last, last, entry_px or 0.0))
        sig.peak_local = round(peak, 4)
        sig.drawdown_from_peak = round(last / peak - 1.0, 4)
        sig.review_price_local = round(peak * (1.0 - rules.review_drawdown), 4)
        if sig.drawdown_from_peak <= -rules.review_drawdown:
            sig.action = "review"
            sig.reasons.append("drawdown_review")

        if entry_px and entry_px > 0:
            sig.entry_price_local = float(entry_px)
            sig.entry_date = str(entry_dt) if entry_dt else None
            sig.pnl_from_entry = round(last / entry_px - 1.0, 4)
            d = stop_distance(float(weights.get(t, 0.0)), rules)
            sig.stop_distance = round(d, 4)
            sig.stop_price_local = round(entry_px * (1.0 - d), 4)
            if last <= sig.stop_price_local:
                sig.action = "exit"
                sig.reasons.append("ruin_stop")

        qs = qual_status.get(t) or {}
        if qs.get("veto"):
            sig.action = "exit"
            sig.reasons.append("thesis_invalidated")
        elif not qs.get("accepted"):
            if sig.action == "hold":
                sig.action = "review"
            sig.reasons.append("thesis_missing")
        else:
            as_of = qs.get("as_of")
            if as_of and (today - as_of).days > rules.thesis_max_age_days:
                if sig.action == "hold":
                    sig.action = "review"
                sig.reasons.append("thesis_stale")
        out[t] = sig
    return out
