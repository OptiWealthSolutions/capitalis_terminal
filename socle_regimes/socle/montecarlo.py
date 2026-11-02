"""Projections Monte Carlo de l'equity des comptes (portefeuille cible du jour, poids fixes rééquilibrés chaque mois).

Données : rendements mensuels en EUR de chaque ligne sur la fenêtre `montecarlo.start` -> dernier mois clos
(actions US rendement total, hors US cours seuls, ETF / ETC : clôtures IBKR ; or 4GLD = GLD converti en EUR ;
le tampon de cash ne rapporte rien).

Quatre variantes, 20 000 trajectoires chacune (graine fixe) :
- « bootstrap » (central) : blocs de longueur aléatoire (bootstrap stationnaire, moyenne `block_mean` mois) tirés
  dans l'historique, lignes tirées ensemble (corrélations, queues épaisses et krachs conservés). Actions recentrées
  sur la moyenne du marché (SPY en EUR) : le panier d'aujourd'hui appliqué au passé hérite des gagnants connus (biais
  de sélection) ; on garde leur volatilité et leurs corrélations, pas leur surperformance. Fonds monétaire recentré
  sur son rendement des 12 derniers mois (la décennie inclut les taux négatifs).
- « long_terme » : même tirage, mais actions et or recentrés sur leurs moyennes réelles 1972-2026 + inflation
  supposée (`objective.inflation_assumption`) : retire l'effet d'une décennie exceptionnelle pour le S&P 500 et l'or.
- « gbm » : mouvement brownien géométrique sur la série du portefeuille recentrée, avec incertitude des paramètres
  (μ tiré dans sa loi d'échantillonnage, σ² dans sa loi du χ²) : élargit les queues quand l'historique est court.
- « brut » : bootstrap sur l'historique non corrigé (borne haute, biais de sélection inclus).

Aucun impôt (CTO : flat tax à la vente seulement), frais d'entrée du jour déduits du capital de départ.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import data, risk, roles

EQUITY_ROLES = ("croissance_monde", "croissance_energie")


def returns_matrix(o: dict, cfg: dict, currencies: dict[str, str]) -> tuple[pd.DataFrame, pd.Series]:
    """Rendements mensuels EUR des lignes du portefeuille cible et leurs poids (somme = part investie)."""
    lines = o["lines"]
    w = lines.groupby("symbol")["weight"].sum()
    R = risk.lines_returns_eur(lines, currencies, cfg["montecarlo"]["start"], o["month"])
    return R[w.index], w


def market_eur(R: pd.DataFrame) -> pd.Series:
    """SPY (cours, IBKR) converti en EUR sur la fenêtre de R."""
    fx = risk.fx_month_end()
    spy = data.ibkr_monthly("SPY")
    return (spy * fx["USD"].reindex(spy.index)).pct_change(fill_method=None).reindex(R.index)


def recentre(R: pd.DataFrame, targets: dict[str, float]) -> pd.DataFrame:
    """Moyenne mensuelle de chaque ligne remplacée par sa cible ; écarts à la moyenne (vol, corrélations) conservés."""
    out = R.copy()
    for s, m in targets.items():
        if s in out:
            out[s] = out[s] - out[s].mean() + m
    return out


def long_run_means(cfg: dict) -> dict[str, float]:
    """Moyennes mensuelles 1972-2026 (recherche §A), en réel puis inflation supposée (annexe A.8)."""
    r = risk.research_returns()
    r = r[r.index >= pd.Period("1972-01", "M")]
    pi = (1 + cfg["objective"]["inflation_assumption"]) ** (1 / 12)
    return {k: float(((1 + r[k]) / (1 + r["infl"]) * pi - 1).mean()) for k in ("eq", "gold", "b10")}


def targets(R: pd.DataFrame, lines: pd.DataFrame, eq_mean: float, extra: dict[str, float]) -> dict[str, float]:
    eq = lines[(lines["block"] == "satellite") | lines["role"].isin(EQUITY_ROLES)]["symbol"].unique()
    t = {s: eq_mean for s in eq}
    t.update(extra)
    return t


def stationary_bootstrap(X: np.ndarray, horizon: int, n: int, block_mean: float, rng) -> np.ndarray:
    """Politis-Romano : indices de mois tirés par blocs de longueur géométrique (moyenne `block_mean`), circulaire."""
    T = len(X)
    idx = np.empty((n, horizon), dtype=int)
    idx[:, 0] = rng.integers(0, T, n)
    new = rng.random((n, horizon)) < 1.0 / block_mean
    jump = rng.integers(0, T, (n, horizon))
    for t in range(1, horizon):
        idx[:, t] = np.where(new[:, t], jump[:, t], (idx[:, t - 1] + 1) % T)
    return X[idx]


def gbm_paths(p: np.ndarray, horizon: int, n: int, rng) -> np.ndarray:
    """GBM mensuel sur log(1 + p), avec incertitude des paramètres (μ ~ N(μ̂, σ̂/√T), σ² ~ σ̂²(T−1)/χ²(T−1))."""
    x = np.log1p(p)
    T = len(x)
    mu, sd = x.mean(), x.std(ddof=1)
    sig2 = sd ** 2 * (T - 1) / rng.chisquare(T - 1, n)
    mus = rng.normal(mu, sd / np.sqrt(T), n)
    z = rng.standard_normal((n, horizon))
    return np.expm1(mus[:, None] + np.sqrt(sig2)[:, None] * z)


def metrics(paths: np.ndarray, horizons: list[int]) -> dict:
    """Paths = rendements mensuels du portefeuille (n × horizon). Valeurs relatives à 1 € investi."""
    wealth = np.cumprod(1 + paths, axis=1)
    peak = np.maximum.accumulate(np.concatenate([np.ones((len(wealth), 1)), wealth], axis=1), axis=1)[:, 1:]
    dd = wealth / peak - 1
    out = {}
    for h in horizons:
        v = wealth[:, h - 1]
        r = v - 1
        mdd = dd[:, :h].min(axis=1)
        q5 = np.percentile(r, 5)
        out[str(h)] = {
            "mean": float(r.mean()), "median": float(np.median(r)),
            "p1": float(np.percentile(r, 1)), "p5": float(q5), "p25": float(np.percentile(r, 25)),
            "p75": float(np.percentile(r, 75)), "p95": float(np.percentile(r, 95)),
            "cvar5": float(r[r <= q5].mean()), "p_loss": float((r < 0).mean()),
            "p_loss5": float((r < -0.05).mean()), "p_loss10": float((r < -0.10).mean()),
            "cagr_median": float(np.median(v) ** (12 / h) - 1),
            "mdd_median": float(np.median(mdd)), "mdd_p5": float(np.percentile(mdd, 5)),
            "p_dd10": float((mdd < -0.10).mean()), "p_dd20": float((mdd < -0.20).mean())}
    return out


def fan(paths: np.ndarray) -> dict:
    """Quantiles mensuels de la richesse (1 € au départ) pour le graphique en éventail."""
    w = np.cumprod(1 + paths, axis=1)
    q = {k: np.percentile(w, p, axis=0) for k, p in (("p5", 5), ("p25", 25), ("p50", 50), ("p75", 75), ("p95", 95))}
    return {k: [1.0] + [round(float(x), 5) for x in v] for k, v in q.items()}


def worst_windows(o: dict, cfg: dict, horizons: list[int]) -> dict:
    """Pire fenêtre glissante 1972-2026 (USD, séries de recherche) avec les poids du jour par classe : actions, or,
    obligations 10 ans, monétaire (taux court) ; tampon de cash à 0. Couvre 1973-74, 2000-02, 2008, 2022."""
    L = o["lines"]
    eq = L[(L["block"] == "satellite") | L["role"].isin(EQUITY_ROLES)]["weight"].sum()
    wts = {"eq": eq, "gold": L.loc[L["role"] == "antifragile_or", "weight"].sum(),
           "b10": L.loc[L["role"].isin(["obligations_etat", "obligations_gave"]), "weight"].sum(),
           "cash": L.loc[L["role"] == "cash_monetaire", "weight"].sum()}
    r = risk.research_returns()
    r = r[r.index >= pd.Period("1972-01", "M")]
    p = sum(r[k] * w for k, w in wts.items())
    out = {"weights": {k: float(v) for k, v in wts.items()}, "start": str(p.index[0]), "end": str(p.index[-1])}
    for h in horizons:
        roll = (1 + p).rolling(h).apply(np.prod, raw=True) - 1
        i = roll.idxmin()
        out[str(h)] = {"ret": float(roll.min()), "end": str(i), "begin": str(i - h + 1)}
    return out


def run(o: dict, cfg: dict, entry_cost_eur: dict[str, float] | None = None) -> dict:
    """Projections du portefeuille cible `o` (sortie de run.run) pour chaque compte et le total."""
    mc = cfg["montecarlo"]
    cur = data.universe().drop_duplicates("symbol").set_index("symbol")["currency"].to_dict()
    cur.update(roles.mode_a_currencies(cfg, history=True))
    R, w = returns_matrix(o, cfg, cur)
    mkt = market_eur(R)
    roles_of = o["lines"].drop_duplicates("symbol").set_index("symbol")["role"]
    mmf = {s: float(R[s].tail(12).mean()) for s in R if roles_of.get(s) == "cash_monetaire"}
    Rd = recentre(R, targets(R, o["lines"], float(mkt.mean()), mmf))
    lr = long_run_means(cfg)
    gold = {s: lr["gold"] for s in R if roles_of.get(s) == "antifragile_or" and o.get("mode") == "A"}
    Rl = recentre(R, targets(R, o["lines"], lr["eq"], {**mmf, **gold}))
    H = max(mc["horizons_months"])
    rng = np.random.default_rng(mc["seed"])
    port_d = (Rd.values * w.values).sum(axis=1)          # cash (1 − Σw) à rendement nul
    port_l = (Rl.values * w.values).sum(axis=1)
    port_b = (R.values * w.values).sum(axis=1)
    sims = {
        "bootstrap": stationary_bootstrap(port_d, H, mc["n_sims"], mc["block_mean"], rng),
        "long_terme": stationary_bootstrap(port_l, H, mc["n_sims"], mc["block_mean"], rng),
        "gbm": gbm_paths(port_d, H, mc["n_sims"], rng),
        "brut": stationary_bootstrap(port_b, H, mc["n_sims"], mc["block_mean"], rng),
    }
    accounts = dict(o["accounts"])
    accounts["TOTAL"] = sum(accounts.values())
    costs = dict(entry_cost_eur or {})
    costs.setdefault("TOTAL", sum(v for k, v in costs.items() if k != "TOTAL"))
    hist = {"start": str(R.index[0]), "end": str(R.index[-1]), "months": len(R),
            "ann_return_debiased": float((1 + port_d).prod() ** (12 / len(port_d)) - 1),
            "ann_return_long_run": float((1 + port_l).prod() ** (12 / len(port_l)) - 1),
            "long_run_eq": float((1 + lr["eq"]) ** 12 - 1), "long_run_gold": float((1 + lr["gold"]) ** 12 - 1),
            "mmf_12m": float((1 + np.mean(list(mmf.values()))) ** 12 - 1) if mmf else None,
            "ann_return_raw": float((1 + port_b).prod() ** (12 / len(port_b)) - 1),
            "ann_vol": float(port_d.std(ddof=1) * np.sqrt(12)),
            "market_ann": float((1 + mkt.fillna(0)).prod() ** (12 / len(mkt)) - 1),
            "invested": float(w.sum())}
    out = {"hist": hist, "horizons": mc["horizons_months"], "n_sims": mc["n_sims"], "accounts": {}, "methods": {}}
    out["worst"] = worst_windows(o, cfg, mc["horizons_months"])
    for k, p in sims.items():
        out["methods"][k] = {"metrics": metrics(p, mc["horizons_months"]), "fan": fan(p)}
    for a, cap in accounts.items():
        c = float(costs.get(a, 0.0))
        out["accounts"][a] = {"capital": cap, "entry_cost": round(c, 2), "start_value": round(cap - c, 2)}
    return out
