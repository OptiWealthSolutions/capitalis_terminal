"""Tests pour la ligne directrice : pondération, rééquilibrage, objectif.
Réutilise le chargement de données de backtest.py.
Usage : python3 -I strategy_tests.py <data_dir> <out_dir>
"""
import sys, json, runpy
import numpy as np, pandas as pd
from scipy.cluster.hierarchy import linkage, leaves_list
from scipy.spatial.distance import squareform

DATA, OUT = sys.argv[1], sys.argv[2]
# Charge R (rendements mensuels eq, cash, b10, b20, gold, infl) et sig depuis backtest.py
g = runpy.run_path(__file__.replace("strategy_tests.py", "backtest.py"), run_name="lib")
R, sig = g["R"], g["sig"]

ASSETS = ["eq", "b10", "gold", "cash"]
RISKY = ["eq", "b10", "gold"]
START, END = pd.Period("1972-01", "M"), pd.Period("2026-08", "M")
LOOK = 60  # 5 ans d'historique pour estimer covariances

def perf(r):
    infl = R.infl.loc[r.index]; cash = R.cash.loc[r.index]
    yrs = len(r) / 12
    real = (1 + r) / (1 + infl) - 1
    wr = (1 + real).cumprod()
    return {"cagr_real": wr.iloc[-1] ** (1 / yrs) - 1, "vol": r.std() * np.sqrt(12),
            "sharpe": (r - cash).mean() * 12 / (r.std() * np.sqrt(12)),
            "maxdd_real": (wr / wr.cummax() - 1).min()}

# ---------- 1. méthodes de pondération (rééquilibrage trimestriel, poids estimés sur 5 ans passés) ----------
def w_equal(C, mu): return np.ones(len(C)) / len(C)
def w_invvol(C, mu):
    v = 1 / np.sqrt(np.diag(C)); return v / v.sum()
def w_erc(C, mu):  # parité de risque (Spinu) : contributions au risque égales
    from scipy.optimize import minimize
    n = len(C)
    f = lambda y: 0.5 * y @ C @ y - np.sum(np.log(y)) / n
    y = minimize(f, np.ones(n), bounds=[(1e-8, None)] * n).x
    return y / y.sum()
def w_minvar(C, mu):
    from scipy.optimize import minimize
    n = len(C); cons = ({"type": "eq", "fun": lambda w: w.sum() - 1},)
    return minimize(lambda w: w @ C @ w, np.ones(n) / n, bounds=[(0, 1)] * n, constraints=cons).x
def w_maxsharpe(C, mu):  # Markowitz, rendements espérés = moyenne historique 5 ans
    from scipy.optimize import minimize
    n = len(C); cons = ({"type": "eq", "fun": lambda w: w.sum() - 1},)
    f = lambda w: -(w @ mu) / np.sqrt(w @ C @ w)
    return minimize(f, np.ones(n) / n, bounds=[(0, 1)] * n, constraints=cons).x
def w_hrp(C, mu):  # Lopez de Prado
    sd = np.sqrt(np.diag(C)); corr = C / np.outer(sd, sd)
    dist = np.sqrt(np.clip((1 - corr) / 2, 0, None)); np.fill_diagonal(dist, 0)
    order = list(leaves_list(linkage(squareform(dist, checks=False), "single")))
    w = pd.Series(1.0, index=order); clusters = [order]
    def cvar(ix):
        c = C[np.ix_(ix, ix)]; iv = 1 / np.diag(c); iv /= iv.sum(); return iv @ c @ iv
    while clusters:
        clusters = [c[j:k] for c in clusters for j, k in ((0, len(c) // 2), (len(c) // 2, len(c))) if len(c) > 1]
        for i in range(0, len(clusters), 2):
            a, b = clusters[i], clusters[i + 1]
            va, vb = cvar(a), cvar(b); al = 1 - va / (va + vb)
            w[a] *= al; w[b] *= 1 - al
    return w.sort_index().values

METHODS = {"Poids égaux": w_equal, "Inverse volatilité": w_invvol, "Parité de risque (ERC)": w_erc,
           "Variance minimale": w_minvar, "Markowitz max Sharpe": w_maxsharpe, "HRP": w_hrp}

per = R.loc[START:END]
weight_res, avg_w = {}, {}
for name, fn in METHODS.items():
    rets, ws = [], []; w = None
    for p in per.index:
        if w is None or p.month in (1, 4, 7, 10):
            hist = R.loc[:p - 1, ASSETS].iloc[-LOOK:]
            C = hist[RISKY].cov().values * 12; mu = (hist[RISKY].mean() - hist["cash"].mean()).values * 12
            w = fn(C, mu); ws.append(w)
        x = per.loc[p, RISKY].values
        rets.append(float(np.dot(w, x)))
        w = w * (1 + x); w = w / w.sum()
    s = pd.Series(rets, index=per.index)
    W = np.array(ws)
    weight_res[name] = {**perf(s), "turnover": float(np.abs(np.diff(W, axis=0)).sum(axis=1).mean() / 2)}
    avg_w[name] = dict(zip(RISKY, W.mean(axis=0).round(3)))

# ---------- 2. rééquilibrage (portefeuille Gave 3 actifs, cibles fixes) ----------
def target(p):
    s = sig.bond_vs_gold.get(p, 1); s = 1 if np.isnan(s) else s
    t = {"eq": 1/3, "cash": 1/3, "b10": 0.0, "gold": 0.0}
    t["b10" if s == 1 else "gold"] = 1/3
    return t

def run_reb(mode, band=None):
    w = None; prev = None; rets = []; n_reb = 0; tov = 0.0
    for p in per.index:
        t = target(p); key = tuple(k for k, v in t.items() if v > 0)
        tv = np.array([t[a] for a in ASSETS])
        do = w is None or key != prev
        if not do:
            if mode == "monthly": do = True
            elif mode == "quarterly": do = p.month in (1, 4, 7, 10)
            elif mode == "annual": do = p.month == 1
            elif mode == "band_abs": do = np.max(np.abs(w - tv)) > band
            elif mode == "band_rel": do = np.max(np.abs(w - tv)[tv > 0] / tv[tv > 0]) > band
            elif mode == "never": do = False
        if do:
            if w is not None: tov += np.abs(w - tv).sum() / 2; n_reb += 1
            w = tv.copy()
        prev = key
        x = per.loc[p, ASSETS].values
        rets.append(float(w @ x)); w = w * (1 + x); w = w / w.sum()
    s = pd.Series(rets, index=per.index)
    yrs = len(s) / 12
    return {**perf(s), "reb_per_year": n_reb / yrs, "turnover_per_year": tov / yrs}

reb_res = {"Mensuel": run_reb("monthly"), "Trimestriel": run_reb("quarterly"), "Annuel": run_reb("annual"),
           "Bande absolue ±5 pts": run_reb("band_abs", .05), "Bande relative ±20 %": run_reb("band_rel", .20),
           "Bande relative ±25 %": run_reb("band_rel", .25),
           "Jamais (seulement aux bascules)": run_reb("never")}

# ---------- 3. objectif fiable : bootstrap par blocs sur 10 ans ----------
# Base = Gave 3 actifs ; satellite = actions avec surperformance x (paramètre) et vol plus forte (1,3 x actions)
rng = np.random.default_rng(42)
base = g["rets"](g["run"](g["STRATS"]["Gave 3 actifs (oblig. OU or)"]))
eq = per["eq"]; infl = per["infl"]
df = pd.DataFrame({"base": base.loc[per.index], "eq": eq, "infl": infl, "cash": per.cash})
H, BLOCK, NSIM = 120, 12, 20000
starts = np.arange(len(df) - BLOCK)
def boot_paths():
    idx = np.concatenate([np.arange(s, s + BLOCK) for s in rng.choice(starts, H // BLOCK)])
    return df.iloc[idx].values
paths = [boot_paths() for _ in range(NSIM)]
P = np.stack(paths)  # NSIM x H x 4
infl_ann = (1 + P[:, :, 2]).prod(axis=1) ** (12 / H) - 1
goal = {}
# la période 1972-2026 a eu 4,2 % d'inflation moyenne ; on recentre l'inflation sur 2,5 % (hypothèse BCE + marge)
shift = (1.025) ** (1 / 12) - (1 + df.infl.mean())
for wb in [1.0, 0.8, 0.7, 0.6]:
    for alpha in [0.0, 0.03]:  # satellite = actions + alpha/an de surperformance
        sat = P[:, :, 1] + alpha / 12
        r = wb * P[:, :, 0] + (1 - wb) * sat
        nominal = (1 + r + shift).prod(axis=1) ** (12 / H) - 1  # nominal recentré
        wealth = np.cumprod(1 + r + shift, axis=1)
        dd = (wealth / np.maximum.accumulate(wealth, axis=1) - 1).min(axis=1)
        goal[f"base {int(wb*100)} % / sat {int(round((1-wb)*100))} %, alpha {int(alpha*100)} %"] = {
            "median": float(np.median(nominal)), "p10": float(np.percentile(nominal, 10)),
            "p90": float(np.percentile(nominal, 90)),
            "prob_8": float((nominal >= .08).mean()), "prob_10": float((nominal >= .10).mean()),
            "prob_12": float((nominal >= .12).mean()), "prob_15": float((nominal >= .15).mean()),
            "dd_median": float(np.median(dd)), "dd_p10": float(np.percentile(dd, 10))}

def clean(o):
    if isinstance(o, dict): return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (np.floating, float)): return round(float(o), 4)
    return o
json.dump(clean({"weighting": weight_res, "avg_weights": avg_w, "rebalancing": reb_res, "goal": goal}),
          open(f"{OUT}/strategy_results.json", "w"), indent=1, ensure_ascii=False)
pd.set_option("display.width", 220)
print(pd.DataFrame(weight_res).T.round(3).to_string()); print(pd.DataFrame(avg_w).T.to_string())
print(pd.DataFrame(reb_res).T.round(3).to_string()); print(pd.DataFrame(goal).T.round(3).to_string())
