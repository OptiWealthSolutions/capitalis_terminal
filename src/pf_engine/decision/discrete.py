"""
Integer share allocation (MILP).

Minimizes   sum_i |(h_i + b_i - s_i) p_i - T_i|  +  fee * (#orders)  +  bps * turnover
subject to  cash budget, per-order minimum ticket (fee drag cap), buy/sell permissions.

Replaces the per-line `max(1, round(budget / price))` heuristic, which forced one share
even when price > budget (e.g. 900 EUR share on a 400 EUR line -> 2x overweight).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp


@dataclass
class LineSpec:
    ticker: str
    price: float          # base currency
    held: float           # current shares (may be fractional if broker allows)
    target_value: float   # base currency
    can_buy: bool
    can_sell: bool
    force_exit: bool = False


@dataclass
class LineResult:
    ticker: str
    held: float
    buy: float
    sell: float
    final_shares: float
    price: float
    target_value: float
    final_value: float
    deviation: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AllocationResult:
    lines: list[LineResult]
    cash_before: float
    cash_after: float
    fees: float
    solver: str           # milp | milp_fractional | greedy
    status: str


def _fees(buy_val: np.ndarray, sell_val: np.ndarray, n_orders: int, fee_fixed: float, fee_bps: float) -> float:
    return float(n_orders * fee_fixed + fee_bps * (buy_val.sum() + sell_val.sum()))


def _greedy(lines: list[LineSpec], cash: float, fee_fixed: float, fee_bps: float,
            min_order: float, integer: bool, cash_target: float | None = None) -> AllocationResult:
    p = np.array([l.price for l in lines])
    h = np.array([l.held for l in lines])
    t = np.array([l.target_value for l in lines])
    sell = np.where([l.force_exit for l in lines], h, 0.0)
    cash_avail = (cash - (cash_target or 0.0) + float((sell * p).sum()) * (1 - fee_bps)
                  - fee_fixed * int((sell > 0).sum()))
    gap = np.where([l.can_buy for l in lines], np.clip(t - h * p, 0.0, None), 0.0)
    want = gap / p
    buy = np.floor(want) if integer else want
    buy = np.where(buy * p >= min_order, buy, 0.0)
    cost = (buy * p).sum() * (1 + fee_bps) + fee_fixed * int((buy > 0).sum())
    if cost > cash_avail and cost > 0:
        scale = max(cash_avail, 0.0) / cost
        buy = np.floor(buy * scale) if integer else buy * scale
        buy = np.where(buy * p >= min_order, buy, 0.0)
    return _finalize(lines, buy, sell, cash, fee_fixed, fee_bps, "greedy", "ok")


def _finalize(lines: list[LineSpec], buy: np.ndarray, sell: np.ndarray, cash: float,
              fee_fixed: float, fee_bps: float, solver: str, status: str) -> AllocationResult:
    p = np.array([l.price for l in lines])
    h = np.array([l.held for l in lines])
    t = np.array([l.target_value for l in lines])
    final = h + buy - sell
    n_orders = int((buy > 1e-9).sum() + (sell > 1e-9).sum())
    fees = _fees(buy * p, sell * p, n_orders, fee_fixed, fee_bps)
    cash_after = cash - float((buy * p).sum()) + float((sell * p).sum()) - fees
    out = [
        LineResult(
            ticker=l.ticker, held=float(h[i]), buy=float(buy[i]), sell=float(sell[i]),
            final_shares=float(final[i]), price=float(p[i]), target_value=float(t[i]),
            final_value=float(final[i] * p[i]), deviation=float(final[i] * p[i] - t[i]),
        )
        for i, l in enumerate(lines)
    ]
    return AllocationResult(lines=out, cash_before=cash, cash_after=cash_after, fees=fees,
                            solver=solver, status=status)


def allocate_shares(
    lines: list[LineSpec],
    cash: float,
    fee_fixed: float = 0.0,
    fee_bps: float = 0.0,
    min_order: float = 0.0,
    integer: bool = True,
    time_limit: float = 5.0,
    cash_target: float | None = None,
) -> AllocationResult:
    """cash_target: the cash sleeve from vol targeting; |cash_after - cash_target| is penalized
    like any line deviation, so the solver never drains the sleeve to fill underweights."""
    n = len(lines)
    if n == 0:
        return AllocationResult([], cash, cash, 0.0, "none", "empty")

    p = np.array([l.price for l in lines], dtype=float)
    if (p <= 0).any() or not np.isfinite(p).all():
        raise ValueError("All prices must be positive and finite.")
    h = np.array([l.held for l in lines], dtype=float)
    t = np.array([l.target_value for l in lines], dtype=float)
    can_buy = np.array([l.can_buy and not l.force_exit for l in lines])
    can_sell = np.array([l.can_sell or l.force_exit for l in lines])
    force = np.array([l.force_exit for l in lines])

    wealth = cash + float((h * p).sum())
    ub_buy = np.where(can_buy, np.floor(wealth / p) + 1.0, 0.0)
    ub_sell = np.where(can_sell, np.where(integer & ~force, np.floor(h), h), 0.0)
    lb_sell = np.where(force, h, 0.0)

    # x = [b, s, y, z, d, d_cash]
    nv = 5 * n + 1
    B, S, Y, Z, D = (slice(k * n, (k + 1) * n) for k in range(5))
    DC = 5 * n
    c = np.zeros(nv)
    c[DC] = 1.0 if cash_target is not None else 0.0
    c[B] = fee_bps * p
    c[S] = fee_bps * p
    c[Y] = fee_fixed
    c[Z] = fee_fixed
    c[D] = 1.0

    rows, lo, hi = [], [], []
    eye = np.eye(n)

    def block(**parts: np.ndarray) -> np.ndarray:
        m = np.zeros((n, nv))
        for name, mat in parts.items():
            m[:, {"b": B, "s": S, "y": Y, "z": Z, "d": D}[name]] = mat
        return m

    # deviation, both signs
    rows.append(block(b=eye * p, s=-eye * p, d=-eye)); lo.append(np.full(n, -np.inf)); hi.append(t - h * p)
    rows.append(block(b=-eye * p, s=eye * p, d=-eye)); lo.append(np.full(n, -np.inf)); hi.append(h * p - t)
    # order indicators
    rows.append(block(b=eye, y=-eye * ub_buy)); lo.append(np.full(n, -np.inf)); hi.append(np.zeros(n))
    rows.append(block(s=eye, z=-eye * np.maximum(h, 1e-9))); lo.append(np.full(n, -np.inf)); hi.append(np.zeros(n))
    # minimum ticket per order (forced exits exempt: a residual line must be closable)
    if min_order > 0:
        rows.append(block(b=eye * p, y=-eye * min_order)); lo.append(np.zeros(n)); hi.append(np.full(n, np.inf))
        sell_min = np.where(force, 0.0, min_order)
        rows.append(block(s=eye * p, z=-eye * sell_min)); lo.append(np.zeros(n)); hi.append(np.full(n, np.inf))
    # cash budget
    cash_row = np.zeros((1, nv))
    cash_row[0, B] = p * (1 + fee_bps)
    cash_row[0, S] = -p * (1 - fee_bps)
    cash_row[0, Y] = fee_fixed
    cash_row[0, Z] = fee_fixed
    rows.append(cash_row); lo.append(np.array([-np.inf])); hi.append(np.array([cash]))
    if cash_target is not None:
        # cash_after = cash - a.x ;  d_cash >= |cash_after - cash_target|
        up = cash_row.copy(); up[0, DC] = 1.0
        dn = cash_row.copy(); dn[0, DC] = -1.0
        rows.append(up); lo.append(np.array([cash - cash_target])); hi.append(np.array([np.inf]))
        rows.append(dn); lo.append(np.array([-np.inf])); hi.append(np.array([cash - cash_target]))

    A = np.vstack(rows)
    lb = np.concatenate([np.zeros(n), lb_sell, np.zeros(n), np.where(force, 1.0, 0.0), np.zeros(n), [0.0]])
    ub = np.concatenate([ub_buy, ub_sell, np.where(can_buy, 1.0, 0.0), np.where(can_sell, 1.0, 0.0),
                         np.full(n, np.inf), [np.inf if cash_target is not None else 0.0]])
    lb = np.minimum(lb, ub)

    integrality = np.zeros(nv)
    if integer:
        integrality[B] = 1
        integrality[S] = np.where(force, 0, 1)
    integrality[Y] = 1
    integrality[Z] = 1

    try:
        res = milp(
            c,
            integrality=integrality,
            bounds=Bounds(lb, ub),
            constraints=[LinearConstraint(A, np.concatenate(lo), np.concatenate(hi))],
            options={"time_limit": time_limit, "disp": False},
        )
    except Exception:  # pragma: no cover - solver availability
        res = None

    if res is None or res.x is None:
        return _greedy(lines, cash, fee_fixed, fee_bps, min_order, integer, cash_target)

    x = res.x
    buy = np.clip(x[B], 0.0, None)
    sell = np.clip(x[S], 0.0, None)
    if integer:
        buy = np.round(buy)
        sell = np.where(force, h, np.round(sell))
    buy[buy < 1e-9] = 0.0
    sell[sell < 1e-9] = 0.0
    status = "optimal" if res.status == 0 else f"feasible:{res.message}"
    return _finalize(lines, buy, sell, cash, fee_fixed, fee_bps, "milp" if integer else "milp_fractional", status)
