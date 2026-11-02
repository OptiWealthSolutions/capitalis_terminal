"""§5 Module screening : univers, filtres éliminatoires, grille sur 10, catégorie de Lynch, prix d'achat maximal.

Fondamentaux US : panel SEC point-in-time (une valeur n'est visible qu'après sa date de dépôt). Hors panel SEC
(décision du 2026-11-02) : dernier exercice LSE + croissances par action publiées sur 5 ans ; ROCE, marges et
conversion sur un seul exercice (pas de moyenne 5 / 8 ans), dilution sur 1 an, FCF négatif sur le dernier exercice
= éliminatoire. Source marquée « LSE 1-2 ans ».
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .. import data
from ..config import BANK_INSURANCE_HINTS, GOLD_INDUSTRIES, SECTOR_KEY

POINT_COLS = ["pt_roce", "pt_roce_bonus", "pt_gross_margin", "pt_op_margin", "pt_cash_conversion",
              "pt_interest_cover", "pt_eps_growth", "pt_rev_growth", "pt_peg", "pt_ev_ebit"]


# ---------------------------------------------------------------- univers §5.1

def universe(cfg: dict, grid: bool = True) -> pd.DataFrame:
    """Actions des pays développés, capitalisation ≥ 2 Md€, volume ≥ 5 M€/jour ; hors banques et assurances
    quand `grid` (la grille ne les note pas, §5.1)."""
    u = data.universe().copy()
    uc = cfg["screening"]["universe"]
    eur = data.fx_eur("USD")
    u["mcap_eur"] = _mcap_usd(u) * eur
    u["adv_eur"] = u["avgDollarVolumeM"] * 1e6 * eur
    u["sector_key"] = u["sector"].map(SECTOR_KEY)
    u["gold_like"] = u["industry"].isin(GOLD_INDUSTRIES)
    bank_ins = u["industry"].fillna("").str.contains("|".join(BANK_INSURANCE_HINTS))
    keep = (u["country"].isin(uc["countries"]) & (u["mcap_eur"] >= uc["min_market_cap_eur"])
            & (u["adv_eur"] >= uc["min_adv_eur"]) & ~(bank_ins & grid) & ~u["is_etf"].fillna(False).astype(bool)
            & ~u["is_fund"].fillna(False).astype(bool) & u["sector_key"].notna()
            & ~u["symbol"].isin(uc.get("duplicate_listings", [])))
    return u[keep].set_index("symbol")


def _mcap_usd(u: pd.DataFrame) -> pd.Series:
    """Capitalisation en USD. La source laisse parfois la valeur en devise locale (ex. Equinor en NOK) : on la
    convertit au taux BCE ; puis une seule valeur par société, celle de la cotation en USD quand elle existe."""
    ccy = u["currency"].replace({"GBp": "GBP"})
    usd_per = {c: data.fx_eur(c) / data.fx_eur("USD") for c in ccy.dropna().unique()}
    unconverted = ccy.ne("USD") & np.isclose(u["marketCapUSD"], u["marketCap"])
    m = u["marketCapUSD"].where(~unconverted, u["marketCap"] * ccy.map(usd_per))
    usd = m.where(ccy.eq("USD")).groupby(u["longName"]).transform("max")
    return usd.fillna(m)


# ---------------------------------------------------------------- fondamentaux US (panel SEC)

def _snap(panel: pd.DataFrame, d: pd.Timestamp) -> pd.DataFrame:
    try:
        return panel.xs(d, level="date")
    except KeyError:
        return pd.DataFrame(columns=panel.columns)


def _year_metrics(s: pd.DataFrame) -> pd.DataFrame:
    debt = s["ltd"].fillna(0) + s["std"].fillna(0)
    debt = debt.where(s["ltd"].notna() | s["std"].notna())
    ebit = s["opinc"].where(s["opinc"].notna(), s["pretax"] + s["intexp"].fillna(0))
    gp = s["gp"].where(s["gp"].notna(), s["rev"] - s["cogs"])
    net_debt = debt - s["cash"]
    cap = s["equity"] + net_debt
    return pd.DataFrame({
        "rev": s["rev"], "ebit": ebit, "ebitda": ebit + s["da"].fillna(0), "ni": s["ni"],
        "fcf": s["cfo"] - s["capex"].fillna(0), "intexp": s["intexp"], "debt": debt, "net_debt": net_debt,
        "shares": s["shares"], "eps": s["ni"] / s["shares"],
        "roce": (ebit / cap).where(cap > 0), "gross_margin": gp / s["rev"], "op_margin": ebit / s["rev"],
    })


def fundamentals_us(asof: pd.Timestamp, years: int) -> dict[int, pd.DataFrame]:
    """Métriques annuelles TTM connues à `asof` : clé k = il y a k ans (0 = dernier connu)."""
    panel = data.sec_panel()
    dates = panel.index.get_level_values("date").unique().sort_values()
    d0 = dates[dates <= asof].max()
    out = {}
    for k in range(years + 1):
        dk = d0 - pd.DateOffset(months=12 * k)
        dk = dates[dates <= dk].max() if (dates <= dk).any() else None
        if dk is not None:
            out[k] = _year_metrics(_snap(panel, dk))
    return out


def _cagr(a: pd.Series, b: pd.Series, n: int) -> pd.Series:
    """Croissance annuelle de b (ancien) vers a (récent) ; NaN si le point de départ n'est pas positif."""
    return ((a / b) ** (1 / n) - 1).where((b > 0) & (a > 0))


def build_metrics(asof: pd.Timestamp, cfg: dict) -> pd.DataFrame:
    sc = cfg["screening"]
    n5 = sc["universe"]["history_years_required"]
    n8 = sc["cyclicals_use_cycle_average_years"]
    yrs = fundamentals_us(asof, n8)
    y0 = yrs[0]
    m = pd.DataFrame(index=y0.index)
    for c in ["rev", "ebit", "ebitda", "ni", "fcf", "intexp", "debt", "net_debt", "shares", "eps",
              "gross_margin", "op_margin"]:
        m[c] = y0[c]
    roce = pd.DataFrame({k: v["roce"] for k, v in yrs.items()}).reindex(m.index)
    m["roce_5y"] = roce[[k for k in range(n5) if k in roce]].mean(axis=1, skipna=False)
    m["roce_8y"] = roce[[k for k in range(n8) if k in roce]].mean(axis=1)
    for c in ("gross_margin", "op_margin"):
        m[c + "_8y"] = pd.DataFrame({k: v[c] for k, v in yrs.items() if k < n8}).reindex(m.index).mean(axis=1)
    fcf8 = pd.DataFrame({k: v["fcf"] for k, v in yrs.items() if k < n8}).reindex(m.index)
    ni8 = pd.DataFrame({k: v["ni"] for k, v in yrs.items() if k < n8}).reindex(m.index)
    eps8 = pd.DataFrame({k: v["eps"] for k, v in yrs.items() if k < n8}).reindex(m.index)
    ebit8 = pd.DataFrame({k: v["ebit"] for k, v in yrs.items() if k < n8}).reindex(m.index)
    m["cash_conversion"] = (y0["fcf"] / y0["ni"]).where(y0["ni"] > 0)
    m["cash_conversion_8y"] = (fcf8.sum(axis=1) / ni8.sum(axis=1)).where(ni8.sum(axis=1) > 0)
    m["eps_norm_8y"] = eps8.mean(axis=1)
    m["ebit_norm_8y"] = ebit8.mean(axis=1)
    m["interest_cover"] = np.where(y0["intexp"] > 0, y0["ebit"] / y0["intexp"],
                                   np.where(y0["net_debt"] <= 0, np.inf, np.nan))
    m["net_debt_ebitda"] = (y0["net_debt"] / y0["ebitda"]).where(y0["ebitda"] > 0, np.where(y0["net_debt"] <= 0, 0.0, np.inf))
    m["fcf_neg_last3"] = sum((yrs[k]["fcf"].reindex(m.index) < 0).astype(int) for k in range(3) if k in yrs)
    m["fcf_known_last3"] = sum(yrs[k]["fcf"].reindex(m.index).notna().astype(int) for k in range(3) if k in yrs)
    m["share_cagr_3y"] = _cagr(y0["shares"], yrs[3]["shares"].reindex(m.index), 3) if 3 in yrs else np.nan
    m["eps_cagr_5y"] = _cagr(y0["eps"], yrs[n5]["eps"].reindex(m.index), n5) if n5 in yrs else np.nan
    m["rev_cagr_5y"] = _cagr(y0["rev"], yrs[n5]["rev"].reindex(m.index), n5) if n5 in yrs else np.nan
    m["eps_cagr_8y"] = _cagr(y0["eps"], yrs[n8]["eps"].reindex(m.index), n8) if n8 in yrs else np.nan
    m["history_years"] = sum(yrs[k]["rev"].reindex(m.index).notna().astype(int) for k in yrs) - 1
    m["fund_source"] = "SEC point-in-time"
    return m


LSE_SRC = "LSE 1-2 ans"


def _lse_reports(asof: pd.Timestamp) -> dict[str, dict]:
    """Dernier exercice annuel déposé avant `asof`, par symbole : {report_type: data, "_ccy": devise publiée}."""
    import json
    fy = pd.read_parquet(data.LSE / "financial_reports_fy.parquet")
    fy = fy[fy["period"] == "FY"].copy()
    fy["fiscal_year"] = pd.to_numeric(fy["fiscal_year"], errors="coerce")
    # growth / metrics / ratios n'ont pas d'année : on les rattache à l'exercice des états financiers du même symbole
    fin = fy[fy["report_type"].isin(["income", "balance", "cashflow"])]
    fin = fin[pd.to_datetime(fin["filing_date"], errors="coerce") <= asof]
    out: dict[str, dict] = {}
    for sym, g in fin.groupby("symbol"):
        yr = g["fiscal_year"].max()
        rows = g[g["fiscal_year"] == yr]
        out[sym] = {r.report_type: (json.loads(r.data) if isinstance(r.data, str) else dict(r.data))
                    for r in rows.itertuples()}
        out[sym]["_ccy"] = rows["reported_currency"].iloc[0]
        out[sym]["_year"] = int(yr)
    other = fy[fy["report_type"].isin(["growth", "metrics", "ratios"]) & fy["symbol"].isin(out)]
    for r in other.itertuples():
        out[r.symbol].setdefault(r.report_type, json.loads(r.data) if isinstance(r.data, str) else dict(r.data))
    return out


def build_metrics_lse(asof: pd.Timestamp, u: pd.DataFrame) -> pd.DataFrame:
    """Mêmes colonnes que `build_metrics`, depuis le dernier exercice LSE ; montants convertis dans la devise de
    cotation (pour le prix maximal)."""
    rep = _lse_reports(asof)
    rows = {}
    for t, x in u.iterrows():
        d = rep.get(t)
        if not d or "income" not in d or "balance" not in d:
            continue
        inc, bal, cf = d["income"], d["balance"], d.get("cashflow", {})
        gr, ra = d.get("growth", {}), d.get("ratios", {})
        fx = data.fx_eur(d["_ccy"]) / data.fx_eur(x["currency"])     # devise publiée -> devise de cotation
        if not np.isfinite(fx):
            continue
        num = lambda v: float(v) if v is not None else np.nan
        rev, ebit = num(inc.get("revenue")), num(inc.get("operatingIncome"))
        da, ni, intexp = num(inc.get("depreciationAndAmortization")), num(inc.get("netIncome")), num(inc.get("interestExpense"))
        shares = num(inc.get("weightedAverageShsOutDil")) or num(inc.get("weightedAverageShsOut"))
        debt = num(bal.get("totalDebt"))
        cash = num(bal.get("cashAndShortTermInvestments")) if bal.get("cashAndShortTermInvestments") is not None else num(bal.get("cashAndCashEquivalents"))
        equity = num(bal.get("totalStockholdersEquity"))
        cfo, capex = num(cf.get("operatingCashFlow")), num(cf.get("capitalExpenditure"))
        fcf = cfo + capex if np.isfinite(capex) and capex <= 0 else cfo - abs(capex)
        net_debt = debt - cash
        ebitda = ebit + (da if np.isfinite(da) else 0.0)
        cap = equity + net_debt
        roce = ebit / cap if cap > 0 else np.nan
        five = lambda k: (1 + gr[k]) ** (1 / 5) - 1 if gr.get(k) is not None and gr[k] > -1 else np.nan
        r = {"rev": rev * fx, "ebit": ebit * fx, "ebitda": ebitda * fx, "ni": ni * fx, "fcf": fcf * fx,
             "intexp": intexp * fx, "debt": debt * fx, "net_debt": net_debt * fx, "shares": shares,
             "eps": ni * fx / shares if shares else np.nan,
             "gross_margin": num(ra.get("grossProfitMargin")), "op_margin": ebit / rev if rev else np.nan,
             "roce_5y": roce, "roce_8y": roce}
        r["gross_margin_8y"], r["op_margin_8y"] = r["gross_margin"], r["op_margin"]
        r["cash_conversion"] = r["cash_conversion_8y"] = fcf / ni if ni > 0 else np.nan
        r["eps_norm_8y"], r["ebit_norm_8y"] = r["eps"], r["ebit"]
        r["interest_cover"] = ebit / intexp if intexp > 0 else (np.inf if net_debt <= 0 else np.nan)
        r["net_debt_ebitda"] = net_debt / ebitda if ebitda > 0 else (0.0 if net_debt <= 0 else np.inf)
        # un seul exercice : FCF négatif sur cet exercice = éliminatoire (prudence) ; dilution mesurée sur 1 an
        r["fcf_neg_last3"] = 2 if fcf < 0 else 0
        r["fcf_known_last3"] = 3 if np.isfinite(fcf) else 0
        r["share_cagr_3y"] = num(gr.get("weightedAverageSharesDilutedGrowth"))
        r["eps_cagr_5y"] = five("fiveYNetIncomeGrowthPerShare")
        r["rev_cagr_5y"] = five("fiveYRevenueGrowthPerShare")
        r["eps_cagr_8y"] = r["eps_cagr_5y"]
        r["history_years"] = 1
        r["fund_year"] = d["_year"]
        r["fund_source"] = LSE_SRC
        rows[t] = r
    return pd.DataFrame(rows).T.apply(pd.to_numeric, errors="ignore")


# ---------------------------------------------------------------- catégorie de Lynch §5.3

def lynch_category(row: pd.Series, cfg: dict) -> str:
    sc = cfg["screening"]
    if row.get("sector_key") in sc["cyclical_sectors"]:
        return "cyclique"
    if pd.notna(row.get("eps")) and row["eps"] <= 0:
        return "retournement"
    g = row.get("eps_cagr_5y")
    if pd.notna(g) and g >= sc["fast_grower_eps_cagr"]:
        return "croissance_rapide"
    return "valeur_solide"


# ---------------------------------------------------------------- filtres éliminatoires §5.2

def eliminatory(m: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Un seul critère suffit à exclure. Une donnée manquante empêche la vérification : le titre est exclu
    avec la mention « non vérifiable » (on ne prête pas une qualité qu'on ne peut pas mesurer)."""
    e = cfg["screening"]["eliminatory"]
    out = pd.DataFrame(index=m.index)
    out["el_net_debt_ebitda"] = m["net_debt_ebitda"] > e["net_debt_to_ebitda_max"]
    out["el_interest_cover"] = m["interest_cover"] < e["interest_coverage_min"]
    # charge d'intérêts non publiée (ex. Apple depuis 2024, sociétés sans dette) : sans objet si la dette nette est faible
    ic_na_ok = m["interest_cover"].isna() & (m["net_debt_ebitda"] <= e["interest_cover_unpublished_ok_if_nde_below"])
    out["el_fcf_negative"] = m["fcf_neg_last3"] > e["fcf_negative_years_max_of_last_3"]
    out["el_dilution"] = m["share_cagr_3y"] > e["share_count_cagr_3y_max"]
    out["el_unverifiable"] = (m["net_debt_ebitda"].isna() | (m["interest_cover"].isna() & ~ic_na_ok)
                              | (m["fcf_known_last3"] < 3) | m["share_cagr_3y"].isna())
    out["eliminated"] = out.any(axis=1)
    return out


# ---------------------------------------------------------------- grille §5.3

def _sector_q75(m: pd.DataFrame, col: str) -> pd.Series:
    return m.groupby("sector_key")[col].transform(lambda s: s.quantile(0.75))


def grid(m: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Grille sur 10 points. Secteurs à faibles marges : seuils de marge et de ROCE = quartile supérieur du secteur.
    Cycliques : ROCE, marges et conversion sur la moyenne de 8 ans."""
    sp = cfg["screening"]["score_points"]
    rel = m["sector_key"].isin(cfg["screening"]["sector_relative_sectors"])
    cyc = m["category"].eq("cyclique")
    roce = m["roce_8y"].where(cyc, m["roce_5y"])
    gm = m["gross_margin_8y"].where(cyc, m["gross_margin"])
    om = m["op_margin_8y"].where(cyc, m["op_margin"])
    cc = m["cash_conversion_8y"].where(cyc, m["cash_conversion"])
    tmp = m.assign(_roce=roce, _gm=gm, _om=om)
    thr_roce = pd.Series(sp["roce_5y_min"], index=m.index).where(~rel, _sector_q75(tmp, "_roce"))
    thr_gm = pd.Series(sp["gross_margin_min"], index=m.index).where(~rel, _sector_q75(tmp, "_gm"))
    thr_om = pd.Series(sp["operating_margin_min"], index=m.index).where(~rel, _sector_q75(tmp, "_om"))
    g = pd.DataFrame(index=m.index)
    g["roce_used"] = roce
    g["pt_roce"] = roce > thr_roce
    g["pt_roce_bonus"] = roce > sp["roce_5y_bonus"]
    g["pt_gross_margin"] = gm > thr_gm
    g["pt_op_margin"] = om > thr_om
    g["pt_cash_conversion"] = cc > sp["cash_conversion_min"]
    g["pt_interest_cover"] = m["interest_cover"] > sp["interest_coverage_bonus"]
    g["pt_eps_growth"] = m["eps_cagr_5y"] >= sp["eps_cagr_5y_min"]
    g["pt_rev_growth"] = m["rev_cagr_5y"] >= sp["revenue_cagr_5y_min"]
    g["pt_peg"] = (m["peg"] <= sp["peg_max"]) & (m["peg"] > 0)
    ev_max = np.where(roce > sp["roce_5y_bonus"], sp["ev_ebit_max_if_roce_above_bonus"], sp["ev_ebit_max"])
    g["pt_ev_ebit"] = (m["ev_ebit"] <= ev_max) & (m["ev_ebit"] > 0)
    g["score"] = g[POINT_COLS].fillna(False).astype(int).sum(axis=1)
    return g


# ---------------------------------------------------------------- prix d'achat maximal §5.4

def valuation(m: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Prix_PEG = 1,5 × g(%) × BPA ; Prix_EV_EBIT = (EV/EBIT max × EBIT − dette nette) / actions ;
    Prix_FCF = FCF par action / (inflation + 1 %). Prix max = le plus bas des prix applicables à la catégorie."""
    v = cfg["valuation"]
    sp = cfg["screening"]["score_points"]
    cyc = m["category"].eq("cyclique")
    eps = m["eps_norm_8y"].where(cyc, m["eps"])
    ebit = m["ebit_norm_8y"].where(cyc, m["ebit"])
    g_pct = 100 * m["eps_cagr_5y"]
    out = pd.DataFrame(index=m.index)
    peg_ok = m["category"].isin(["croissance_rapide", "valeur_solide"]) & (g_pct > 0) & (eps > 0)
    out["px_peg"] = (v["peg_cap_for_price"] * g_pct * eps).where(peg_ok)
    ev_max = np.where(m["roce_used"] > sp["roce_5y_bonus"], sp["ev_ebit_max_if_roce_above_bonus"], sp["ev_ebit_max"])
    out["px_ev_ebit"] = ((ev_max * ebit - m["net_debt"]) / m["shares"]).where(ebit > 0)
    out["px_fcf"] = (m["fcf"] / m["shares"] / (v["expected_inflation"] + v["min_fcf_yield_spread"])).where(m["fcf"] > 0)
    out = out.where(out > 0)
    out["max_price"] = out[["px_peg", "px_ev_ebit", "px_fcf"]].min(axis=1, skipna=True)
    cand = out[["px_peg", "px_ev_ebit", "px_fcf"]]
    out["max_price_binding"] = cand.fillna(np.inf).idxmin(axis=1).where(cand.notna().any(axis=1))
    return out


# ---------------------------------------------------------------- assemblage

def screen(asof: pd.Timestamp, cfg: dict) -> pd.DataFrame:
    """Univers + fondamentaux + prix -> métriques, éliminatoires, grille, prix max, statut R11/R12/R13."""
    u = universe(cfg)
    m = build_metrics(asof, cfg)
    us = u[u["country"] == "United States"]
    m = m.reindex(us.index.intersection(m.index))
    # Contre-vérification par le dernier exercice LSE (étiquettes XBRL de dette ou d'intérêts parfois absentes) :
    # on retient la valeur la plus prudente des deux sources pour les éliminatoires.
    lse_nde = us["netDebtToEBITDA"].reindex(m.index)
    lse_ic = us["interestCoverage"].reindex(m.index)
    lse_ic = lse_ic.where(lse_ic > 0)          # 0 = charge d'intérêts non publiée par la source, pas une couverture nulle
    m["net_debt_ebitda"] = np.fmax(m["net_debt_ebitda"], lse_nde)
    m["interest_cover"] = np.fmin(m["interest_cover"], lse_ic)
    # Hors panel SEC : fondamentaux LSE 1-2 ans (une cotation par société, la plus liquide)
    rest = u[~u.index.isin(m.index) & ~u["longName"].isin(us.loc[us.index.intersection(m.index), "longName"])]
    rest = rest.sort_values("adv_eur", ascending=False).drop_duplicates("longName")
    ml = build_metrics_lse(asof, rest)
    m = pd.concat([m, ml])
    m = m.join(u[["longName", "sector", "industry", "sector_key", "gold_like", "country", "currency", "mcap_eur",
                  "adv_eur"]])
    # Une seule classe d'actions par société (ex. GOOGL / GOOG) : la plus liquide
    m = m.sort_values("adv_eur", ascending=False)
    m = m[~m["longName"].duplicated()]
    px = {}
    for t in m.index:
        lp = data.last_price(t, asof)
        if lp:
            px[t] = lp
    m["price"] = pd.Series({t: p for t, (p, _) in px.items()})
    m["price_date"] = pd.Series({t: d for t, (_, d) in px.items()})
    m = m[m["price"].notna()]
    # LSE : nombre d'actions exprimé en unités de la cotation (un ADR peut valoir 2 ou 6 actions ordinaires) :
    # capitalisation corrigée / cours de la cotation. Montants par action recalculés en conséquence.
    lse = m["fund_source"].eq(LSE_SRC)
    eur_px = m["price"] * m["currency"].map(lambda c: data.fx_eur(c))
    m.loc[lse, "shares"] = (m["mcap_eur"] / eur_px)[lse]
    m.loc[lse, "eps"] = (m["ni"] / m["shares"])[lse]
    m.loc[lse, "eps_norm_8y"] = m.loc[lse, "eps"]
    m["mcap"] = m["price"] * m["shares"]        # devise de cotation (pence pour GBp, comme les montants LSE convertis)
    m["ev"] = m["mcap"] + m["net_debt"]
    m["ev_ebit"] = (m["ev"] / m["ebit"]).where(m["ebit"] > 0)
    m["pe"] = (m["price"] / m["eps"]).where(m["eps"] > 0)
    m["peg"] = (m["pe"] / (100 * m["eps_cagr_5y"])).where(m["eps_cagr_5y"] > 0)
    m["category"] = [lynch_category(r, cfg) for _, r in m.iterrows()]
    m = m.join(eliminatory(m, cfg)).join(grid(m, cfg))
    m = m.join(valuation(m, cfg))
    m["discount"] = (1 - m["price"] / m["max_price"]).clip(0, 1)
    m["r11_entry_ok"] = (m["score"] >= cfg["screening"]["entry_score_min"]) & ~m["eliminated"]
    m["r12_exit"] = m["score"] < cfg["screening"]["exit_score_below"]
    m["r13_price_ok"] = m["price"] <= m["max_price"]
    # Hors panel SEC (hors US, ou US absents du panel comme XOM) : non notés (historique insuffisant), mais les
    # éliminatoires de bilan sont vérifiés sur le dernier exercice LSE pour l'admission dans la base (`base_check_1y`).
    ex = u[~u.index.isin(m.index) & ~u["longName"].isin(m["longName"])].copy()
    ex["fund_source"] = "aucun fondamental exploitable"
    ex["eliminated"] = True
    ex["el_unverifiable"] = True
    ex["score"] = np.nan
    e = cfg["screening"]["eliminatory"]
    ex["net_debt_ebitda"] = ex["netDebtToEBITDA"]
    ex["interest_cover"] = ex["interestCoverage"].where(ex["interestCoverage"] > 0)
    ic_ok = (ex["interest_cover"] >= e["interest_coverage_min"]) | (
        ex["interest_cover"].isna() & (ex["net_debt_ebitda"] <= e["interest_cover_unpublished_ok_if_nde_below"]))
    ex["base_check_1y"] = ((ex["net_debt_ebitda"] <= e["net_debt_to_ebitda_max"]) & ic_ok
                           & (ex["priceToFreeCashFlow"] > 0))
    return pd.concat([m, ex[["longName", "sector", "industry", "sector_key", "gold_like", "country", "currency",
                             "mcap_eur", "adv_eur", "fund_source", "eliminated", "el_unverifiable", "score",
                             "net_debt_ebitda", "interest_cover", "base_check_1y"]]])
