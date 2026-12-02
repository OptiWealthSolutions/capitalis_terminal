"""
Entry tranche scheduler.

n_vol  = clip(ceil(sigma_i / vol_ref), 1, max_tranches)   low-vol line -> single order
n_cost = floor(order_value / min_order)                    each tranche must clear the fee-drag ticket
n      = min(n_vol, n_cost, shares)

New plan      : T1 MARKET now, T2..Tn LIMIT ladder at anchor - k * ladder_atr * ATR.
Running plan  : remaining shares stay on the ladder (anchor frozen, no chasing upward).
Time-stop hit : remainder converts to MARKET. Tranches control regret, not alpha:
                lump sum beats averaging ~2/3 of the time, so the window stays short.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta


@dataclass
class TrancheOrder:
    index: int
    shares: float
    order_type: str                 # MARKET | LIMIT
    limit_price_local: float | None
    est_price_base: float
    est_amount_base: float
    valid_until: str
    trigger: str


@dataclass
class TranchePlan:
    ticker: str
    total_shares: float
    n_tranches: int
    n_by_vol: int
    n_by_cost: int
    asset_vol: float
    atr_local: float
    anchor_price_local: float
    started_at: str
    time_stop_date: str
    time_stop_reached: bool
    is_new_plan: bool
    tranches: list[TrancheOrder] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _split(shares: float, n: int, integer: bool) -> list[float]:
    if integer:
        total = int(round(shares))
        base, rem = divmod(total, n)
        return [float(base + (1 if i < rem else 0)) for i in range(n)]
    return [shares / n] * n


def plan_buy_tranches(
    ticker: str,
    shares: float,
    price_local: float,
    fx_to_base: float,
    atr_local: float,
    asset_vol: float,
    today: date,
    started_at: date | None = None,
    anchor_price_local: float | None = None,
    max_tranches: int = 3,
    vol_ref: float = 0.20,
    min_order_base: float = 0.0,
    time_stop_days: int = 28,
    ladder_atr: float = 1.0,
    integer: bool = True,
) -> TranchePlan:
    if shares <= 0 or price_local <= 0:
        raise ValueError("shares and price must be positive.")

    is_new = started_at is None
    start = started_at or today
    stop = start + timedelta(days=time_stop_days)
    stop_reached = today >= stop
    anchor = min(price_local, anchor_price_local) if anchor_price_local else price_local

    price_base = price_local * fx_to_base
    order_value = shares * price_base
    n_vol = int(min(max(math.ceil(asset_vol / vol_ref - 1e-9), 1), max(max_tranches, 1)))
    n_cost = int(order_value // min_order_base) if min_order_base > 0 else n_vol
    n_cap = int(shares) if integer else n_vol
    n = max(1, min(n_vol, max(n_cost, 1), max(n_cap, 1)))

    if stop_reached:
        n = 1

    sizes = _split(shares, n, integer)
    orders: list[TrancheOrder] = []
    for k, qty in enumerate(sizes):
        if qty <= 0:
            continue
        if stop_reached:
            otype, limit, trig = "MARKET", None, "time_stop_reached"
        elif is_new and k == 0:
            otype, limit, trig = "MARKET", None, "initial_tranche"
        else:
            rung = k if is_new else k + 1
            limit = round(max(0.01, anchor - rung * ladder_atr * atr_local), 2)
            otype, trig = "LIMIT", f"pullback_{rung * ladder_atr:.1f}_atr"
        px_base = (limit if limit is not None else price_local) * fx_to_base
        orders.append(TrancheOrder(
            index=k + 1,
            shares=qty,
            order_type=otype,
            limit_price_local=limit,
            est_price_base=round(px_base, 4),
            est_amount_base=round(qty * px_base, 2),
            valid_until=stop.isoformat(),
            trigger=trig,
        ))

    return TranchePlan(
        ticker=ticker,
        total_shares=shares,
        n_tranches=len(orders),
        n_by_vol=n_vol,
        n_by_cost=n_cost,
        asset_vol=asset_vol,
        atr_local=atr_local,
        anchor_price_local=anchor,
        started_at=start.isoformat(),
        time_stop_date=stop.isoformat(),
        time_stop_reached=stop_reached,
        is_new_plan=is_new,
        tranches=orders,
    )
