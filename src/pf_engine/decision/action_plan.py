"""
Action plan orchestrator: one portfolio + one mandate -> executable order list.

Pipeline
  1. Universe   holdings + candidates, minus missing data, qualitative vetoes, PEA-ineligible buys
  2. N*         Statman closed form capped by fees and universe size
  3. Selection  holdings kept (no forced sale to hit N*), then candidates by score, near-duplicates skipped
  4. Weights    HRP -> asset/sector caps -> bounded qualitative tilt -> caps
  5. Overlay    vol targeting with hysteresis -> risky sleeve / cash sleeve
  6. Bands      5/33 drift rule; sells only if mandate allows, veto (thesis invalidated) or ruin stop
  7. Shares     MILP integer allocation with min ticket and cash-sleeve penalty
  8. Timing     tranche ladder with time-stop on every buy
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from .discrete import LineSpec, allocate_shares
from .exits import ExitRules, evaluate_exits
from .diversification import statman_analysis
from .market_data import MarketSnapshot, average_true_range
from .risk import (
    TRADING_DAYS,
    diversification_ratio,
    effective_number_of_bets,
    ewma_cov,
    ledoit_wolf_cov,
    portfolio_vol,
    risk_contributions,
)
from .tranches import plan_buy_tranches
from .vol_target import vol_target_split
from .risk_budget import asset_betas, bootstrap_var, jensen_alpha, parametric_cvar, parametric_var, var_risky_cap
from .weights import cap_weights, conviction_tilt, hrp_weights, max_diversification_weights, select_assets

EEA_COUNTRIES = {
    "austria", "belgium", "bulgaria", "croatia", "cyprus", "czech republic", "czechia", "denmark",
    "estonia", "finland", "france", "germany", "greece", "hungary", "ireland", "italy", "latvia",
    "lithuania", "luxembourg", "malta", "netherlands", "poland", "portugal", "romania", "slovakia",
    "slovenia", "spain", "sweden", "iceland", "liechtenstein", "norway",
}
_EEA_SUFFIXES = {"PA", "DE", "F", "AS", "MI", "MC", "BR", "LS", "HE", "VI", "IR", "LU", "ST", "CO", "OL", "WA"}
Z_99 = 2.326


@dataclass
class MandateParams:
    target_vol: float = 0.12
    base_currency: str = "EUR"
    envelope: str = "CTO"                  # PEA | PEA_PME | CTO | AV
    fee_per_order: float = 2.0
    fee_bps: float = 0.0
    max_fee_drag: float = 0.005
    eps_convergence: float = 0.10
    max_weight: float = 0.12
    max_sector_weight: float = 0.30
    drift_abs: float = 0.05
    drift_rel: float = 0.33                # 5/33: same after-tax return as 5/25 with fewer taxable trades
    vol_band: float = 0.05
    max_tranches: int = 3
    tranche_vol_ref: float = 0.20
    time_stop_days: int = 28
    ladder_atr: float = 1.0
    allow_sells: bool = False
    allow_fractional: bool = False
    conviction_kappa: float = 0.25
    qual_veto: bool = True
    qual_max_age_days: int = 120
    rho_duplicate: float = 0.85
    max_drawdown_tolerance: float | None = None
    pea_whitelist: list[str] = field(default_factory=list)
    # Risk budget (annual VaR limit), market beta ceiling, diversification target
    weighting: str = "max_diversification"   # max_diversification | hrp | fixed
    target_weights: dict[str, float] = field(default_factory=dict)   # weighting="fixed": validated sleeve-built weights
    max_var: float = 1.0                     # 1.0 = no VaR cap (risk managed by target vol)
    var_confidence: float = 0.95
    var_include_drift: bool = True
    max_beta: float = 0.85                   # risky sleeve beta vs the benchmark
    min_diversification_ratio: float = 1.5
    cash_yield: float = 0.02                 # cash sleeve return (money market)
    equity_premium: float = 0.05             # CAPM drift used by the VaR limit (conservative)
    benchmark: str = "ACWI"
    # Exit discipline (see exits.py)
    cash_min: float = 0.0                    # cash reserve band (fraction of the portfolio); cash_max = 0 disables it
    cash_max: float = 0.0
    stop_exits: bool = True                  # ruin stop sells even when allow_sells is False
    exit_review_drawdown: float = 0.20
    exit_loss_budget: float = 0.03           # max loss of one line, fraction of the portfolio
    exit_stop_min: float = 0.25
    exit_stop_max: float = 0.50


@dataclass
class QualSignal:
    composite: float | None
    accepted: bool
    veto: bool
    veto_reasons: list[str]
    as_of: date
    thesis: str
    kill_criteria: list[str]


@dataclass
class ExecutionState:
    started_at: date
    anchor_price_local: float


@dataclass
class ActionPlanInput:
    portfolio_id: str
    portfolio_name: str
    mandate: MandateParams
    holdings: dict[str, float]             # ticker -> shares
    cash: float                            # base currency
    candidates: list[str]
    snapshot: MarketSnapshot
    today: date
    core: list[str] = field(default_factory=list)   # portfolio's own lines (optimizer output / zero-share tracker rows)
    scores: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))
    sectors: pd.Series = field(default_factory=lambda: pd.Series(dtype=object))
    countries: pd.Series = field(default_factory=lambda: pd.Series(dtype=object))
    qual: dict[str, QualSignal] = field(default_factory=dict)
    execution_state: dict[str, ExecutionState] = field(default_factory=dict)
    last_risky_target: float | None = None   # last committed vol-targeting output (hysteresis anchor)
    benchmark_returns: pd.Series | None = None   # daily log returns of the benchmark, base currency
    style_premia: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))   # FF style premium per ticker
    model_expected_returns: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))  # FF E[R] per ticker
    buy_blocked: dict[str, str] = field(default_factory=dict)   # ticker -> reason (e.g. not tradable at IBKR)
    entries: dict[str, dict] = field(default_factory=dict)      # ticker -> {entry_price (local), entry_date}


def pea_eligibility(ticker: str, country: str | None, whitelist: set[str]) -> tuple[bool, bool]:
    """
    Returns (eligible, verified). Two conditions: an EU/EEA listing (exchange suffix) AND an EU/EEA
    registered office. A US-listed ADR of a European issuer (NVO, ASML, SAP) is never eligible.
    """
    if ticker in whitelist:
        return True, True
    suffix = ticker.rsplit(".", 1)[1] if "." in ticker else ""
    if suffix not in _EEA_SUFFIXES:
        return False, True
    if country and isinstance(country, str) and country.strip():
        return country.strip().lower() in EEA_COUNTRIES, True
    return True, False


def _ranking(candidates: list[str], scores: pd.Series, returns: pd.DataFrame) -> list[str]:
    s = scores.reindex(candidates).astype(float)
    mu = returns.mean() * TRADING_DAYS
    sd = returns.std() * math.sqrt(TRADING_DAYS)
    proxy = (mu / sd.replace(0, np.nan)).reindex(candidates)
    frame = pd.DataFrame({"score": s, "proxy": proxy}, index=candidates)
    frame["has_score"] = frame["score"].notna()
    frame = frame.sort_values(["has_score", "score", "proxy"], ascending=[False, False, False])
    return list(frame.index)


def _fmt(x: float | None, nd: int = 4) -> float | None:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return None
    return round(float(x), nd)


def build_action_plan(inp: ActionPlanInput) -> dict:
    m = inp.mandate
    snap = inp.snapshot
    today = inp.today
    warnings: list[str] = []
    excluded: dict[str, str] = {}
    whitelist = {t.upper() for t in m.pea_whitelist}
    pea = m.envelope.upper() in {"PEA", "PEA_PME"}

    holdings = {t.upper(): float(q) for t, q in inp.holdings.items() if q and q > 0}
    universe = list(dict.fromkeys(list(holdings) + [c.upper() for c in inp.candidates]))

    for t, reason in snap.missing.items():
        excluded[t] = reason
    stale = sorted(t for t, r in snap.missing.items() if r.startswith("stale_data"))
    if stale:
        warnings.append("stale_data_excluded:" + ",".join(stale))
    if universe and len(snap.missing) > 0.2 * len(universe):
        warnings.append(f"market_data_degraded:{len(snap.missing)}/{len(universe)}_tickers_without_data")
    priced = [t for t in universe if t in snap.prices.columns]
    unpriced_holdings = [t for t in holdings if t not in snap.last_price_base.index]
    if unpriced_holdings:
        warnings.append("unpriced_holdings_excluded_from_value:" + ",".join(unpriced_holdings))
    short_history = [t for t in holdings if t in snap.last_price_base.index and t not in snap.prices.columns]
    if short_history:
        warnings.append("short_history_holdings_frozen:" + ",".join(short_history))

    # --- qualitative gate -------------------------------------------------
    vetoed: set[str] = set()
    for t in priced:
        q = inp.qual.get(t)
        if q and m.qual_veto and q.veto:
            vetoed.add(t)
            excluded[t] = "qualitative_veto"

    # --- PEA eligibility (new buys blocked, existing lines frozen) ---------
    pea_blocked: set[str] = set()
    pea_unverified: list[str] = []
    if pea:
        for t in priced:
            ok, verified = pea_eligibility(t, inp.countries.get(t), whitelist)
            if not ok:
                pea_blocked.add(t)
                if t in holdings:
                    warnings.append(f"pea_ineligible_holding:{t}")
                else:
                    excluded[t] = "pea_ineligible"
            elif not verified:
                pea_unverified.append(t)
        if pea_unverified:
            warnings.append("pea_eligibility_unverified:" + ",".join(pea_unverified))

    # --- broker availability (new buys blocked, existing lines frozen) ----------
    for t, reason in inp.buy_blocked.items():
        if t in priced:
            pea_blocked.add(t)
            if t in holdings:
                warnings.append(f"buy_blocked_holding:{t}:{reason}")
            else:
                excluded[t] = reason

    # --- valuation ----------------------------------------------------------
    px = snap.last_price_base
    held_value = pd.Series({t: holdings[t] * float(px[t]) for t in holdings if t in px.index}, dtype=float)  # incl. short-history
    total_value = float(held_value.sum()) + float(inp.cash)

    # --- exit discipline: review triggers, thesis exits, ruin stops ---------
    exit_rules = ExitRules(m.exit_review_drawdown, m.exit_loss_budget, m.exit_stop_min, m.exit_stop_max,
                           m.qual_max_age_days)
    exits = evaluate_exits(
        holdings, (held_value / total_value).to_dict() if total_value > 0 else {}, snap.close_local,
        snap.last_price_local, inp.entries,
        {t: {"accepted": q.accepted, "veto": q.veto, "as_of": q.as_of} for t, q in inp.qual.items()},
        inp.today, exit_rules,
    )
    stopped: set[str] = set()
    for t, sig in exits.items():
        if "ruin_stop" in sig.reasons and m.stop_exits and t in px.index:
            stopped.add(t)
            vetoed.add(t)
            excluded[t] = "ruin_stop"
        elif sig.action == "review":
            warnings.append(f"exit_review:{t}:{'+'.join(sig.reasons)}")
    eligible = [t for t in priced if t not in vetoed and t not in pea_blocked]
    returns_all = snap.log_returns()
    if not eligible:
        reasons = sorted(set(excluded.values()))
        raise ValueError(f"No eligible asset with sufficient market data ({', '.join(reasons) or 'empty universe'}).")
    if total_value <= 0:
        raise ValueError("Portfolio has no value and no cash.")
    risky_current = float(held_value.sum()) / total_value

    # --- Statman N* ---------------------------------------------------------
    rets = returns_all[eligible]
    bench = inp.benchmark_returns.reindex(returns_all.index) if inp.benchmark_returns is not None else None
    betas_all = asset_betas(rets, bench) if bench is not None and bench.notna().sum() > 120 else None
    statman = None
    if len(eligible) >= 2:
        statman = statman_analysis(
            rets,
            eps=m.eps_convergence,
            investable_capital=total_value,
            fee_per_order=m.fee_per_order,
            n_tranches=m.max_tranches,
            max_fee_drag=m.max_fee_drag,
            target_vol=m.target_vol,
        )
        n_target = statman.n_star
        warnings.extend(statman.warnings)
    else:
        n_target = 1

    # --- selection -----------------------------------------------------------
    keep = [t for t in holdings if t in eligible]
    core = {c.upper() for c in inp.core}
    # Ranking priority: holdings (kept) -> portfolio core lines -> external candidates; score within each tier.
    ranked = (
        _ranking([t for t in eligible if t not in holdings and t in core], inp.scores, rets)
        + _ranking([t for t in eligible if t not in holdings and t not in core], inp.scores, rets)
    )
    fixed = {t.upper(): float(v) for t, v in m.target_weights.items() if v > 0} if m.weighting == "fixed" else {}
    if fixed:
        # Validated target weights: the selection is the target list (minus vetoes / stops / missing data);
        # holdings outside it keep their place in the book and are sold only through bands, vetoes or stops.
        selected = [t for t in fixed if t in eligible] + [t for t in keep if t not in fixed]
        skipped = [{"ticker": t, "reason": excluded.get(t, "not_eligible")} for t in fixed if t not in eligible]
        n_target = len(selected)
    else:
        selected, skipped = select_assets(ranked, rets, max(n_target, len(keep)), keep, set(excluded), m.rho_duplicate)
    if len(keep) > n_target:
        warnings.append(f"holdings_exceed_n_star:{len(keep)}>{n_target}")
    if not selected:
        raise ValueError("Selection is empty.")

    if m.max_drawdown_tolerance and Z_99 * m.target_vol > m.max_drawdown_tolerance:
        warnings.append(
            f"mandate_inconsistent:1y_99pct_loss~{Z_99 * m.target_vol:.1%}>tolerance_{m.max_drawdown_tolerance:.1%}"
        )

    # Frozen lines: held but not targetable (PEA-ineligible). Their value stays, the rest is allocated.
    frozen = [t for t in holdings if (t in pea_blocked or t in short_history) and t not in vetoed and t in px.index]
    frozen_value = float(held_value.reindex(frozen).sum()) if frozen else 0.0
    min_order = m.fee_per_order / m.max_fee_drag if m.fee_per_order > 0 and m.max_fee_drag > 0 else 0.0
    sector_all = inp.sectors if not inp.sectors.empty else None
    unbuyable: list[str] = []

    # Weights -> vol target -> integer allocation. A new line whose target cannot hold one share
    # (price >= target) or one minimum ticket is structurally unbuyable at this capital: it is
    # dropped and the risk budget is re-spread over buyable lines (max 3 passes).
    for _ in range(3):
        sel_rets = rets[selected]
        # Unknown sector = its own group: grouping unknowns would fabricate one giant "sector".
        sector_map = (
            sector_all.reindex(selected).where(lambda x: x.notna(), pd.Series([f"_{t}" for t in selected], index=selected))
            if sector_all is not None else None
        )
        sector_cap = m.max_sector_weight if sector_map is not None else None
        cov_f = ewma_cov(sel_rets)
        cov_l = ledoit_wolf_cov(sel_rets)
        sel_betas = betas_all.reindex(selected) if betas_all is not None else None
        weight_info: dict = {"method": m.weighting}
        if fixed:
            w = pd.Series({t: fixed.get(t, 0.0) for t in selected}, dtype=float)
            w = w / w.sum() if w.sum() > 0 else pd.Series(1.0 / len(selected), index=selected)
            weight_info = {"method": "fixed", "missing_targets": [t for t in fixed if t not in selected]}
            cap_notes = []
        elif m.weighting == "max_diversification" and len(selected) >= 2:
            w, weight_info = max_diversification_weights(cov_l, m.max_weight, sel_betas,
                                                         m.max_beta if sel_betas is not None else None,
                                                         sector_map, sector_cap)
            cap_notes = []
        else:
            w = hrp_weights(sel_rets)
            w, cap_notes = cap_weights(w, m.max_weight, sector_map, sector_cap)
        w_base = w.copy()
        qual_comp = pd.Series({t: inp.qual[t].composite for t in selected
                               if t in inp.qual and inp.qual[t].accepted and inp.qual[t].composite is not None},
                              dtype=float)
        cap_notes2: list[str] = []
        if not fixed:                        # fixed weights were validated with their own sleeve / sector caps
            w = conviction_tilt(w, qual_comp, m.conviction_kappa)
            w, cap_notes2 = cap_weights(w, m.max_weight, sector_map, sector_cap)
        beta_cap = weight_info.get("beta_cap", m.max_beta)
        if not fixed and sel_betas is not None and float(sel_betas.fillna(1.0) @ w) > beta_cap + 0.01:
            w = w_base                       # the qualitative tilt may not breach the beta ceiling
            cap_notes2 = cap_notes2 + ["conviction_tilt_dropped_beta_cap"]

        vt = vol_target_split(w, cov_f, cov_l, m.target_vol, inp.last_risky_target, m.vol_band)

        # VaR limit: hard cap on the risky fraction (overrides vol target and hysteresis).
        # Sleeve sigma = max(EWMA, long run): a calm EWMA must not loosen the limit.
        sleeve_beta = float(sel_betas.fillna(1.0) @ w) if sel_betas is not None else 1.0
        mu_sleeve = m.cash_yield + sleeve_beta * m.equity_premium
        sigma_sleeve = max(vt.sigma_forecast, vt.sigma_longrun)
        var_budget = var_risky_cap(m.max_var, sigma_sleeve, mu_sleeve, m.cash_yield,
                                   m.var_confidence, 1.0, m.var_include_drift)
        var_binding = vt.risky_target > var_budget.risky_cap + 1e-9
        if var_binding:
            vt.risky_target = var_budget.risky_cap
            vt.cash_target = 1.0 - var_budget.risky_cap
            vt.expected_portfolio_vol = var_budget.risky_cap * vt.sigma_forecast
            vt.hysteresis_hold = False
            vt.status = "var_capped"
            vt.notes.append("risky_fraction_capped_by_var_limit")

        # Cash reserve band: while the cash share sits inside [cash_min, cash_max] it is left alone;
        # outside it the plan aims at the middle. The vol overlay may still hold more cash than cash_max.
        if m.cash_max > 0:
            lo, hi = m.cash_min, max(m.cash_max, m.cash_min)
            cur_cash = float(inp.cash) / total_value
            want = cur_cash if lo - 1e-9 <= cur_cash <= hi + 1e-9 else (lo + hi) / 2.0
            if vt.cash_target < want - 1e-9:
                vt.risky_target = 1.0 - want
                vt.cash_target = want
                vt.expected_portfolio_vol = vt.risky_target * vt.sigma_forecast
                vt.notes.append("cash_reserve_band")

        risky_budget = max(0.0, vt.risky_target * total_value - frozen_value)
        target_value = (w * risky_budget).to_dict()
        for t in frozen:
            target_value[t] = float(held_value[t])
        for t in vetoed:
            if t in holdings:
                target_value[t] = 0.0
        cash_target = total_value - sum(target_value.values())
        derisk = (not vt.hysteresis_hold) and vt.risky_target < risky_current - m.vol_band

        specs: list[LineSpec] = []
        band_info: dict[str, dict] = {}
        for t, tv in target_value.items():
            cur_v = float(held_value.get(t, 0.0))
            w_cur, w_tgt = cur_v / total_value, tv / total_value
            threshold = min(m.drift_abs, m.drift_rel * w_tgt) if w_tgt > 0 else 0.0
            outside = abs(w_cur - w_tgt) > threshold + 1e-12
            over, under = cur_v > tv, cur_v < tv
            force = t in vetoed and t in holdings
            frozen_line = t in frozen
            can_buy = under and not frozen_line and not force and t not in pea_blocked
            can_sell = (not frozen_line) and over and m.allow_sells and (outside or derisk)
            band_info[t] = {"w_current": w_cur, "w_target": w_tgt, "band": threshold, "outside_band": outside}
            specs.append(LineSpec(ticker=t, price=float(px[t]), held=holdings.get(t, 0.0), target_value=tv,
                                  can_buy=can_buy, can_sell=can_sell, force_exit=force))

        alloc = allocate_shares(
            specs,
            cash=float(inp.cash),
            fee_fixed=m.fee_per_order,
            fee_bps=m.fee_bps,
            min_order=min_order,
            integer=not m.allow_fractional,
            cash_target=cash_target,
        )
        dropped = [
            l.ticker for l in alloc.lines
            if l.ticker in selected and l.held == 0 and l.final_shares <= 0
            and (l.price >= l.target_value or l.target_value < min_order)
        ]
        if not dropped or len(dropped) >= len(selected):
            break
        unbuyable += dropped
        selected = [t for t in selected if t not in dropped]

    warnings.extend(sorted(set(cap_notes + cap_notes2)))
    if unbuyable:
        warnings.append("unbuyable_at_current_capital:" + ",".join(unbuyable))

    # --- orders ---------------------------------------------------------------
    atr = average_true_range(snap)
    asset_vol = snap.log_returns().std() * math.sqrt(TRADING_DAYS)
    rank_pos = {t: i + 1 for i, t in enumerate(ranked)}
    final_shares = {l.ticker: l.final_shares for l in alloc.lines}
    # Risk before/after on every priced line touched by the plan (selected + frozen + vetoed holdings).
    book = [t for t in dict.fromkeys(selected + frozen + [t for t in vetoed if t in holdings])
            if t in returns_all.columns]
    cov_book = ewma_cov(returns_all[book])
    w_before = held_value.reindex(book).fillna(0.0) / total_value
    w_after = pd.Series({t: final_shares.get(t, 0.0) * float(px[t]) for t in book}, dtype=float) / total_value
    rc_after = risk_contributions(w_after, cov_book) if w_after.sum() > 0 else pd.Series(0.0, index=book)

    orders: list[dict] = []
    for line in alloc.lines:
        t = line.ticker
        if line.buy <= 0 and line.sell <= 0:
            continue
        q = inp.qual.get(t)
        reasons: list[str] = []
        if t in stopped:
            reasons.append("ruin_stop_exit")
        elif t in vetoed:
            reasons.append("qualitative_veto_exit")
        elif line.buy > 0:
            reasons.append("new_line" if line.held == 0 else "underweight")
        else:
            reasons.append("derisk_vol_target" if derisk else "overweight_outside_band")
        if band_info[t]["outside_band"]:
            reasons.append("outside_drift_band")

        rationale = {
            "reasons": reasons,
            "quant_score": _fmt(inp.scores.get(t)) if t in inp.scores.index else None,
            "quant_rank": rank_pos.get(t),
            "qual_composite": _fmt(q.composite, 2) if q and q.accepted else None,
            "qual_as_of": q.as_of.isoformat() if q else None,
            "thesis": q.thesis if q else None,
            "kill_criteria": q.kill_criteria if q else [],
            "veto_reasons": q.veto_reasons if q and t in vetoed else [],
            "w_current": _fmt(band_info[t]["w_current"]),
            "w_target": _fmt(band_info[t]["w_target"]),
            "drift_band": _fmt(band_info[t]["band"]),
            "risk_contribution_after": _fmt(rc_after.get(t)) if t in rc_after.index else None,
            "asset_vol": _fmt(asset_vol.get(t)),
        }
        base = {
            "ticker": t,
            "currency": str(snap.currency.get(t, m.base_currency)),
            "price_local": _fmt(snap.last_price_local.get(t), 4),
            "price_base": _fmt(px[t], 4),
            "held": line.held,
            "final_shares": line.final_shares,
            "rationale": rationale,
        }
        if line.sell > 0:
            orders.append({
                **base,
                "side": "SELL",
                "shares": line.sell,
                "est_amount_base": round(line.sell * line.price, 2),
                "tranches": [{
                    "index": 1, "shares": line.sell, "order_type": "MARKET", "limit_price_local": None,
                    "est_price_base": round(line.price, 4), "est_amount_base": round(line.sell * line.price, 2),
                    "valid_until": today.isoformat(), "trigger": reasons[0],
                }],
                "tranche_plan": None,
            })
        if line.buy > 0:
            st = inp.execution_state.get(t)
            plan = plan_buy_tranches(
                ticker=t,
                shares=line.buy,
                price_local=float(snap.last_price_local[t]),
                fx_to_base=float(snap.fx_to_base[t]),
                atr_local=float(atr[t]),
                asset_vol=float(asset_vol.get(t, m.tranche_vol_ref)),
                today=today,
                started_at=st.started_at if st else None,
                anchor_price_local=st.anchor_price_local if st else None,
                max_tranches=m.max_tranches,
                vol_ref=m.tranche_vol_ref,
                min_order_base=min_order,
                time_stop_days=m.time_stop_days,
                ladder_atr=m.ladder_atr,
                integer=not m.allow_fractional,
            )
            orders.append({
                **base,
                "side": "BUY",
                "shares": line.buy,
                "est_amount_base": round(line.buy * line.price, 2),
                "tranches": [asdict(o) for o in plan.tranches],
                "tranche_plan": {k: v for k, v in plan.to_dict().items() if k != "tranches"},
            })

    orders.sort(key=lambda o: (o["side"] != "SELL", -o["est_amount_base"]))

    # --- diagnostics ---------------------------------------------------------------
    sel_cov_l = cov_l.to_numpy()
    vol_before = portfolio_vol(w_before.to_numpy(), cov_book.to_numpy())
    vol_after = portfolio_vol(w_after.to_numpy(), cov_book.to_numpy())
    wt = w.to_numpy()

    # Risk budget after the plan (whole portfolio: lines + cash sleeve)
    cash_frac = max(0.0, 1.0 - float(w_after.sum()))
    book_betas = betas_all.reindex(book) if betas_all is not None else pd.Series(1.0, index=book)
    book_betas = book_betas.fillna(book_betas.median() if book_betas.notna().any() else 1.0)
    beta_after = float(book_betas @ w_after)
    mu_after = float(((m.cash_yield + book_betas * m.equity_premium) * w_after).sum() + cash_frac * m.cash_yield)
    vol_after_lr = portfolio_vol(w_after.to_numpy(), ledoit_wolf_cov(returns_all[book]).to_numpy())
    sigma_var = max(vol_after, vol_after_lr)
    port_daily = returns_all[book] @ w_after.reindex(book).fillna(0.0) + cash_frac * m.cash_yield / TRADING_DAYS
    boot = bootstrap_var(port_daily, m.var_confidence)
    var_after = parametric_var(sigma_var, mu_after, m.var_confidence, 1.0, m.var_include_drift)
    dr_sleeve = diversification_ratio(wt, sel_cov_l)
    style_after = None
    if not inp.style_premia.empty and w_after.sum() > 0:
        sp = inp.style_premia.reindex(book)
        style_after = float((sp.fillna(0.0) * w_after).sum()) if sp.notna().any() else None
    jensen = jensen_alpha(rets[selected] @ w, bench, m.cash_yield) if bench is not None else None
    model_er_after = None
    if not inp.model_expected_returns.empty and w_after.sum() > 0:
        er = inp.model_expected_returns.reindex(book)
        if er.notna().any():
            model_er_after = float((er.fillna(m.cash_yield + book_betas * m.equity_premium) * w_after).sum()
                                   + cash_frac * m.cash_yield)
    if var_after > m.max_var + 0.005:
        warnings.append(f"var_above_limit_after_plan:{var_after:.1%}>{m.max_var:.0%}")
    if dr_sleeve < m.min_diversification_ratio:
        warnings.append(f"diversification_below_target:{dr_sleeve:.2f}<{m.min_diversification_ratio:.2f}")
    if betas_all is None:
        warnings.append(f"benchmark_unavailable:{m.benchmark}:beta_and_alpha_not_measured")

    research_queue = [
        t for t in selected
        if t not in inp.qual
        or not inp.qual[t].accepted
        or (today - inp.qual[t].as_of).days > m.qual_max_age_days
    ]

    targets = [
        {
            "ticker": t,
            "sector": (str(inp.sectors.get(t)) if t in inp.sectors.index and pd.notna(inp.sectors.get(t)) else None),
            "weight_in_risky": _fmt(w.get(t)),
            "w_target": _fmt(band_info[t]["w_target"]),
            "w_current": _fmt(band_info[t]["w_current"]),
            "target_value": round(target_value[t], 2),
            "final_shares": final_shares.get(t, 0.0),
            "price_base": _fmt(px[t]),
            "asset_vol": _fmt(asset_vol.get(t)),
            "qual_composite": _fmt(inp.qual[t].composite, 2) if t in inp.qual and inp.qual[t].accepted else None,
        }
        for t in target_value
    ]
    targets.sort(key=lambda r: -(r["target_value"] or 0))

    return {
        "portfolio_id": inp.portfolio_id,
        "portfolio_name": inp.portfolio_name,
        "as_of": today.isoformat(),
        "base_currency": m.base_currency,
        "summary": {
            "total_value": round(total_value, 2),
            "cash_before": round(float(inp.cash), 2),
            "cash_after": round(alloc.cash_after, 2),
            "cash_target": round(cash_target, 2),
            "invested_before": round(float(held_value.sum()), 2),
            "risky_current": round(risky_current, 4),
            "n_orders": len(orders),
            "n_buy": sum(1 for o in orders if o["side"] == "BUY"),
            "n_sell": sum(1 for o in orders if o["side"] == "SELL"),
            "est_fees": round(alloc.fees, 2),
            "solver": alloc.solver,
            "solver_status": alloc.status,
            "min_order": round(min_order, 2),
        },
        "risk": {
            "target_vol": m.target_vol,
            "vol_target": vt.to_dict(),
            "portfolio_vol_before": _fmt(vol_before),
            "portfolio_vol_after": _fmt(vol_after),
            "risky_sleeve_vol_longrun": _fmt(portfolio_vol(wt, sel_cov_l)),
            "diversification_ratio": _fmt(diversification_ratio(wt, sel_cov_l), 3),
            "effective_number_of_bets": _fmt(effective_number_of_bets(wt, sel_cov_l), 2),
            "n_lines_target": len(selected),
            "weighting": weight_info,
            "var": {
                "limit": m.max_var, "confidence": m.var_confidence, "horizon_years": 1.0,
                "include_drift": m.var_include_drift,
                "parametric_after": _fmt(var_after),
                "cvar_after": _fmt(parametric_cvar(sigma_var, mu_after, m.var_confidence, 1.0, m.var_include_drift)),
                "bootstrap_after": _fmt(boot["var"]), "bootstrap_cvar_after": _fmt(boot["cvar"]),
                "sigma_used": _fmt(sigma_var), "mu_used": _fmt(mu_after),
                "risky_cap": _fmt(var_budget.risky_cap), "binding": bool(var_binding),
                "within_limit": bool(var_after <= m.max_var + 0.005),
            },
            "beta": {
                "benchmark": m.benchmark, "max_sleeve_beta": m.max_beta,
                "sleeve_beta": _fmt(float(sel_betas.fillna(1.0) @ w)) if sel_betas is not None else None,
                "portfolio_beta_after": _fmt(beta_after) if betas_all is not None else None,
                "floor": weight_info.get("beta_floor"), "relaxed": weight_info.get("beta_cap_relaxed"),
            },
            "diversification": {
                "ratio": _fmt(dr_sleeve, 3), "target_min": m.min_diversification_ratio,
                "status": "good" if dr_sleeve >= m.min_diversification_ratio else "below_target",
            },
            "alpha": {
                "expected_return_after": _fmt(mu_after),
                "expected_return_basis": "CAPM: cash yield + beta x equity premium (used by the VaR limit)",
                "expected_return_factor_model": _fmt(model_er_after),
                "ex_ante_style_premium": _fmt(style_after),
                "in_sample_jensen_alpha": _fmt(jensen["alpha_ann"]) if jensen else None,
                "in_sample_jensen_t": _fmt(jensen["alpha_t"], 2) if jensen else None,
                "in_sample_beta": _fmt(jensen["beta"]) if jensen else None,
                "note": "in-sample alpha of today's weights on past data: biased upward, not a forecast",
            },
        },
        "statman": statman.to_dict() if statman else None,
        "orders": orders,
        "targets": targets,
        "selection": {
            "selected": selected,
            "kept_holdings": keep,
            "skipped": skipped,
            "excluded": [{"ticker": t, "reason": r} for t, r in excluded.items()],
            "frozen": frozen,
            "unbuyable": unbuyable,
        },
        "research_queue": research_queue,
        "exits": {t: sig.to_dict() for t, sig in exits.items()},
        "warnings": sorted(set(warnings)),
    }
