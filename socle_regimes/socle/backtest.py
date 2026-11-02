"""Backtest point-in-time de la base, mode A, sans satellites (§12), `backtest.start` -> dernier mois clos.

Chaque fin de mois M, le régime est recalculé avec les seules clôtures connues à M (S&P 500 / WTI, TR 10 ans / or,
moyenne mobile `regime.ma_window_months`) ; les poids qui en découlent s'appliquent aux rendements de M+1 (R5).
Base ramenée à 100 % : croissance 1/3 (monde 80 %, énergie 20 %, R3), cash 1/3 (tampon `cash_buffer` non rémunéré
+ fonds monétaire), antifragile 1/3 : or si S_monnaie = −1, obligations d'État si +1 (R4 ; en mode A, R9 ne
s'applique pas). Le quadrant ne change la base que par S_monnaie ; S_énergie ne joue que sur les satellites.

Rééquilibrage : immédiat au changement d'antifragile (R5), sinon dès qu'une poche s'écarte de plus de
`rebalancing.base_band_relative` de sa cible (R21). Frais `costs.commission_and_spread_per_trade` sur le montant
échangé. Fiscalité CTO : prix moyen pondéré par ligne, plus-values réalisées nettées par année civile au taux
`costs.tax_rate_cto_gains`, moins-values reportées, impôt prélevé sur le cash en décembre.

Instruments (EUR, ETF capitalisants ; IBKR mensuel) : monde = IWDA, énergie = XDW0 (avant avril 2016 : XOM, CVX,
COP, EOG, SLB à parts égales, rendement total), or = GLD converti en EUR (substitut de 4GLD), obligations = X710
(capitalisant, au lieu d'IBGM qui distribue), monétaire = XEON. Indices et ETF : pas de biais de survie ni de
sélection. Limites : la fenêtre 84 mois et la règle viennent d'une recherche sur 1972-2026 (léger biais d'ajustement) ;
le panier d'actions réel de la base est remplacé par l'indice (il n'existe pas de capitalisations historiques
complètes pour le reconstruire sans biais).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import data, regime, risk, roles

SLEEVES = ["world", "energy", "gold", "bonds", "mmf", "buffer"]
SLEEVE_FR = {"world": "Croissance monde (IWDA)", "energy": "Énergie (XDW0)", "gold": "Or (GLD en EUR)",
             "bonds": "Obligations d'État 7-10 ans (X710)", "mmf": "Fonds monétaire (XEON)", "buffer": "Tampon de cash"}
ENERGY_PROXY = ["XOM", "CVX", "COP", "EOG", "SLB"]


def macro_long() -> pd.DataFrame:
    """Séries du régime avec l'or prolongé avant GLD (mai 2008) par le prix mensuel de la recherche, mis à l'échelle
    de GLD sur les 12 premiers mois communs : nécessaire pour une moyenne 84 mois dès 2014."""
    macro, _ = data.macro_month_end()
    g = pd.read_csv(data.RESEARCH / "gold.csv")
    g = pd.Series(g["Price"].values, index=pd.PeriodIndex(g["Date"], freq="M"))
    gld = data.ibkr_monthly("GLD")
    common = gld.index.intersection(g.index)[:12]
    k = float((gld[common] / g[common]).mean())
    early = (g * k)[g.index < gld.index[0]]
    gold = pd.concat([early, gld]).sort_index()
    spx = data.ibkr_monthly("SPY")
    wti, _ = data.wti_month_end()
    y = data._fred("DGS10")
    df = pd.DataFrame({"spx": spx, "gold": gold, "wti": wti, "y10": y.groupby(data._per(y.index)).last()})
    return df.dropna().sort_index()


def sleeve_returns(start: pd.Period, end: pd.Period) -> tuple[pd.DataFrame, dict]:
    """Rendements mensuels EUR des poches, mois start+1 .. end."""
    fx = risk.fx_month_end()
    if start not in fx.index:                                 # série BCE locale depuis 2015 : EUR.USD IBKR avant
        eu = data.ibkr_monthly("EURUSD")
        fx = pd.concat([pd.DataFrame({"USD": 1 / eu[eu.index < fx.index[0]]}), fx]).sort_index()
    px = {"world": data.ibkr_monthly("IWDA"), "bonds": data.ibkr_monthly("X710"), "mmf": data.ibkr_monthly("XEON"),
          "gold": data.ibkr_monthly("GLD") * fx["USD"]}
    R = pd.DataFrame({k: v.pct_change(fill_method=None) for k, v in px.items()})
    xdw = data.ibkr_monthly("XDW0").pct_change(fill_method=None)
    tr = data._us_daily("tr")[ENERGY_PROXY]
    trm = tr.groupby(data._per(tr.index)).last()
    proxy = (trm.pct_change(fill_method=None).add(1).mul(
        fx["USD"].reindex(trm.index).pct_change(fill_method=None).add(1), axis=0) - 1).mean(axis=1)
    R["energy"] = xdw.combine_first(proxy)
    R["buffer"] = 0.0
    R = R.loc[start + 1:end, SLEEVES]
    info = {"energy_proxy_months": int(xdw.reindex(R.index).isna().sum())}
    if R.isna().any().any():
        raise ValueError(f"rendements manquants : {R.columns[R.isna().any()].tolist()}")
    return R, info


def base_weights(s_monnaie: int, cfg: dict, static: bool = False, growth: float | None = None) -> pd.Series:
    """Cibles de la base (mode A) : or si S_monnaie < 0, obligations sinon, cash = le reste (R4). `static` : moitié
    du poids or, moitié du poids obligations. `growth` : part de la croissance testée, le reste partagé à égalité
    entre cash et antifragile (test du 2026-11-02)."""
    g, _, ag = roles.base_split(cfg, "gold")
    _, _, ab = roles.base_split(cfg, "bonds")
    if growth is not None:
        g, ag = growth, (1 - growth) / 2
        ab = ag
    w = {"gold": 0.0, "bonds": 0.0}
    if static:
        w["gold"], w["bonds"] = ag / 2, ab / 2
    else:
        w["gold" if s_monnaie < 0 else "bonds"] = ag if s_monnaie < 0 else ab
    c = 1 - g - w["gold"] - w["bonds"]
    e = cfg["architecture"]["energy_min_share_of_growth"]
    buf = min(cfg["roles_mode_A"]["cash_buffer"], c)
    w.update({"world": g * (1 - e), "energy": g * e, "mmf": c - buf, "buffer": buf})
    return pd.Series(w)[SLEEVES]


def simulate(T: pd.DataFrame, R: pd.DataFrame, cfg: dict, band: float | None, tax: bool,
             switch: pd.Series | None = None) -> dict:
    """T : cibles décidées en fin de mois (index = mois de décision, dont le mois de départ) ; R : rendements des mois
    suivants. Retourne la valeur mensuelle (1 au départ), les poids, les opérations et les impôts."""
    cost = cfg["costs"]["commission_and_spread_per_trade"]
    rate = cfg["costs"]["tax_rate_cto_gains"] if tax else 0.0
    m0 = T.index[0]
    t0 = T.loc[m0]
    h = t0 * (1 - cost * t0.drop("buffer").sum())
    basis = h.copy()
    realized, carry, taxes, costs_paid = 0.0, 0.0, 0.0, cost * t0.drop("buffer").sum()
    vals, wts, events, tax_rows = [], [], [], []
    for m in R.index:
        h = h * (1 + R.loc[m])
        V = float(h.sum())
        tgt = T.loc[m]
        w = h / V
        reason = None
        if switch is not None and bool(switch.get(m, False)):
            reason = "régime"
        elif band is not None:
            dev = (w / tgt - 1).where(tgt > 0)
            if (dev.abs() > band).any() or ((tgt == 0) & (w > 1e-4)).any():
                reason = "bande"
        if reason:
            trade = tgt * V - h
            c = cost * float(trade.drop("buffer").abs().sum())
            new = tgt * (V - c)
            d = new - h
            for s in SLEEVES:
                if d[s] < 0 and h[s] > 0:
                    f = -d[s] / h[s]
                    realized += f * (h[s] - basis[s])
                    basis[s] *= 1 - f
                elif d[s] > 0:
                    basis[s] += d[s]
            costs_paid += c
            h = new
            events.append({"month": str(m), "reason": reason, "turnover": float(trade.drop("buffer").abs().sum() / V / 2),
                           "cost": float(c / V), "from": w.round(4).to_dict(), "to": tgt.round(4).to_dict()})
        if m.month == 12 or m == R.index[-1]:
            net = realized + carry
            due = rate * net if net > 0 else 0.0
            carry = 0.0 if net > 0 else net
            if due > 0:
                pay = min(due, h["buffer"])
                h["buffer"] -= pay
                basis["buffer"] -= pay
                rest = due - pay
                if rest > 0:
                    f = rest / h["mmf"]
                    carry += f * (h["mmf"] - basis["mmf"])   # plus-value du monétaire vendu : imposée l'an suivant
                    basis["mmf"] *= 1 - f
                    h["mmf"] -= rest
            taxes += due
            tax_rows.append({"year": m.year, "realized": float(realized), "tax": float(due)})
            realized = 0.0
        vals.append(float(h.sum()))
        wts.append((h / h.sum()).round(4).tolist())
    latent = float((h - basis).sum()) + carry
    final_net = float(h.sum()) - (rate * latent if latent > 0 else 0.0)
    return {"value": pd.Series(vals, index=R.index), "weights": wts, "events": events, "taxes": float(taxes),
            "costs": float(costs_paid), "tax_rows": tax_rows, "final_liquidation": final_net,
            "latent_gain": latent}


def metrics(v: pd.Series, bench: pd.Series, rf: pd.Series) -> dict:
    r = v.pct_change(fill_method=None)
    r.iloc[0] = v.iloc[0] - 1
    n = len(r)
    cagr = float(v.iloc[-1] ** (12 / n) - 1)
    vol = float(r.std(ddof=1) * np.sqrt(12))
    ex = r - rf.reindex(r.index).fillna(0)
    peak = pd.concat([pd.Series([1.0]), v.reset_index(drop=True)]).cummax().iloc[1:].values
    dd = v / peak - 1
    roll = (1 + r).rolling(12).apply(np.prod, raw=True) - 1
    c = np.cov(r, bench.reindex(r.index), ddof=1)
    trough = dd.idxmin()
    return {"cagr": cagr, "vol": vol, "sharpe": float(ex.mean() * 12 / vol) if vol > 0 else None,
            "mdd": float(dd.min()), "mdd_date": str(trough), "worst_12m": float(roll.min()),
            "worst_12m_end": str(roll.idxmin()), "best_12m": float(roll.max()), "calmar": float(cagr / -dd.min()) if dd.min() < 0 else None,
            "beta": float(c[0, 1] / c[1, 1]), "corr": float(r.corr(bench.reindex(r.index))),
            "pos_months": float((r > 0).mean()), "worst_month": float(r.min()), "worst_month_date": str(r.idxmin()),
            "total": float(v.iloc[-1] - 1)}


def run(cfg: dict, end: pd.Period) -> dict:
    bt = cfg["backtest"]
    start = pd.Period(bt["start"], "M") - 1                   # mois de décision initial (fin décembre)
    win = cfg["regime"]["ma_window_months"]
    hist = regime.history(macro_long(), win)
    hist = hist.loc[start:end]
    if hist.index[0] != start:
        raise ValueError(f"régime indisponible en {start}")
    R, info = sleeve_returns(start, end)
    hist = hist.loc[:R.index[-1]]
    sm = hist["s_monnaie"].astype(int)
    T = pd.DataFrame({m: base_weights(s, cfg) for m, s in sm.items()}).T
    Ts = pd.DataFrame({m: base_weights(s, cfg, static=True) for m, s in sm.items()}).T
    Tp = pd.DataFrame({m: base_weights(-s, cfg) for m, s in sm.items()}).T          # placebo §12.5 : signal inversé
    anti = sm.map(lambda s: "gold" if s < 0 else "bonds")
    switch = anti.ne(anti.shift(1))
    switch.iloc[0] = False
    band = cfg["rebalancing"]["base_band_relative"]
    bench = R["world"]
    T6040 = pd.DataFrame([{"world": 0.6, "bonds": 0.4}] * len(T), index=T.index).reindex(columns=SLEEVES).fillna(0.0)
    T100 = pd.DataFrame([{"world": 1.0}] * len(T), index=T.index).reindex(columns=SLEEVES).fillna(0.0)
    runs = {
        "strategie_net": simulate(T, R, cfg, band, True, switch),
        "strategie": simulate(T, R, cfg, band, False, switch),
        "statique": simulate(Ts, R, cfg, band, False),
        "placebo": simulate(Tp, R, cfg, band, False, switch),
        "monde": simulate(T100, R, cfg, band, False),
        "6040": simulate(T6040, R, cfg, band, False),
    }
    shares = cfg["backtest"]["growth_shares"]
    lo, hi, step = cfg["backtest"]["sharpe_grid"]
    grid = sorted(set([round(x, 4) for x in np.arange(lo, hi + 1e-9, step)] + [round(x, 4) for x in shares]))
    gvar = {}
    for g in grid:
        Tg = pd.DataFrame({m: base_weights(x, cfg, growth=g) for m, x in sm.items()}).T
        rn = simulate(Tg, R, cfg, band, True, switch)
        rb = simulate(Tg, R, cfg, band, False, switch)
        mm = metrics(rn["value"], bench, R["mmf"])
        mm.update({"cagr_pre_tax": metrics(rb["value"], bench, R["mmf"])["cagr"], "taxes": rn["taxes"],
                   "final_liquidation": rn["final_liquidation"]})
        gvar[f"{g:.4f}"] = {"growth": g, "shown": g in shares, "metrics": mm, "series": [round(x, 5) for x in rn["value"]],
                           "annual": [float(rn["value"][rn["value"].index.year == y].iloc[-1] /
                                            (rn["value"][rn["value"].index.year < y].iloc[-1] if (rn["value"].index.year < y).any() else 1.0) - 1)
                                      for y in sorted(set(R.index.year))]}
    rf = R["mmf"]
    labels = {"strategie_net": "Stratégie (base, mode A), après impôts", "strategie": "Stratégie (base, mode A), avant impôts",
              "statique": "Base sans régime (or et obligations 50/50)",
              "placebo": "Placebo : signal inversé (§12.5)", "monde": "MSCI World EUR (IWDA)",
              "6040": "60 % IWDA / 40 % obligations (X710)"}
    out = {"start": str(R.index[0]), "end": str(R.index[-1]), "months": len(R), "info": info,
           "sleeves": SLEEVES, "sleeve_fr": SLEEVE_FR, "labels": labels, "series": {}, "metrics": {}}
    for k, s in runs.items():
        out["series"][k] = [round(x, 5) for x in s["value"]]
        out["metrics"][k] = metrics(s["value"], bench, rf)
        out["metrics"][k].update({"costs": s["costs"], "taxes": s["taxes"], "n_rebal": len(s["events"]),
                                  "final_liquidation": s["final_liquidation"]})
    st = runs["strategie_net"]
    out["months_idx"] = [str(m) for m in R.index]
    out["weights"] = runs["strategie"]["weights"]
    out["events"] = st["events"]
    out["tax_rows"] = st["tax_rows"]
    out["regime"] = [[str(m), x["quadrant"], int(x["s_energie"]), int(x["s_monnaie"])] for m, x in hist.iterrows()]
    out["switches"] = [{"month": str(m), "to": anti[m], "from": anti.shift(1)[m]} for m in switch[switch].index]
    years = sorted(set(m.year for m in R.index))
    out["annual"] = []
    for y in years:
        row = {"year": y}
        for k, s in runs.items():
            v = s["value"]
            prev = v[v.index.year < y]
            base = prev.iloc[-1] if len(prev) else 1.0
            row[k] = float(v[v.index.year == y].iloc[-1] / base - 1)
        row["months"] = int((R.index.year == y).sum())
        out["annual"].append(row)
    # contribution par poche (avant impôts) : somme des poids de début de mois × rendement du mois
    W = pd.DataFrame(runs["strategie"]["weights"], index=R.index, columns=SLEEVES).shift(1)
    W.iloc[0] = T.iloc[0]
    out["contrib"] = {s: float((W[s] * R[s]).sum()) for s in SLEEVES}
    out["sleeve_cagr"] = {s: float((1 + R[s]).prod() ** (12 / len(R)) - 1) for s in SLEEVES}
    # bêta glissant 36 mois de la stratégie
    r = runs["strategie"]["value"].pct_change(fill_method=None)
    rb = pd.concat([r, bench], axis=1, keys=["r", "m"])
    cov = rb["r"].rolling(36).cov(rb["m"])
    var = rb["m"].rolling(36).var()
    out["rolling_beta"] = [None if pd.isna(x) else round(float(x), 4) for x in (cov / var)]
    b = cfg["architecture"]["base"]
    out["growth_test"] = {"recent": gvar, "years": sorted(set(R.index.year)), "long": long_run(cfg, shares),
                          "current": b["growth"], "shares": shares}
    out["base"] = {"growth": b["growth"], "gold": b["antifragile_gold"], "bonds": b["antifragile_bonds"]}
    out["time_in"] = {"gold": float((anti.iloc[:-1] == "gold").mean()), "bonds": float((anti.iloc[:-1] == "bonds").mean())}
    return out


def long_run(cfg: dict, shares: list[float]) -> dict:
    """Même règle sur 1972-2026 (séries de recherche US, annexe A) pour chaque part de croissance : actions S&P 500
    dividendes réinvestis, obligation 10 ans à duration constante, or, T-bill ; S_monnaie de fin de mois M-1
    (moyenne mobile `ma_window_months`), rééquilibrage mensuel, sans frais ni impôts, en termes réels (CPI US).
    Couvre 1973-74, 2000-02, 2008, 2022. Séries en moyennes mensuelles : les creux sont un peu lissés."""
    r = risk.research_returns()
    win = cfg["regime"]["ma_window_months"]
    s_m = regime.above_ma((1 + r["b10"]).cumprod() / (1 + r["gold"]).cumprod(), win).shift(1)
    r = r[r.index >= pd.Period("1972-01", "M")]
    s_m = s_m.reindex(r.index).fillna(-1)
    buf = cfg["roles_mode_A"]["cash_buffer"]
    episodes = {"1973-74": ("1973-01", "1974-12"), "2000-02": ("2000-09", "2002-09"), "2008": ("2007-11", "2009-02"),
                "2022": ("2022-01", "2022-12")}
    out = {"start": str(r.index[0]), "end": str(r.index[-1]), "variants": {}, "episodes": list(episodes)}
    eq_real = (1 + r["eq"]) / (1 + r["infl"]) - 1
    lo, hi, step = cfg["backtest"]["sharpe_grid"]
    grid = sorted(set([round(x, 4) for x in np.arange(lo, hi + 1e-9, step)] + [round(x, 4) for x in shares]))
    for g in grid + [1.0]:
        c = a = (1 - g) / 2
        b = min(buf, c)
        anti = np.where(s_m > 0, r["b10"], r["gold"])
        nom = g * r["eq"] + (c - b) * r["cash"] + a * anti
        real = (1 + nom) / (1 + r["infl"]) - 1
        v = (1 + real).cumprod()
        dd = v / v.cummax() - 1
        under = (dd < 0).astype(int)
        spells = under.groupby((under == 0).cumsum()).sum()
        roll = {h: (1 + real).rolling(h).apply(np.prod, raw=True) - 1 for h in (12, 36, 60, 120)}
        n = len(real)
        ex = nom - r["cash"]
        out["variants"][f"{g:.4f}"] = {
            "growth": g, "cagr_real": float(v.iloc[-1] ** (12 / n) - 1), "vol": float(real.std(ddof=1) * np.sqrt(12)),
            "sharpe": float(ex.mean() * 12 / (nom.std(ddof=1) * np.sqrt(12))),
            "mdd": float(dd.min()), "mdd_date": str(dd.idxmin()), "max_underwater_months": int(spells.max()),
            "worst_12m": float(roll[12].min()), "worst_36m_ann": float((1 + roll[36].min()) ** (1 / 3) - 1),
            "worst_60m_ann": float((1 + roll[60].min()) ** (1 / 5) - 1),
            "worst_120m_ann": float((1 + roll[120].min()) ** (1 / 10) - 1),
            "p_loss_12m": float((roll[12].dropna() < 0).mean()), "p_loss_36m": float((roll[36].dropna() < 0).mean()),
            "p_loss_60m": float((roll[60].dropna() < 0).mean()),
            "p_5y_below_floor": float(((1 + roll[60].dropna()) ** (1 / 5) - 1 <
                                       (1 + cfg["objective"]["failure_criterion"]["below"]) / (1 + cfg["objective"]["inflation_assumption"]) - 1).mean()),
            "episodes": {k: float((1 + real.loc[a_:b_]).prod() - 1) for k, (a_, b_) in episodes.items()},
            "series": [round(float(x), 4) for x in v.iloc[::3]] if (g in shares or g == 1.0) else None}
    out["series_months"] = [str(m) for m in r.index[::3]]
    return out
