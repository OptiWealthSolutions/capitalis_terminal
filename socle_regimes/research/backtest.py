"""Backtest des allocations inspirées des grands gérants (Browne, Gave, Dalio, Buffett, PTJ).
Données mensuelles US : S&P 500 (Shiller), taux 10 ans, CPI, or, WTI, T-bill 3 mois.
Usage : python3 -I backtest.py <data_dir> <out_dir>
"""
import sys, json
import numpy as np, pandas as pd

DATA, OUT = sys.argv[1], sys.argv[2]

# ---------- chargement ----------
def mper(s):  # -> pandas Period mensuelle
    return pd.PeriodIndex(pd.to_datetime(s), freq="M")

sh = pd.read_csv(f"{DATA}/shiller.csv")
sh.index = mper(sh["Date"]); spx = sh["SP500"]; div = sh["Dividend"]
gs10 = pd.read_csv(f"{DATA}/gs10.csv"); gs10.index = mper(gs10["Date"]); gs10 = gs10["Rate"]
cpi = pd.read_csv(f"{DATA}/cpi.csv"); cpi.index = mper(cpi["Date"]); cpi = cpi["Index"]
gold = pd.read_csv(f"{DATA}/gold.csv"); gold.index = mper(gold["Date"]); gold = gold["Price"]
wti = pd.read_csv(f"{DATA}/wti.csv"); wti.index = mper(wti["Date"]); wti = wti["Price"]

import statsmodels.api as sm
md = sm.datasets.macrodata.load_pandas().data
rows = []
for _, r in md.iterrows():
    for k in range(3):
        rows.append((pd.Period(year=int(r.year), month=int((r.quarter - 1) * 3 + 1 + k), freq="M"), r.tbilrate))
tb = pd.Series(dict(rows))
late = pd.read_csv(f"{DATA}/tbill_2009_2026.txt", sep=" ", header=None, names=["d", "r"])
late.index = pd.PeriodIndex(late["d"], freq="M")
tbill = pd.concat([tb[tb.index < late.index[0]], late["r"]]).sort_index()

# Dividende manquant après mi-2023 dans Shiller : rendement du dividende SPY (dividendes IBKR / prix)
DY = {2023: 0.0147, 2024: 0.0128, 2025: 0.0114, 2026: 0.0105}
d = div.copy()
for p in d.index:
    if d[p] <= 0 and p.year in DY:
        d[p] = spx[p] * DY[p.year]

df = pd.DataFrame({"spx": spx, "div": d, "y10": gs10, "cpi": cpi, "gold": gold,
                   "wti": wti, "tb": tbill}).sort_index()
df = df[df.index >= pd.Period("1953-05", "M")]
df = df[df.index <= pd.Period("2026-08", "M")]

# ---------- rendements mensuels ----------
def bond_tr(y0, y1, n):
    """Obligation au pair émise au taux y0, maturité n ans, revalorisée un mois plus tard au taux y1."""
    m = n - 1 / 12; c = y0
    v = (1 + y1 / 2) ** (-2 * m)
    price = (c / y1) * (1 - v) + v if y1 > 0 else 1 + c * m
    return price - 1 + y0 / 12

R = pd.DataFrame(index=df.index)
R["eq"] = (df.spx + df["div"] / 12) / df.spx.shift(1) - 1
R["cash"] = df.tb.shift(1) / 100 / 12
R["b10"] = [np.nan] + [bond_tr(a / 100, b / 100, 10) for a, b in zip(df.y10[:-1], df.y10[1:])]
R["b20"] = [np.nan] + [bond_tr(a / 100, b / 100, 20) for a, b in zip(df.y10[:-1], df.y10[1:])]
R["gold"] = df.gold / df.gold.shift(1) - 1
R["infl"] = df.cpi / df.cpi.shift(1) - 1
R = R.dropna(subset=["eq", "cash", "b10", "gold", "infl"])

idx = (1 + R[["eq", "cash", "b10", "gold"]]).cumprod()

# ---------- signaux (fin du mois t -> position du mois t+1) ----------
def above_ma(series, n):
    return (series > series.rolling(n).mean()).astype(float).where(series.rolling(n).mean().notna())

sig = pd.DataFrame(index=R.index)
sig["bond_vs_gold"] = above_ma(idx.b10 / df.gold.reindex(R.index), 84)       # 1 = obligations, 0 = or
sig["eq_vs_cash"] = above_ma(idx["eq"] / idx.cash, 84)                            # 1 = actions, 0 = cash
sig["energy_eff"] = above_ma(df.spx.reindex(R.index) / df.wti.reindex(R.index), 84)  # 1 = côté droit
sig["ptj"] = above_ma(df.spx.reindex(R.index), 10)                             # 10 mois ~ 200 jours
sig = sig.shift(1)

# ---------- moteur de portefeuille ----------
ASSETS = ["eq", "cash", "b10", "b20", "gold"]

def run(target_fn, start="1972-01", end="2026-08", rebal_months=(1, 4, 7, 10)):
    per = R.loc[pd.Period(start, "M"):pd.Period(end, "M")]
    w = None; prev_t = None; wealth = [1.0]
    for p, row in per.iterrows():
        t = target_fn(p)
        keyset = tuple(sorted(k for k, v in t.items() if v > 0))
        if w is None or p.month in rebal_months or keyset != prev_t:
            w = dict(t)
        prev_t = keyset
        r = sum(w.get(a, 0) * row[a] for a in ASSETS)
        wealth.append(wealth[-1] * (1 + r))
        # dérive des poids
        tot = sum(w.get(a, 0) * (1 + row[a]) for a in ASSETS)
        w = {a: w.get(a, 0) * (1 + row[a]) / tot for a in ASSETS}
    s = pd.Series(wealth[1:], index=per.index)
    return s

def rets(w):
    r = w.pct_change(); r.iloc[0] = w.iloc[0] - 1  # richesse initiale = 1
    return r

def stats(w, start=None, end=None):
    r = rets(w)
    if start: r = r.loc[pd.Period(start, "M"):]
    if end: r = r.loc[:pd.Period(end, "M")]
    infl = R.infl.loc[r.index]; cash = R.cash.loc[r.index]
    yrs = len(r) / 12
    real = (1 + r) / (1 + infl) - 1
    wr = (1 + real).cumprod(); wn = (1 + r).cumprod()
    ex = r - cash
    ann = (1 + r).groupby(r.index.year).prod() - 1
    return {
        "cagr_nom": wn.iloc[-1] ** (1 / yrs) - 1,
        "cagr_real": wr.iloc[-1] ** (1 / yrs) - 1,
        "vol": r.std() * np.sqrt(12),
        "sharpe": ex.mean() * 12 / (r.std() * np.sqrt(12)),
        "maxdd_nom": (wn / wn.cummax() - 1).min(),
        "maxdd_real": (wr / wr.cummax() - 1).min(),
        "worst_year": ann.min(), "worst_year_date": int(ann.idxmin()),
    }

def sb(p):
    v = sig.bond_vs_gold.get(p, np.nan)
    return 1.0 if np.isnan(v) else v

STRATS = {
    "S&P 500 (100 % actions)": lambda p: {"eq": 1},
    "60/40 actions/oblig. 10 ans": lambda p: {"eq": .6, "b10": .4},
    "Buffett 90/10 (actions/cash)": lambda p: {"eq": .9, "cash": .1},
    "Browne permanent 25x4": lambda p: {"eq": .25, "b20": .25, "cash": .25, "gold": .25},
    "Gave 3 actifs (oblig. OU or)": lambda p: {"eq": 1/3, "cash": 1/3, ("b10" if sb(p) == 1 else "gold"): 1/3},
    "All Weather (proxy, 15 % or)": lambda p: {"eq": .30, "b20": .40, "b10": .15, "gold": .15},
    "Tudor Jones MM10 mois (actions/cash)": lambda p: {("eq" if sig.ptj.get(p, 1) != 0 else "cash"): 1},
}

res, curves = {}, {}
for name, fn in STRATS.items():
    w = run(fn); curves[name] = w
    res[name] = stats(w)
    for lab, a, b in [("1972-1981", "1972-01", "1981-12"), ("1982-1999", "1982-01", "1999-12"),
                      ("2000-2009", "2000-01", "2009-12"), ("2010-2021", "2010-01", "2021-12"),
                      ("2022-2026", "2022-01", "2026-08")]:
        res[name]["real_" + lab] = stats(w, a, b)["cagr_real"]
    res[name]["ret_2022"] = float((1 + rets(w)).loc[pd.Period("2022-01", "M"):pd.Period("2022-12", "M")].prod() - 1)

# ---------- robustesse de la fenêtre 7 ans (règle or/obligations) ----------
robust = {}
for n in [36, 60, 84, 120]:
    s_n = above_ma(idx.b10 / df.gold.reindex(R.index), n).shift(1)
    fn = lambda p, s_n=s_n: {"eq": 1/3, "cash": 1/3, ("b10" if s_n.get(p, 1) != 0 else "gold"): 1/3}
    st = stats(run(fn))
    switches = int((s_n.loc["1972-01":].diff().abs() > 0).sum())
    robust[f"MM {n // 12} ans"] = {**st, "switches": switches}
# variante « toujours le pire » : on inverse le signal (test placebo)
inv = lambda p: {"eq": 1/3, "cash": 1/3, ("gold" if sb(p) == 1 else "b10"): 1/3}
robust["Placebo (signal inversé)"] = {**stats(run(inv)), "switches": None}

# périodes d'or selon le signal 7 ans
s = sig.bond_vs_gold.loc["1971-08":]
chg = s[s.diff().abs() > 0]
periods = [(str(p), "obligations" if v == 1 else "or") for p, v in chg.items()]

# ---------- quadrants (depuis que le WTI existe + 7 ans) ----------
q = pd.DataFrame({"e": sig.energy_eff, "m": sig.bond_vs_gold, "eq": R["eq"], "gold": R.gold,
                  "b10": R.b10, "cash": R.cash, "infl": R.infl}).dropna()
names = {(1, 1): "Boom déflationniste (+2)", (1, 0): "Boom inflationniste (0)",
         (0, 0): "Bust inflationniste (-2)", (0, 1): "Bust déflationniste (0)"}
quad = {}
for (e, m), lab in names.items():
    sub = q[(q.e == e) & (q.m == m)]
    if len(sub) == 0: continue
    quad[lab] = {"mois": len(sub), "part": len(sub) / len(q)}
    for a in ["eq", "gold", "b10", "cash"]:
        quad[lab][a] = float(((1 + sub[a]) / (1 + sub.infl)).prod() ** (12 / len(sub)) - 1)
quad_period = f"{q.index[0]} -> {q.index[-1]}"

# ---------- sortie ----------
def clean(o):
    if isinstance(o, dict): return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (np.floating, float)): return round(float(o), 4)
    return o
json.dump(clean({"strategies": res, "robust": robust, "gold_bond_switches": periods,
                 "quadrants": quad, "quad_period": quad_period,
                 "window": f"{R.loc['1972-01':].index[0]} -> {R.index[-1]}"}),
          open(f"{OUT}/results.json", "w"), indent=1, ensure_ascii=False)

# courbes de richesse réelle, fin d'année
real_curves = {}
for k, w in curves.items():
    r = w.pct_change().fillna(w.iloc[0] - 1)
    wr = ((1 + r) / (1 + R.infl.loc[r.index])).cumprod()
    real_curves[k] = wr.groupby(wr.index.year).last()
pd.DataFrame(real_curves).to_csv(f"{OUT}/real_wealth_yearly.csv")

pd.set_option("display.width", 220)
t = pd.DataFrame(res).T[["cagr_nom", "cagr_real", "vol", "sharpe", "maxdd_real", "maxdd_nom", "worst_year", "worst_year_date", "ret_2022"]]
print(t.round(3).to_string())
print(pd.DataFrame(res).T[[c for c in pd.DataFrame(res).T.columns if c.startswith("real_")]].round(3).to_string())
print(pd.DataFrame(robust).T[["cagr_real", "vol", "maxdd_real", "sharpe", "switches"]].round(3).to_string())
print(periods)
print(quad_period); print(pd.DataFrame(quad).T.round(3).to_string())
