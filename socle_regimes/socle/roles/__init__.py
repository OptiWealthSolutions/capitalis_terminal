"""§2 / §4 Module rôles : poids de la base, implémentation mode B (actions), proxys or et obligations (R1-R3, R7-R9)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .. import data

# Sous-paniers « or » candidats (§4.2). Une société n'entre que si elle passe R7 ; la liste fixe la catégorie,
# pas l'éligibilité. OR (Osisko) et SAND (Sandstorm, absorbée par Royal Gold en 2025) n'ont pas de prix locaux.
GOLD_BUCKETS = {
    "royalty_streaming": ["FNV", "WPM", "RGLD", "TFPM", "OR"],
    "gold_miners_large": ["NEM", "AEM", "B", "KGC", "GFI", "AU", "AGI"],
}


def base_split(cfg: dict, antifragile: str) -> tuple[float, float, float]:
    """Parts de la base (croissance, cash, antifragile actif) pour `antifragile` = "gold" | "bonds" (R1, R4) ;
    le cash est le reste."""
    b = cfg["architecture"]["base"]
    a = b["antifragile_gold" if antifragile == "gold" else "antifragile_bonds"]
    return b["growth"], 1 - b["growth"] - a, a


def base_targets(cfg: dict, antifragile: str, quadrant: str) -> dict[str, float]:
    """Poids cibles du portefeuille total par rôle de la base (R1, R3, R4, R9)."""
    a = cfg["architecture"]
    bw = a["base_weight"]
    gs, cs, af = base_split(cfg, antifragile)
    g = bw * gs
    out = {"growth_world": g * (1 - a["energy_min_share_of_growth"]),
           "growth_energy": g * a["energy_min_share_of_growth"],
           "cash": bw * cs}
    if antifragile == "gold":
        out["antifragile_gold"] = bw * af
    else:
        split = cfg["roles_mode_B"]["bonds"]["deflationary_bust" if quadrant == "bust_deflation" else "normal"]
        out["antifragile_bonds_cash"] = bw * af * split["cash"]
        out["antifragile_bonds_defensives"] = bw * af * split["defensives"]
    return out


def mode_a_instruments(cfg: dict) -> dict[str, dict]:
    """§4.1 mode A : instrument retenu par rôle (premier de la liste config.yaml)."""
    return {role: dict(lst[0], symbol=str(lst[0]["symbol"])) for role, lst in cfg["roles_mode_A"]["instruments"].items()}


def mode_a_currencies(cfg: dict, history: bool = False) -> dict[str, str]:
    """Devise de cotation de chaque instrument du mode A ; `history` : devise de la série de substitution."""
    out = {}
    for lst in cfg["roles_mode_A"]["instruments"].values():
        for i in lst:
            out[str(i["symbol"])] = i["history"]["currency"] if (history and i.get("history")) else i["currency"]
    return out


def check_architecture(base_weight: float, satellites_weight: float, cfg: dict) -> list[str]:
    """R1 base ≥ 60 % ; R2 satellites ≤ 40 %."""
    errs = []
    if base_weight < 0.60 - 1e-9:
        errs.append(f"R1 : base {base_weight:.1%} < 60 %")
    if satellites_weight > cfg["architecture"]["satellites_weight_max"] + 1e-9:
        errs.append(f"R2 : satellites {satellites_weight:.1%} > {cfg['architecture']['satellites_weight_max']:.0%}")
    return errs


def _rets(px: pd.DataFrame) -> pd.DataFrame:
    return px.pct_change(fill_method=None)


def gold_eligibility(asof_month: pd.Period, cfg: dict) -> pd.DataFrame:
    """R7 — corrélation 36 mois avec l'or ≥ 0,60 et bêta 36 mois au marché actions ≤ 0,70 (rendements mensuels,
    données jusqu'au mois `asof_month` inclus)."""
    rb = cfg["roles_mode_B"]["gold"]
    n = rb["vol_match"]["window_months"]
    names = [t for b in GOLD_BUCKETS.values() for t in b]
    px = data.monthly_prices(names, asof_month.to_timestamp(how="end"))
    gold = data.ibkr_monthly("GLD")
    mkt = data.ibkr_monthly("SPY")
    r = _rets(px).loc[:asof_month].tail(n)
    rg = gold.pct_change().reindex(r.index)
    rm = mkt.pct_change().reindex(r.index)
    rows = []
    for b, tick in GOLD_BUCKETS.items():
        for t in tick:
            if t not in r or r[t].notna().sum() < n:
                rows.append({"symbol": t, "bucket": b, "months": int(r[t].notna().sum()) if t in r else 0,
                             "corr_gold": np.nan, "beta_market": np.nan, "vol": np.nan, "eligible": False,
                             "reason": "historique < 36 mois ou prix absent"})
                continue
            x = r[t]
            corr = x.corr(rg)
            beta = x.cov(rm) / rm.var()
            ok = corr >= rb["eligibility"]["min_corr_gold_36m"] and beta <= rb["eligibility"]["max_beta_market_36m"]
            rows.append({"symbol": t, "bucket": b, "months": n, "corr_gold": corr, "beta_market": beta,
                         "vol": x.std() * np.sqrt(12), "eligible": ok,
                         "reason": "" if ok else ("corrélation < 0,60" if corr < rb["eligibility"]["min_corr_gold_36m"]
                                                  else "bêta > 0,70")})
    return pd.DataFrame(rows).set_index("symbol")


def gold_role(asof_month: pd.Period, cfg: dict) -> dict:
    """Panier or : 50 % redevances + 50 % grandes minières (poids égaux dans chaque sous-panier), ajusté en
    volatilité : k = min(1, vol36(or) / vol36(panier)), le reste en cash (§4.2). R8 : ≥ 3 noms par sous-panier,
    sinon le sous-panier manquant reste en cash."""
    rb = cfg["roles_mode_B"]["gold"]
    n = rb["vol_match"]["window_months"]
    el = gold_eligibility(asof_month, cfg)
    weights, notes = {}, []
    for b, share in rb["blend"].items():
        ok = el[(el["bucket"] == b) & el["eligible"]].index.tolist()
        if len(ok) < rb["min_names_per_bucket"]:
            notes.append(f"R8 : {b} n'a que {len(ok)} nom(s) éligible(s) (< {rb['min_names_per_bucket']}) -> part en cash")
            continue
        for t in ok:
            weights[t] = share / len(ok)
    px = data.monthly_prices(list(weights), asof_month.to_timestamp(how="end"))
    r = _rets(px).loc[:asof_month].tail(n)
    rg = data.ibkr_monthly("GLD").pct_change().reindex(r.index)
    if weights:
        basket = (r[list(weights)] * pd.Series(weights)).sum(axis=1) / sum(weights.values())
        k = min(rb["vol_match"]["k_cap"], rg.std() / basket.std())
    else:
        k = 0.0
    invested = sum(weights.values())
    return {"eligibility": el, "weights_in_basket": weights, "k": k,
            "equity_share": k * invested, "cash_share": 1 - k * invested, "notes": notes,
            "vol_gold": rg.std() * np.sqrt(12)}


def _listing(u: pd.DataFrame, names: pd.Index, asof: pd.Timestamp, prefer: list[str]) -> dict[str, str]:
    """Une cotation par société : la première devise de `prefer` qui a un cours, sinon la plus liquide."""
    out = {}
    for name in names:
        rows = u[u["longName"] == name].sort_values("adv_eur", ascending=False)
        rows = rows[[bool(data.last_price(t, asof)) for t in rows.index]]
        if not len(rows):
            continue
        for c in prefer:
            hit = rows[rows["currency"] == c]
            if len(hit):
                out[name] = hit.index[0]
                break
        else:
            out[name] = rows.index[0]
    return out


def base_admission(scr: pd.DataFrame, u: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Admission d'une société dans le rôle croissance (décision du 2026-11-02) : aucun éliminatoire réel et
    score ≥ `min_score` si notée par le panel SEC ; filtres de bilan du dernier exercice LSE sinon ; banques et
    assurances exemptées (ratios de dette sans objet). Une ligne par société (`longName`)."""
    g = cfg["roles_mode_B"]["growth"]
    from ..config import BANK_INSURANCE_HINTS
    co = u.sort_values("mcap_eur", ascending=False).drop_duplicates("longName")
    sc = scr.sort_values("adv_eur", ascending=False).drop_duplicates("longName").set_index("longName")
    rows = []
    real = ["el_net_debt_ebitda", "el_interest_cover", "el_fcf_negative", "el_dilution"]
    for t, r in co.iterrows():
        bank = g["banks_insurance_exempt"] and any(h in str(r["industry"]) for h in BANK_INSURANCE_HINTS)
        x = sc.loc[r["longName"]] if r["longName"] in sc.index else None
        if bank:
            ok, why, src = True, "banque/assurance : filtres de bilan sans objet", "exempté"
        elif x is None:
            ok, why, src = False, "aucune donnée fondamentale", "—"
        elif pd.notna(x["score"]):
            flags = [c[3:] for c in real + ["el_unverifiable"] if bool(x.get(c))]
            ok = not flags and x["score"] >= g["min_score"]
            why = ", ".join(flags) if flags else (f"score {x['score']:.0f} < {g['min_score']}" if not ok else "")
            src = "SEC" if x["fund_source"] == "SEC point-in-time" else "LSE 1-2 ans"
        else:
            ok = bool(x.get("base_check_1y"))
            why = "" if ok else "bilan du dernier exercice hors seuils ou incomplet"
            src = "LSE 1 an"
        rows.append({"symbol": t, "longName": r["longName"], "sector_key": r["sector_key"], "industry": r["industry"],
                     "mcap_eur": r["mcap_eur"], "admitted": ok, "reason": why, "source": src,
                     "score": None if x is None else x.get("score"),
                     "net_debt_ebitda": None if x is None else x.get("net_debt_ebitda")})
    return pd.DataFrame(rows).set_index("longName")


def growth_basket(asof: pd.Timestamp, cfg: dict, scr: pd.DataFrame, u: pd.DataFrame | None = None) -> dict:
    """Rôle croissance en mode B : panier ≥ 20 actions (§4.2). Plus grandes capitalisations admissibles
    (`base_admission`), au plus `max_per_sector` par secteur ; énergie (R3) : plus grands producteurs admissibles.
    `u` : univers à utiliser (défaut : univers du jour ; le backtest passe des capitalisations à la date)."""
    from ..screening import universe
    g = cfg["roles_mode_B"]["growth"]
    u = universe(cfg, grid=False) if u is None else u
    adm = base_admission(scr, u, cfg).sort_values("mcap_eur", ascending=False)
    producers = adm["industry"].fillna("").str.contains("Oil & Gas Integrated|Exploration & Production")
    pick = {"world": [], "energy": []}
    review = []
    per_sector: dict[str, int] = {}
    listing = _listing(u, adm.index[:400], asof, g["prefer_currency"])
    for name, r in adm.iterrows():
        if name not in listing:
            continue
        bucket = "energy" if (r["sector_key"] == "energy" and producers[name]) else (
            None if r["sector_key"] == "energy" else "world")
        if bucket is None:
            continue
        n_max = g["n_energy"] if bucket == "energy" else g["n_world"]
        if len(pick[bucket]) >= n_max:
            continue
        status = "retenu" if r["admitted"] else "écarté"
        why = r["reason"]
        if r["admitted"] and bucket == "world" and per_sector.get(r["sector_key"], 0) >= g["max_per_sector"]:
            status, why = "écarté", f"plafond {g['max_per_sector']} titres par secteur"
        if status == "retenu":
            pick[bucket].append(listing[name])
            if bucket == "world":
                per_sector[r["sector_key"]] = per_sector.get(r["sector_key"], 0) + 1
        review.append({"bucket": bucket, "symbol": listing[name], "longName": name, "sector_key": r["sector_key"],
                       "mcap_eur": r["mcap_eur"], "score": r["score"], "net_debt_ebitda": r["net_debt_ebitda"],
                       "source": r["source"], "status": status, "reason": why})
        if len(pick["world"]) >= g["n_world"] and len(pick["energy"]) >= g["n_energy"]:
            break
    return {**pick, "review": pd.DataFrame(review)}


def gave_vix_basket(asof_month: pd.Period, cfg: dict) -> pd.DataFrame:
    """Moitié « défensives » du rôle obligations, variante Gave (décision 2026-11-02) : grandes capitalisations US
    de bêta 36 mois dans ]0, max_beta], volatilité ≤ max_vol, classées par corrélation la moins négative avec la
    variation mensuelle du VIX. Ce n'est pas un substitut obligataire (corrélation ≈ 0,3 avec les obligations)."""
    c = cfg["roles_mode_B"]["bonds"]["gave_vix"]
    u = data.universe()
    u = u[(u["country"] == c["country"]) & (u["marketCapNow"] >= c["min_market_cap_usd"])
          & ~u["is_etf"].fillna(False).astype(bool)]
    u = u.drop_duplicates("longName").set_index("symbol")
    px = data._us_daily("tr")
    cols = [t for t in u.index if t in px.columns]
    m = px[cols].groupby(px.index.to_period("M")).last().loc[:asof_month]
    r = m.pct_change(fill_method=None).iloc[-c["window_months"]:]
    r = r.loc[:, r.notna().sum() >= c["window_months"] - 1]
    spy = data.ibkr_monthly("SPY").pct_change().reindex(r.index)
    dv = data.vix_month_end().diff().reindex(r.index)
    beta = r.apply(lambda x: x.cov(spy) / spy.var())
    vol = r.std() * np.sqrt(12)
    cv = r.apply(lambda x: x.corr(dv))
    t = pd.DataFrame({"longName": u["longName"].reindex(r.columns), "sector": u["sector"].reindex(r.columns),
                      "beta": beta, "vol": vol, "corr_dvix": cv})
    t["eligible"] = (t["beta"] > 0) & (t["beta"] <= c["max_beta"]) & (t["vol"] <= c["max_vol"])
    t = t.sort_values("corr_dvix", ascending=False)
    t["chosen"] = False
    t.loc[t[t["eligible"]].index[:c["n_names"]], "chosen"] = True
    return t
