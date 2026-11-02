"""Version 100 % actions : des actions peuvent-elles imiter l'or et les obligations ?
+ test de la règle des 10 mois sur clôtures de fin de mois (et non sur moyennes mensuelles).
Usage : python3 -I proxy_tests.py <data_dir> <out_dir>
"""
import sys, json, runpy, os
import numpy as np, pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ibkr_monthly import SERIES, DIV_YIELD

DATA, OUT = sys.argv[1], sys.argv[2]
g = runpy.run_path(os.path.join(HERE, "backtest.py"), run_name="lib")
R, sig, tbill = g["R"], g["sig"], g["tbill"]

# ---------- clôtures mensuelles ----------
def to_series(start, dups, closes):
    out, p, i = {}, pd.Period(start, "M"), 0
    while i < len(closes):
        if str(p) in dups:
            out[p] = closes[i + 1]; i += 2       # deux barres ce mois-là : on garde la dernière
        else:
            out[p] = closes[i]; i += 1
        p += 1
    s = pd.Series(out)
    assert s.index[-1] == pd.Period("2026-10", "M"), (start, s.index[-1])
    return s

px = pd.DataFrame({k: to_series(*v) for k, v in SERIES.items()})
ret = px.pct_change() + pd.Series(DIV_YIELD) / 12

tb = tbill.copy(); tb[pd.Period("2026-09", "M")] = 3.94; tb[pd.Period("2026-10", "M")] = 3.94
ret["cash"] = tb.shift(1).reindex(ret.index) / 1200
ret["b10syn"] = R["b10"].reindex(ret.index)            # obligation 10 ans reconstruite (jusqu'en 2026-08)
ret["b20syn"] = R["b20"].reindex(ret.index)
ret["infl"] = R["infl"].reindex(ret.index)

def mdd(r):
    w = (1 + r.fillna(0)).cumprod(); return float((w / w.cummax() - 1).min())
def ann(r): return float((1 + r).prod() ** (12 / len(r)) - 1)
def window(r, a, b): return float((1 + r.loc[pd.Period(a, "M"):pd.Period(b, "M")]).prod() - 1)

# ---------- proxys construits ----------
# Proxy or « ajusté en volatilité » : k = vol(or)/vol(minières) sur 36 mois glissants, reste en cash
gold_long = R["gold"].reindex(ret.index)                 # or spot (série longue) pour estimer la vol avant GLD
def volk(proxy, target, n=36, default=0.45):
    k = (target.rolling(n).std() / proxy.rolling(n).std()).shift(1)
    return k.clip(upper=1).fillna(default)
k_gdx = volk(ret["GDX"], ret["GLD"].fillna(gold_long))
ret["GDX_vol"] = k_gdx * ret["GDX"] + (1 - k_gdx) * ret["cash"]
k_fnv = volk(ret["FNV"], ret["GLD"].fillna(gold_long))
ret["FNV_vol"] = k_fnv * ret["FNV"] + (1 - k_fnv) * ret["cash"]
ret["ROY_MIN"] = 0.5 * ret["FNV_vol"] + 0.5 * ret["GDX_vol"]
ret["DEF"] = 0.5 * ret["XLU"] + 0.5 * ret["XLP"]          # « obligation en actions » : services publics + conso de base
ret["HALF"] = 0.5 * ret["DEF"] + 0.5 * ret["cash"]

# ---------- 1. qualité des proxys ----------
def proxy_stats(cands, target, start, end="2026-08"):
    out = {}
    sl = slice(pd.Period(start, "M"), pd.Period(end, "M"))
    for c in [target] + cands:
        d = ret.loc[sl, list(dict.fromkeys([c, target, "SPY"]))].dropna()
        r = d[c]
        out[c] = {"debut": str(d.index[0]), "corr_cible": float(d[c].corr(d[target])),
                  "beta_cible": float(d[c].cov(d[target]) / d[target].var()),
                  "beta_SPY": float(d[c].cov(d["SPY"]) / d["SPY"].var()),
                  "corr_SPY": float(d[c].corr(d["SPY"])),
                  "vol": float(r.std() * np.sqrt(12)), "rdt_an": ann(r), "pire_chute": mdd(r)}
    return out

STRESS = {"Krach 2008 (sept. 08-févr. 09)": ("2008-09", "2009-02"), "Krach de l'or 2013": ("2013-01", "2013-12"),
          "Covid (févr.-mars 2020)": ("2020-02", "2020-03"), "Inflation 2022": ("2022-01", "2022-12"),
          "Or 2024-2025": ("2024-01", "2025-12")}
def stress(cols):
    return {k: {c: (window(ret[c], a, b) if ret[c].loc[pd.Period(a, "M"):pd.Period(b, "M")].notna().all() else None)
                for c in cols} for k, (a, b) in STRESS.items()}

gold_tab = proxy_stats(["GDX", "GDX_vol", "FNV", "FNV_vol", "ROY_MIN"], "GLD", "2011-10")
bond_tab = proxy_stats(["XLU", "XLP", "DEF"], "TLT", "2016-03")
bond_tab_long = proxy_stats(["XLU", "XLP", "DEF"], "b20syn", "2006-07")
stress_tab = stress(["SPY", "GLD", "GDX", "GDX_vol", "FNV", "ROY_MIN", "b20syn", "XLU", "XLP", "DEF", "cash"])

# ---------- 2. portefeuilles : multi-actifs vs 100 % actions ----------
def gold_on(p):
    s = sig["bond_vs_gold"].get(p, 1); return not (s == 1 or np.isnan(s))

SLEEVES = {
  "A. Multi-actifs (ETF or / oblig. 10 ans)": ("GLD", "b10syn"),
  "B1. 100 % actions brut (minières / défensives)": ("GDX", "DEF"),
  "B2. 100 % actions ajusté en vol (minières / défensives)": ("GDX_vol", "DEF"),
  "B3. 100 % actions royalties+minières ajustées / défensives": ("ROY_MIN", "DEF"),
  "B4. 100 % actions royalties+minières ajustées / CASH": ("ROY_MIN", "cash"),
  "B5. 100 % actions royalties+minières ajustées / 50 cash 50 défensives": ("ROY_MIN", "HALF"),
}
def run_port(gold_col, bond_col, start, end="2026-08", band=0.20):
    per = ret.loc[pd.Period(start, "M"):pd.Period(end, "M")]
    names = ["SPY", "cash", "anti"]; w = None; prev = None; out = []; n = 0
    for p, row in per.iterrows():
        g_ = gold_on(p); x = np.array([row["SPY"], row["cash"], row[gold_col] if g_ else row[bond_col]])
        tv = np.array([1/3, 1/3, 1/3])
        if w is None or g_ != prev or np.max(np.abs(w - tv) / tv) > band:
            w = tv.copy(); n += 1
        prev = g_
        out.append(float(w @ x)); w = w * (1 + x); w /= w.sum()
    r = pd.Series(out, index=per.index)
    real = (1 + r) / (1 + per["infl"]) - 1
    return {"rdt_an": ann(r), "reel_an": ann(real), "vol": float(r.std() * np.sqrt(12)),
            "sharpe": float((r - per["cash"]).mean() * 12 / (r.std() * np.sqrt(12))),
            "pire_chute": mdd(r), "an_2008": window(r, "2008-06", "2008-12") if str(per.index[0]) <= "2008-06" else None,
            "an_2022": window(r, "2022-01", "2022-12"), "an_2013": window(r, "2013-01", "2013-12"),
            "corr_avec_A": None, "_r": r}

ports = {}
for win in [("2008-06", "Fenêtre 2008-06 à 2026-08 (sans royalties)"), ("2011-10", "Fenêtre 2011-10 à 2026-08")]:
    res = {}
    for name, (gc, bc) in SLEEVES.items():
        if win[0] == "2008-06" and name[:2] in ("B3", "B4", "B5"): continue
        res[name] = run_port(gc, bc, win[0])
    rs = pd.DataFrame({k: v.pop("_r") for k, v in res.items()})
    ref = rs.columns[0]
    for k in res: res[k]["corr_avec_A"] = float(rs[k].corr(rs[ref]))
    # référence actions pures
    spy = ret.loc[pd.Period(win[0], "M"):pd.Period("2026-08", "M")]
    res["SPY seul"] = {"rdt_an": ann(spy["SPY"]), "reel_an": ann((1 + spy["SPY"]) / (1 + spy["infl"]) - 1),
                       "vol": float(spy["SPY"].std() * np.sqrt(12)),
                       "sharpe": float((spy["SPY"] - spy["cash"]).mean() * 12 / (spy["SPY"].std() * np.sqrt(12))),
                       "pire_chute": mdd(spy["SPY"]), "an_2022": window(spy["SPY"], "2022-01", "2022-12"),
                       "an_2013": window(spy["SPY"], "2013-01", "2013-12"),
                       "an_2008": window(spy["SPY"], "2008-06", "2008-12") if win[0] == "2008-06" else None}
    ports[win[1]] = res

# ---------- 3. règle des 10 mois sur clôtures de fin de mois (SPY, 1999-2026) ----------
spx = px["SPY"]; ma = spx.rolling(10).mean()
inside = (spx > ma).shift(1)                       # décision fin de mois t, appliquée au mois t+1
tm = ret.loc[pd.Period("1999-10", "M"):pd.Period("2026-08", "M")]
ins = inside.reindex(tm.index).fillna(1).astype(bool)
switch = ins.astype(int).diff().abs().fillna(0)
cost = 0.001
r_t = np.where(ins, tm["SPY"], tm["cash"]) - switch * cost
r_t = pd.Series(r_t, index=tm.index)
def summ(r):
    return {"rdt_an": ann(r), "vol": float(r.std() * np.sqrt(12)),
            "sharpe": float((r - tm["cash"]).mean() * 12 / (r.std() * np.sqrt(12))), "pire_chute": mdd(r)}
ma_test = {"SPY acheter et garder": summ(tm["SPY"]), "SPY règle 10 mois (0,1 % par bascule)": summ(r_t),
           "bascules_par_an": float(switch.sum() / (len(tm) / 12)), "periode": f"{tm.index[0]} -> {tm.index[-1]}"}

# ---------- sortie ----------
def clean(o):
    if isinstance(o, dict): return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (np.floating, float)): return round(float(o), 4)
    return o
json.dump(clean({"gold_proxies": gold_tab, "bond_proxies_TLT": bond_tab, "bond_proxies_long": bond_tab_long,
                 "stress": stress_tab, "portfolios": ports, "ma10_month_end": ma_test,
                 "k_gdx_mean": float(k_gdx.loc["2011-10":"2026-08"].mean())}),
          open(f"{OUT}/proxy_results.json", "w"), indent=1, ensure_ascii=False)
pd.set_option("display.width", 250)
print(pd.DataFrame(gold_tab).T.round(3).to_string()); print()
print(pd.DataFrame(bond_tab).T.round(3).to_string()); print()
print(pd.DataFrame(bond_tab_long).T.round(3).to_string()); print()
print(pd.DataFrame(stress_tab).round(3).to_string()); print()
for k, v in ports.items(): print(k); print(pd.DataFrame(v).T.round(3).to_string()); print()
print(json.dumps(clean(ma_test), indent=1, ensure_ascii=False)); print("k moyen GDX", round(float(k_gdx.loc["2011-10":"2026-08"].mean()), 3))
