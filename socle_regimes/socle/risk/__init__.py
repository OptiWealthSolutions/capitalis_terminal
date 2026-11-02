"""§10-11 Module risque : objectif par bootstrap par blocs, critère d'échec R24, garde-fous pré-ordre, journal."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .. import data
from ..config import ROOT
from ..regime import above_ma, bond_tr

JOURNAL = ROOT / "journal" / "decisions.jsonl"


# ---------------------------------------------------------------- objectif §10.1

def research_returns() -> pd.DataFrame:
    """Rendements mensuels US de la recherche (actions avec dividendes, T-bill, obligation 10 ans, or) depuis 1972,
    séries moyennes mensuelles (annexe A)."""
    from ..data import RESEARCH
    def ld(f, c):
        x = pd.read_csv(RESEARCH / f)
        return pd.Series(x[c].values, index=pd.PeriodIndex(pd.to_datetime(x["Date"]), freq="M")).groupby(level=0).last()
    spx, div = ld("shiller.csv", "SP500"), ld("shiller.csv", "Dividend")
    y, gold, cpi = ld("gs10.csv", "Rate"), ld("gold.csv", "Price"), ld("cpi.csv", "Index")
    tb = tbill_monthly()
    df = pd.DataFrame({"spx": spx, "div": div, "y": y, "gold": gold, "cpi": cpi}).dropna(subset=["spx", "y", "gold"])
    # dividende Shiller manquant après mi-2023 : rendement constant du dernier point connu
    last_dy = (df["div"] / df["spx"]).replace(0, np.nan).dropna().iloc[-1]
    df["div"] = df["div"].where(df["div"] > 0, df["spx"] * last_dy)
    r = pd.DataFrame(index=df.index)
    r["eq"] = (df["spx"] + df["div"] / 12) / df["spx"].shift(1) - 1
    r["b10"] = [np.nan] + [bond_tr(a / 100, b / 100) for a, b in zip(df["y"][:-1], df["y"][1:])]
    r["gold"] = df["gold"].pct_change()
    r["cash"] = (tb.reindex(df.index).ffill() / 100 / 12).shift(1)
    r["infl"] = df["cpi"].pct_change(fill_method=None)
    return r.dropna(subset=["eq", "b10", "gold", "infl"])


def tbill_monthly() -> pd.Series:
    """T-bill 3 mois (%) : statsmodels macrodata (trimestriel, 1959-2009) puis fichier mensuel 2009-2026,
    comme research/backtest.py."""
    import importlib.util
    from ..data import RESEARCH
    pkg = Path(importlib.util.find_spec("statsmodels").origin).parent      # sans importer statsmodels.api
    md = pd.read_csv(pkg / "datasets" / "macrodata" / "macrodata.csv")
    early = {pd.Period(year=int(r.year), month=int((r.quarter - 1) * 3 + 1 + k), freq="M"): r.tbilrate
             for _, r in md.iterrows() for k in range(3)}
    late = pd.read_csv(RESEARCH / "tbill_2009_2026.txt", sep=" ", header=None, names=["d", "r"])
    late = pd.Series(late["r"].values, index=pd.PeriodIndex(late["d"], freq="M"))
    early = pd.Series(early)
    return pd.concat([early[early.index < late.index[0]], late]).sort_index()


def portfolio_history(cfg: dict, satellite_alpha: float) -> pd.Series:
    """70/30 : base croissance + or ou obligations selon S_monnaie (signal du mois précédent), cash = le reste,
    satellites = actions + `satellite_alpha` par an. Proxy mode A, sans frais (pour l'objectif seulement)."""
    r = research_returns()
    r = r[r.index >= pd.Period("1972-01", "M")]
    idx_b = (1 + r["b10"]).cumprod()
    idx_g = (1 + r["gold"]).cumprod()
    s_m = above_ma(idx_b / idx_g, cfg["regime"]["ma_window_months"]).shift(1).fillna(-1)
    anti = np.where(s_m > 0, r["b10"], r["gold"])
    a = cfg["architecture"]
    bw = a["base_weight"]
    b = a["base"]
    aw = np.where(s_m > 0, b["antifragile_bonds"], b["antifragile_gold"])
    base = b["growth"] * r["eq"] + (1 - b["growth"] - aw) * r["cash"] + aw * anti
    sat = r["eq"] + satellite_alpha / 12
    nominal = bw * base + (1 - bw) * sat
    # inflation recentrée (annexe A.8) : rendement réel historique + inflation supposée
    pi = cfg["objective"]["inflation_assumption"]
    return (1 + nominal) / (1 + r["infl"]) * (1 + pi) ** (1 / 12) - 1


def block_bootstrap(monthly: pd.Series, cfg: dict) -> dict:
    """20 000 décennies simulées par tirage de blocs de 12 mois réels (graine 42), sur des rendements nominaux à
    inflation recentrée (voir portfolio_history)."""
    b = cfg["objective"]["bootstrap"]
    rng = np.random.default_rng(b["seed"])
    x = monthly.dropna().values
    nb = b["horizon_months"] // b["block_months"]
    starts = rng.integers(0, len(x) - b["block_months"], size=(b["n_sims"], nb))
    paths = np.stack([x[s:s + b["block_months"]] for s in starts.ravel()]).reshape(b["n_sims"], -1)
    cagr = np.prod(1 + paths, axis=1) ** (12 / paths.shape[1]) - 1
    wealth = np.cumprod(1 + paths, axis=1)
    mdd = (wealth / np.maximum.accumulate(wealth, axis=1) - 1).min(axis=1)
    o = cfg["objective"]
    return {"median": float(np.median(cagr)), "p10": float(np.percentile(cagr, 10)),
            "p_floor": float((cagr >= o["floor_nominal_10y"]).mean()),
            "p_10": float((cagr >= 0.10).mean()), "p_12": float((cagr >= 0.12).mean()),
            "p_15": float((cagr >= 0.15).mean()),
            "mdd_median": float(np.median(mdd)), "mdd_p10": float(np.percentile(mdd, 10))}


def required_satellite_return(target: float, base_return: float, cfg: dict) -> float:
    """§10.1 — r_satellites = (r_cible − w_base × r_base) / (1 − w_base)."""
    w = cfg["architecture"]["base_weight"]
    return (target - w * base_return) / (1 - w)


def failure_criterion(monthly_returns: pd.Series, cfg: dict) -> dict:
    """R24 — rendement annualisé sur 5 ans glissants < 4,5 % : on rouvre la méthode."""
    fc = cfg["objective"]["failure_criterion"]
    r = monthly_returns.dropna()
    if len(r) < 60:
        return {"available": False, "months": len(r), "triggered": False}
    c = float(np.prod(1 + r.tail(60)) ** (12 / 60) - 1)
    return {"available": True, "rolling_5y_cagr": c, "triggered": c < fc["below"]}


# ---------------------------------------------------------------- garde-fous §11

@dataclass
class OrderCheck:
    symbol: str
    side: str
    weight_after: float
    sector_weight_after: float | None = None
    price: float | None = None
    max_price: float | None = None
    valuation_ok: bool | None = None     # R13 adoucie : None = pas d'historique de P/E, repli sur max_price
    net_debt_ebitda: float | None = None
    interest_cover: float | None = None
    rise_6m: float | None = None
    score_recomputed: bool = True
    thesis_invalidated: bool = False
    antifragile_holds_gold_and_bonds: bool = False
    rule_bypassed: bool = False
    method_change_without_failure: bool = False
    index_drop_today: float | None = None
    news_age_hours: float | None = None
    short_horizon_money: bool = False
    is_satellite: bool = True
    diversified_fund: bool = False       # ETF / ETC du mode A : le plafond R15 par entreprise ne s'applique pas
    blocks: list = field(default_factory=list)


def pretrade(o: OrderCheck, cfg: dict) -> OrderCheck:
    """Bloque l'ordre si une seule réponse est « oui » (§11)."""
    e = cfg["screening"]["eliminatory"]
    t = cfg["timing"]
    wc = cfg["weighting"]
    b = []
    buy = o.side == "BUY"
    if buy and o.rise_6m is not None and o.rise_6m > 0.50 and not o.score_recomputed:
        b.append("hausse > 50 % sur 6 mois sans score recalculé")
    if o.rule_bypassed:
        b.append("règle écrite contournée")
    if buy and o.is_satellite and o.net_debt_ebitda is not None and o.net_debt_ebitda > e["net_debt_to_ebitda_max"]:
        b.append(f"dette nette / EBITDA {o.net_debt_ebitda:.1f} > {e['net_debt_to_ebitda_max']}")
    if buy and o.is_satellite and o.interest_cover is not None and o.interest_cover < e["interest_coverage_min"]:
        b.append(f"couverture des intérêts {o.interest_cover:.1f} < {e['interest_coverage_min']}")
    if buy and o.thesis_invalidated:
        b.append("renforcement d'une thèse invalidée")
    if o.antifragile_holds_gold_and_bonds:
        b.append("or ET obligations dans l'antifragile (R4)")
    if buy and o.is_satellite and o.valuation_ok is False:
        b.append("P/E au-dessus de sa médiane 5 ans (R13)")
    elif buy and o.is_satellite and o.valuation_ok is None and o.price is not None and \
            (o.max_price is None or o.price > o.max_price):
        b.append("prix > prix maximal (R13, repli)")
    if buy and not o.diversified_fund and o.weight_after > wc["max_weight_per_name_total"] + 1e-9:
        b.append(f"ligne {o.weight_after:.1%} > 5 % du total (R15)")
    if buy and o.is_satellite and o.sector_weight_after is not None and \
            o.sector_weight_after > wc["max_weight_per_sector_in_satellites"] + 1e-9:
        b.append(f"secteur {o.sector_weight_after:.1%} > plafond (R15)")
    if o.method_change_without_failure:
        b.append("changement de méthode sans critère d'échec (R24)")
    if o.index_drop_today is not None and o.index_drop_today <= -t["no_trade_after_index_drop_pct"]:
        b.append(f"indice {o.index_drop_today:.1%} aujourd'hui (pas de décision à chaud)")
    if o.news_age_hours is not None and o.news_age_hours < t["no_trade_cooldown_hours"]:
        b.append("information de moins de 48 h")
    if buy and o.is_satellite and o.short_horizon_money:
        b.append("argent à 2-3 ans placé en satellites (§10.2)")
    o.blocks = b
    return o


def journal_write(entry: dict, path: Path = JOURNAL) -> None:
    """§11 — chaque ordre VALIDÉ par l'humain : date, ligne, montant, règles, thèse, invalidation."""
    need = {"date", "symbol", "amount_eur", "rules", "thesis", "invalidation"}
    missing = need - set(entry)
    if missing:
        raise ValueError(f"entrée de journal incomplète : {sorted(missing)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")


def journal_read(path: Path = JOURNAL) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def order_dict(o: OrderCheck) -> dict:
    return asdict(o)


# ---------------------------------------------------------------- tableau de bord : risque des portefeuilles cibles

def fx_month_end() -> pd.DataFrame:
    """EUR par unité de devise, fin de mois (BCE, data/raw/ecb_fx_daily.csv). EUR = 1."""
    from ..config import ROOT
    f = pd.read_csv(ROOT / "data" / "raw" / "ecb_fx_daily.csv", usecols=["CURRENCY", "TIME_PERIOD", "OBS_VALUE"])
    f["TIME_PERIOD"] = pd.to_datetime(f["TIME_PERIOD"])
    w = f.pivot_table(index="TIME_PERIOD", columns="CURRENCY", values="OBS_VALUE")
    m = (1.0 / w).groupby(w.index.to_period("M")).last()
    m["EUR"] = 1.0
    return m


def lines_returns_eur(lines: pd.DataFrame, currencies: dict[str, str], start: str, end: pd.Period) -> pd.DataFrame:
    """Rendements mensuels en EUR de chaque ligne (rendement total US, cours hors US). Mois manquant : moyenne des
    lignes du même rôle ce mois-là (sinon 0)."""
    fx = fx_month_end()
    asof = end.to_timestamp(how="end")
    out = {}
    for sym in lines["symbol"].unique():
        d = data.daily_prices(sym, "tr")
        if d is None:
            continue
        d = d[d.index <= asof]
        m = d.groupby(d.index.to_period("M")).last()
        ccy = currencies.get(sym, "USD").replace("GBp", "GBP")
        if ccy not in fx:
            continue
        r = (m * fx[ccy].reindex(m.index)).pct_change(fill_method=None)
        out[sym] = r
    R = pd.DataFrame(out).loc[pd.Period(start, "M") + 1:end]
    role = lines.drop_duplicates("symbol").set_index("symbol")["role"]
    for sym in lines["symbol"].unique():
        if sym not in R:
            R[sym] = np.nan
        peers = [t for t in R.columns if role.get(t) == role.get(sym) and t != sym]
        R[sym] = R[sym].fillna(R[peers].mean(axis=1) if peers else 0.0).fillna(0.0)
    return R


def target_risk(lines: pd.DataFrame, currencies: dict[str, str], end: pd.Period, capital: float, cfg: dict) -> dict:
    """VaR historique / paramétrique, pire mois, pire chute et épisodes de stress du portefeuille cible tenu à poids
    fixes (cash à 0 %). Rétro-calcul : les titres d'aujourd'hui appliqués au passé (biais de sélection)."""
    k = cfg["risk_kpis"]
    w = lines.groupby("symbol")["weight"].sum()
    R = lines_returns_eur(lines, currencies, k["start_month"], end)
    p = (R[w.index] * w).sum(axis=1)
    out = {"months": len(p), "start": str(p.index[0]), "end": str(p.index[-1]),
           "invested": float(w.sum()), "vol_annual": float(p.std() * np.sqrt(12)),
           "mean_annual": float((1 + p).prod() ** (12 / len(p)) - 1), "worst_month": float(p.min()),
           "worst_month_date": str(p.idxmin())}
    for lv in k["var_levels"]:
        q = float(np.quantile(p, 1 - lv))
        out[f"var_{int(lv * 100)}_1m"] = -q
        out[f"cvar_{int(lv * 100)}_1m"] = float(-p[p <= q].mean())
    mu, sd = p.mean() * 12, p.std() * np.sqrt(12)
    out["var_95_1y_param"] = float(-(mu - 1.645 * sd))
    cum = (1 + p).cumprod()
    out["max_drawdown"] = float((cum / cum.cummax() - 1).min())
    out["stress"] = {name: float((1 + p.loc[a:b]).prod() - 1) for name, (a, b) in k["stress_episodes"].items()
                     if pd.Period(a, "M") >= p.index[0]}
    out["capital"] = capital
    out["series"] = [round(float(x), 5) for x in p]
    return out
