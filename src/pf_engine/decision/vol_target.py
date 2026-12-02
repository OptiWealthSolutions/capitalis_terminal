"""
Volatility targeting overlay: risky sleeve vs cash sleeve.

risky* = clip(target_vol / sigma_forecast, min_risky, max_risky)   (no leverage by default)
Hysteresis on the MODEL signal: if |risky* - last committed risky*| < band, keep the last target.
Measured against the last target, not the current invested share, so a cash contribution
(which mechanically lowers the invested share) is still deployed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from .risk import portfolio_vol


@dataclass
class VolTargetResult:
    target_vol: float
    sigma_forecast: float          # EWMA, risky sleeve fully invested
    sigma_longrun: float           # Ledoit-Wolf, risky sleeve fully invested
    risky_raw: float
    risky_target: float
    risky_reference: float | None  # last committed target
    cash_target: float
    expected_portfolio_vol: float  # risky_target * sigma_forecast
    hysteresis_hold: bool
    status: str                    # on_target | under_target | capped
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def vol_target_split(
    weights: pd.Series,
    cov_forecast: pd.DataFrame,
    cov_longrun: pd.DataFrame,
    target_vol: float,
    risky_reference: float | None = None,
    band: float = 0.05,
    min_risky: float = 0.0,
    max_risky: float = 1.0,
) -> VolTargetResult:
    if target_vol <= 0:
        raise ValueError("target_vol must be > 0.")
    idx = list(weights.index)
    w = weights.to_numpy(dtype=float)
    sig_f = portfolio_vol(w, cov_forecast.loc[idx, idx].to_numpy())
    sig_l = portfolio_vol(w, cov_longrun.loc[idx, idx].to_numpy())
    notes: list[str] = []

    raw = target_vol / sig_f if sig_f > 0 else max_risky
    risky = float(np.clip(raw, min_risky, max_risky))
    status = "on_target"
    if raw > max_risky + 1e-9:
        status = "under_target"
        notes.append("risky_sleeve_vol_below_target_no_leverage")
    elif raw < min_risky - 1e-9:
        status = "capped"
        notes.append("min_risky_floor_binding")

    hold = False
    if risky_reference is not None and abs(risky - risky_reference) < band:
        risky = float(np.clip(risky_reference, min_risky, max_risky))
        hold = True

    return VolTargetResult(
        target_vol=target_vol,
        sigma_forecast=sig_f,
        sigma_longrun=sig_l,
        risky_raw=float(raw),
        risky_target=risky,
        risky_reference=risky_reference,
        cash_target=1.0 - risky,
        expected_portfolio_vol=risky * sig_f,
        hysteresis_hold=hold,
        status=status,
        notes=notes,
    )
