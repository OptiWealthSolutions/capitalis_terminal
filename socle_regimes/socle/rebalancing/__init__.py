"""§9 Module rééquilibrage : bande relative de la base (R21), allègement satellites (R22), flux d'abord (R23)."""

from __future__ import annotations


def band_breached(current: dict[str, float], target: dict[str, float], cfg: dict) -> dict[str, bool]:
    """R21 — |w - cible| / cible > 20 % pour un rôle. Un rôle à cible nulle n'est jamais en bande."""
    band = cfg["rebalancing"]["base_band_relative"]
    return {k: (t > 0 and abs(current.get(k, 0.0) - t) / t > band) for k, t in target.items()}


def needs_rebalance(current: dict[str, float], target: dict[str, float], cfg: dict) -> bool:
    return any(band_breached(current, target, cfg).values())


def satellite_trims(current: dict[str, float], target: dict[str, float], cfg: dict) -> dict[str, float]:
    """R22 — allègement d'une ligne au-dessus de 1,5 × sa cible ou de 5 % du total : ramenée à sa cible
    (plafonnée à 5 %). Retourne le poids à vendre par ligne."""
    x = cfg["rebalancing"]["satellite_line_trim_if_above_x_target"]
    cap = cfg["weighting"]["max_weight_per_name_total"]
    out = {}
    for k, w in current.items():
        t = target.get(k, 0.0)
        if (t > 0 and w > x * t) or w > cap:
            out[k] = w - min(t, cap)
    return out


def allocate_cashflow(amount: float, current_value: dict[str, float], target_w: dict[str, float]) -> dict[str, float]:
    """R23 — un apport (ou dividende, produit de vente) va d'abord aux rôles les plus en retard sur leur cible.
    Remplit les écarts du plus grand au plus petit ; le reliquat est réparti au prorata des cibles."""
    total = sum(current_value.values()) + amount
    gaps = {k: max(0.0, target_w[k] * total - current_value.get(k, 0.0)) for k in target_w}
    out = {k: 0.0 for k in target_w}
    left = amount
    for k in sorted(gaps, key=gaps.get, reverse=True):
        take = min(left, gaps[k])
        out[k] += take
        left -= take
    if left > 1e-9:
        s = sum(target_w.values())
        for k in target_w:
            out[k] += left * target_w[k] / s
    return out
