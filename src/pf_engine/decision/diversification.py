"""
Statman optimal number of lines.

Equal-weight N-asset portfolio drawn from a universe with average variance s2 and
average covariance c:   sigma^2(N) = c + (s2 - c) / N   ->   sigma_inf = sqrt(c).

N*_risk : smallest N with sigma(N) <= (1 + eps) * sigma_inf
          N*_risk = ceil((s2 - c) / (((1 + eps)^2 - 1) * c))
N_max   : Statman (1987) marginal-cost argument. Every line costs n_tranches fixed fees;
          a line is only worth holding if fees stay under max_fee_drag of its ticket.
          min_ticket = n_tranches * fee / max_fee_drag ;  N_max = floor(capital / min_ticket)
N*      = min(N*_risk, N_max, universe size)

The empirical curve (bootstrap of random equal-weight subsets) is reported next to the
closed form: it captures heterogeneity the average-based formula hides.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from .risk import average_pairwise, ledoit_wolf_cov


@dataclass
class StatmanCurvePoint:
    n: int
    sigma_theory: float
    sigma_p10: float | None
    sigma_p50: float | None
    sigma_p90: float | None


@dataclass
class StatmanResult:
    universe_size: int
    sigma_bar: float
    rho_bar: float
    sigma_inf: float
    eps: float
    n_star_risk: int
    n_max_cost: int | None
    min_ticket: float | None
    n_star: int
    binding: str                      # risk | cost | universe
    target_vol: float | None
    floor_above_target: bool          # sigma_inf > target_vol -> equities alone cannot reach target
    curve: list[StatmanCurvePoint] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _bootstrap_curve(cov: np.ndarray, n_max: int, n_boot: int, seed: int) -> dict[int, tuple[float, float, float]]:
    rng = np.random.default_rng(seed)
    universe = cov.shape[0]
    out: dict[int, tuple[float, float, float]] = {}
    for n in range(1, n_max + 1):
        idx = np.argsort(rng.random((n_boot, universe)), axis=1)[:, :n]
        sub_sum = cov[idx[:, :, None], idx[:, None, :]].sum(axis=(1, 2))
        sig = np.sqrt(np.clip(sub_sum, 0.0, None)) / n
        p10, p50, p90 = np.percentile(sig, [10, 50, 90])
        out[n] = (float(p10), float(p50), float(p90))
    return out


def statman_analysis(
    returns: pd.DataFrame,
    eps: float = 0.10,
    investable_capital: float = 20_000.0,
    fee_per_order: float = 2.0,
    n_tranches: int = 3,
    max_fee_drag: float = 0.005,
    target_vol: float | None = None,
    curve_max: int = 60,
    n_boot: int = 200,
    seed: int = 7,
) -> StatmanResult:
    if returns.shape[1] < 2:
        raise ValueError("Statman analysis requires at least 2 assets.")
    if not 0 < eps < 1:
        raise ValueError("eps must be in (0, 1).")

    cov = ledoit_wolf_cov(returns).to_numpy()
    universe = cov.shape[0]
    var_bar, cov_bar, rho_bar = average_pairwise(cov)
    warnings: list[str] = []

    if cov_bar <= 1e-10:
        # Non-positive average covariance: diversification drives vol toward zero, no plateau.
        sigma_inf = 0.0
        n_star_risk = universe
        warnings.append("non_positive_average_covariance")
    else:
        sigma_inf = math.sqrt(cov_bar)
        n_star_risk = max(1, math.ceil((var_bar - cov_bar) / (((1.0 + eps) ** 2 - 1.0) * cov_bar)))

    if fee_per_order > 0 and max_fee_drag > 0:
        min_ticket = max(1, n_tranches) * fee_per_order / max_fee_drag
        n_max_cost = max(1, int(investable_capital // min_ticket))
    else:
        min_ticket, n_max_cost = None, None

    candidates = {"risk": n_star_risk, "universe": universe}
    if n_max_cost is not None:
        candidates["cost"] = n_max_cost
    binding = min(candidates, key=lambda k: (candidates[k], k != "risk"))
    n_star = int(candidates[binding])

    if binding == "universe":
        warnings.append("universe_too_small_for_convergence")
    if binding == "cost":
        warnings.append("fees_cap_number_of_lines")

    floor_above = bool(target_vol is not None and sigma_inf > target_vol)
    if floor_above:
        warnings.append("diversification_floor_above_target_vol")

    upper = min(curve_max, universe)
    boot = _bootstrap_curve(cov, upper, n_boot, seed)
    grid = range(1, max(curve_max, upper) + 1)
    curve = [
        StatmanCurvePoint(
            n=n,
            sigma_theory=float(math.sqrt(max(cov_bar + (var_bar - cov_bar) / n, 0.0))),
            sigma_p10=boot[n][0] if n in boot else None,
            sigma_p50=boot[n][1] if n in boot else None,
            sigma_p90=boot[n][2] if n in boot else None,
        )
        for n in grid
    ]

    return StatmanResult(
        universe_size=universe,
        sigma_bar=float(math.sqrt(var_bar)),
        rho_bar=rho_bar,
        sigma_inf=sigma_inf,
        eps=eps,
        n_star_risk=n_star_risk,
        n_max_cost=n_max_cost,
        min_ticket=min_ticket,
        n_star=n_star,
        binding=binding,
        target_vol=target_vol,
        floor_above_target=floor_above,
        curve=curve,
        warnings=warnings,
    )
