"""§7 Module pondération : HRP (covariance Ledoit-Wolf, 36 mois) dans une poche satellite, repli inverse-vol ;
plafonds R15."""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import leaves_list, linkage
from scipy.spatial.distance import squareform
from sklearn.covariance import LedoitWolf


def ledoit_wolf_cov(returns: pd.DataFrame) -> pd.DataFrame:
    lw = LedoitWolf().fit(returns.values)
    return pd.DataFrame(lw.covariance_, index=returns.columns, columns=returns.columns)


def inverse_vol(cov: pd.DataFrame) -> pd.Series:
    iv = 1 / np.sqrt(np.diag(cov.values))
    return pd.Series(iv / iv.sum(), index=cov.index)


def hrp(cov: pd.DataFrame) -> pd.Series:
    """Hierarchical Risk Parity (López de Prado 2016) : distance de corrélation, liaison simple, bissection."""
    if len(cov) == 1:
        return pd.Series(1.0, index=cov.index)
    sd = np.sqrt(np.diag(cov.values))
    corr = cov.values / np.outer(sd, sd)
    dist = np.sqrt(np.clip((1 - corr) / 2, 0, None))
    np.fill_diagonal(dist, 0)
    order = leaves_list(linkage(squareform(dist, checks=False), "single"))
    items = [cov.index[i] for i in order]
    w = pd.Series(1.0, index=items)
    clusters = [items]
    while clusters:
        clusters = [c[j:k] for c in clusters for j, k in ((0, len(c) // 2), (len(c) // 2, len(c))) if len(c) > 1]
        for i in range(0, len(clusters), 2):
            a, b = clusters[i], clusters[i + 1]
            va, vb = (_cluster_var(cov, a), _cluster_var(cov, b))
            alpha = 1 - va / (va + vb)
            w[a] *= alpha
            w[b] *= 1 - alpha
    return w.reindex(cov.index)


def _cluster_var(cov: pd.DataFrame, names: list) -> float:
    c = cov.loc[names, names]
    iv = inverse_vol(c)
    return float(iv.values @ c.values @ iv.values)


def pocket_weights(returns: pd.DataFrame, cfg: dict) -> tuple[pd.Series, str]:
    """Poids relatifs dans la poche. HRP si ≥ 2 titres avec 36 mois complets, sinon inverse-vol, sinon égal."""
    n = cfg["weighting"]["cov_window_months"]
    r = returns.tail(n)
    full = [c for c in r if r[c].notna().sum() == n]
    if len(full) >= 2 and len(full) == r.shape[1]:
        cov = ledoit_wolf_cov(r[full])
        if cfg["weighting"]["satellite_method"] == "HRP":
            return hrp(cov), "HRP (Ledoit-Wolf, 36 mois)"
        return inverse_vol(cov), "inverse_vol"
    if r.shape[1] >= 1:
        vol = r.std().replace(0, np.nan)
        if vol.notna().all():
            iv = 1 / vol
            return iv / iv.sum(), "inverse_vol (historique < 36 mois pour au moins un titre)"
    return pd.Series(1 / r.shape[1], index=r.columns), "poids égaux (repli)"


def apply_caps(w_total: pd.Series, sectors: pd.Series, cfg: dict) -> tuple[pd.Series, list[str]]:
    """R15 — plafond 5 % du total par titre, plafond par secteur (cf. note), plancher 1 %. L'excédent coupé va en
    cash (il n'est pas redistribué, pour ne jamais pousser un autre titre au-delà de son poids HRP).
    Note : « 10 % des satellites par secteur » est appliqué comme 10 % du portefeuille total en satellites
    (= 2 titres × 5 %, cohérent avec names_per_sector), interprétation à confirmer."""
    wc = cfg["weighting"]
    notes = []
    w = w_total.copy()
    over = w > wc["max_weight_per_name_total"]
    if over.any():
        notes.append("R15 plafond titre : " + ", ".join(f"{t} {w[t]:.1%}->5 %" for t in w[over].index))
        w[over] = wc["max_weight_per_name_total"]
    for sec, idx in sectors.reindex(w.index).groupby(sectors.reindex(w.index)).groups.items():
        s = w[idx].sum()
        cap = wc["max_weight_per_sector_in_satellites"]
        if s > cap + 1e-12:
            w[idx] *= cap / s
            notes.append(f"R15 plafond secteur {sec} : {s:.1%} -> {cap:.0%}")
    low = w < wc["min_weight_per_name_total"]
    if low.any():
        notes.append("R15 plancher 1 % : retirés " + ", ".join(w[low].index))
        w = w[~low]
    return w, notes
