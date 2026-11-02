import sys; sys.path.insert(0, "/Users/leolombardini/Projets/capitalis_terminal/socle_regimes")
import pandas as pd, numpy as np
from socle import data
px = data._us_daily("tr")
M = px.groupby(px.index.to_period("M")).last()
R = M.pct_change(fill_method=None).loc["2009-02":"2026-10"]
v = pd.read_csv("VIXCLS.csv", parse_dates=[0], index_col=0)["VIXCLS"].dropna()
dv = v.groupby(v.index.to_period("M")).last().diff().reindex(R.index)
spy = data.ibkr_monthly("SPY").pct_change().reindex(R.index)
B = pd.read_csv("monthly_returns.csv", index_col=0); B.index = pd.PeriodIndex(B.index, freq="M")
W = 36; N = int(sys.argv[1]) if len(sys.argv) > 1 else 10; maxbeta = float(sys.argv[2]); maxvol = float(sys.argv[3])
u = data.universe(); big = set(u[(u.marketCapNow > 3e10) & (u.country == "United States")].symbol)
R = R[[c for c in R.columns if c in big]]
out = {}; picks = {}
for k in range(W, len(R)):
    win = R.iloc[k-W:k]; ok = win.notna().sum() >= W - 1
    w = win.loc[:, ok]
    s = spy.iloc[k-W:k]; d = dv.iloc[k-W:k]
    beta = w.apply(lambda x: x.cov(s) / s.var())
    cv = w.apply(lambda x: x.corr(d))
    vol = w.std()*12**.5
    cand = cv[(beta <= maxbeta) & (beta > 0) & (vol <= maxvol)].sort_values(ascending=False).head(N)
    picks[R.index[k]] = list(cand.index)
    out[R.index[k]] = R.iloc[k][cand.index].mean()
G = pd.Series(out, name="GAVE_VIX")
df = pd.concat([G, B[["DEF50","TLT","SPY","GLD"]].reindex(G.index)], axis=1)
df["B5_def"] = 0.5*df.DEF50   # + 0.5 cash (~0)
df["B5_gave"] = 0.5*df.GAVE_VIX
for c in df:
    x = df[c].dropna()
    print(f"{c:9s} CAGR {((1+x).prod()**(12/len(x))-1):+.1%} vol {x.std()*12**.5:.1%} corrSPY {x.corr(spy.reindex(x.index)):+.2f} corrTLT {x.corr(df.TLT):+.2f} corrΔVIX {x.corr(dv.reindex(x.index)):+.2f} maxDD {((1+x).cumprod()/(1+x).cumprod().cummax()-1).min():.0%}")
eps = {"2015":("2015-08","2015-09"),"2018T4":("2018-10","2018-12"),"Covid":("2020-02","2020-03"),"2022":("2022-01","2022-12"),"2025":("2025-02","2025-04")}
print((100*pd.DataFrame({k:(1+df.loc[a:b]).prod()-1 for k,(a,b) in eps.items()})).round(0))
from collections import Counter
c = Counter(t for v in picks.values() for t in v); print("plus fréquents:", c.most_common(20))
print("dernière sélection", list(picks.items())[-1])
