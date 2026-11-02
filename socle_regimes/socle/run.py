"""Exécution mensuelle : régime -> rôles -> screening -> classement -> pondération -> timing -> ordres -> risque."""

from __future__ import annotations

import numpy as np
import pandas as pd
import yaml

from . import data, ranking, regime, relval, risk, roles, screening, timing, weighting
from .config import ROOT, load


def _decision_month(date: pd.Timestamp) -> pd.Period:
    """Le 1er jour ouvré du mois M, on décide avec les clôtures de fin de mois M-1 (§3.1)."""
    return pd.Period(date, "M") - 1


def accounts() -> dict:
    f = ROOT / "accounts.yaml"
    return yaml.safe_load(f.read_text()) if f.exists() else {"accounts": {}, "short_horizon_money_eur": 0}


_SCREEN: dict = {}


def run(date: str, pocket_override: str | None = None, quadrant_override: str | None = None,
        light: bool = False, mode: str | None = None) -> dict:
    """`pocket_override` : quadrant forcé pour la seule poche satellite ; `quadrant_override` : quadrant forcé pour
    tout le portefeuille (rôle antifragile compris). Scénarios seulement, jamais pour décider. `light` : sans
    bootstrap §10. `mode` : "A" (ETF / ETC UCITS, §4.1) ou "B" (100 % actions, §4.2) ; défaut meta.mode."""
    cfg = load()
    mode = mode or cfg["meta"]["mode"]
    d = pd.Timestamp(date)
    month = _decision_month(d)
    asof = month.to_timestamp(how="end").normalize()
    w = cfg["regime"]["ma_window_months"]
    out = {"date": d, "month": month, "asof": asof, "cfg": cfg, "notes": [], "scenario": quadrant_override,
           "mode": mode}

    # ---- §3 régime (fins de mois) + contrôle sur moyennes mensuelles
    me, info = data.macro_month_end()
    out["macro_info"] = info
    reg = regime.regime_at(me, month, w)
    out["regime"] = reg
    out["regime_history"] = regime.history(me, w).tail(24)
    avg = data.macro_monthly_average()
    out["regime_control"] = regime.regime_at(avg, avg.index[-1], w)
    for k in ("energie", "monnaie"):
        gap = reg.values[k + "_gap"]
        if abs(gap) < cfg["regime"]["borderline_gap"]:
            out["notes"].append(f"Signal {k} fragile : écart {gap:+.1%} à sa MM 84 mois")
    # seuil de bascule du signal énergie en prix du WTI
    out["wti_threshold"] = float(me.loc[month, "spx"] / reg.values["energie_ma"])
    out["macro_gold"] = float(me.loc[month, "gold"])

    quad = quadrant_override or reg.quadrant
    anti = ("gold" if quad.endswith("inflation") else "bonds") if quadrant_override else reg.antifragile
    out["quadrant"], out["antifragile"] = quad, anti

    # ---- §5 screening (une fois par date)
    if asof not in _SCREEN:
        _SCREEN[asof] = screening.screen(asof, cfg)
    scr = _SCREEN[asof]
    out["screen"] = scr

    # ---- §2 / §4 base
    tgt = roles.base_targets(cfg, anti, quad)
    sat_w = 1 - cfg["architecture"]["base_weight"]
    out["architecture_errors"] = roles.check_architecture(cfg["architecture"]["base_weight"], sat_w, cfg)
    out["base_targets"] = tgt
    inst = roles.mode_a_instruments(cfg) if mode == "A" else {}
    ccy_a = roles.mode_a_currencies(cfg) if mode == "A" else {}
    growth_etf = mode == "A" and cfg["roles_mode_A"]["growth"] == "etf"
    gr = roles.gold_role(month, cfg) if (anti == "gold" and mode == "B") else None
    out["gold_role"] = gr
    gv = None
    if mode == "B" and tgt.get("antifragile_bonds_defensives", 0) > 0:
        gv = roles.gave_vix_basket(month, cfg)
    out["bonds_defensives"] = gv
    basket = roles.growth_basket(asof, cfg, scr)
    out["growth_basket"] = basket

    # ---- §6 classement
    pocket = cfg["satellite_pockets"][pocket_override or quad]
    out["pocket"] = pocket
    sel = scr[scr["score"].notna()].copy()      # notés : SEC point-in-time ou LSE 1-2 ans
    secs = pocket["sectors"]
    in_pocket = sel["sector_key"].isin([s for s in secs if s != "materials_gold_royalty"])
    if "materials_gold_royalty" in secs:      # §4.3 : redevances or seulement (pas les minières)
        in_pocket |= sel.index.isin(roles.GOLD_BUCKETS["royalty_streaming"])
    pk = sel[in_pocket & sel["r11_entry_ok"].astype(bool)].copy()
    mom_all = ranking.momentum_12_1(sel.index.tolist(), asof, cfg)
    ranked_all = ranking.composite(sel[sel["r11_entry_ok"].astype(bool)], mom_all, cfg)
    pk = ranked_all.loc[ranked_all.index.intersection(pk.index)]
    out["pocket_candidates"] = pk.sort_values("composite", ascending=False)
    out["all_ranked"] = ranked_all.sort_values("composite", ascending=False)

    # ---- §8 timing
    acwi = data.ibkr_monthly("ACWI").loc[:month]
    mf = timing.market_filter(acwi, cfg)
    out["r16"] = mf
    px_m = data.monthly_prices(pk.index.tolist(), asof)
    rows = []
    for t, r in pk.iterrows():
        s = px_m[t].loc[:month] if t in px_m else pd.Series(dtype=float)
        alert = timing.stock_alert(s, cfg)
        val = relval.assess(t, r["category"] == "cyclique", month, s, cfg)
        cond = timing.r18_conditions(r, None if alert is None else not alert, mf["triggered"], cfg, val_ok=val["ok"])
        rows.append({"symbol": t, "below_ma10": alert, **cond, "val_ok": val["ok"], "pe_now": val["pe_now"],
                     "pe_med": val["pe_med"], "pe_pct": val["pe_pct"], "pe_eps": val["eps_used"],
                     "val_method": val["method"]})
    cond = pd.DataFrame(rows).set_index("symbol") if rows else pd.DataFrame(
        columns=["below_ma10", "c1_score", "c2_price", "c3_trend_or_discount", "c4_market", "half_weight", "buy",
                 "val_ok", "pe_now", "pe_med", "pe_pct", "pe_eps", "val_method"])
    pk = pk.join(cond)
    out["pocket_candidates"] = pk.sort_values("composite", ascending=False)
    buy = pk[pk["buy"].fillna(False).astype(bool)]
    chosen = ranking.top_per_sector(buy, cfg) if len(buy) else buy
    out["chosen"] = chosen

    # ---- §7 pondération satellites
    sat_lines = pd.Series(dtype=float)
    if len(chosen):
        rets = data.monthly_prices(chosen.index.tolist(), asof, kind="tr").pct_change(fill_method=None).loc[:month]
        rel, method = weighting.pocket_weights(rets.iloc[1:], cfg)
        capped, notes = weighting.apply_caps(rel * sat_w, chosen["sector_key"], cfg)
        # R13 repli (pas d'historique de P/E) : demi-poids, l'excédent reste en cash
        f = cfg["timing"]["relative_valuation"]["fallback_weight_factor"]
        for t in chosen.index[chosen["half_weight"].fillna(False).astype(bool)].intersection(capped.index):
            notes.append(f"R13 repli prix maximal : {t} {capped[t]:.1%} -> {capped[t] * f:.1%} (demi-poids)")
            capped[t] *= f
        # R15 par entreprise sur le portefeuille total : la ligne déjà détenue par la base (ex. minière d'or) compte
        cap = cfg["weighting"]["max_weight_per_name_total"]
        held = {} if growth_etf else {t: tgt["growth_world"] / len(basket["world"]) for t in basket["world"]}
        if not growth_etf:
            held.update({t: tgt["growth_energy"] / len(basket["energy"]) for t in basket["energy"]})
        if gr:
            held.update({t: tgt["antifragile_gold"] * gr["k"] * wb for t, wb in gr["weights_in_basket"].items()})
        for t, wb in held.items():
            if t in capped.index and capped[t] + wb > cap:
                notes.append(f"R15 plafond titre (base + satellite) : {t} {capped[t]:.1%} -> {max(cap - wb, 0):.1%}")
                capped[t] = max(cap - wb, 0.0)
        sat_lines = capped
        out["weight_method"] = method
        out["notes"] += notes
    out["satellite_weights"] = sat_lines
    out["satellite_cash"] = sat_w - float(sat_lines.sum())

    # ---- lignes cibles (portefeuille total)
    lines = []
    if growth_etf:
        lines.append(("base", "croissance_monde", inst["growth_world"]["symbol"], tgt["growth_world"]))
        lines.append(("base", "croissance_energie", inst["growth_energy"]["symbol"], tgt["growth_energy"]))
    else:
        for t in basket["world"]:
            lines.append(("base", "croissance_monde", t, tgt["growth_world"] / len(basket["world"])))
        for t in basket["energy"]:
            lines.append(("base", "croissance_energie", t, tgt["growth_energy"] / len(basket["energy"])))
    if mode == "A":                     # §4.1 : or physique ou obligations d'État 7-10 ans, rôle entier
        if anti == "gold":
            lines.append(("base", "antifragile_or", inst["gold"]["symbol"], tgt["antifragile_gold"]))
        elif quad != "bust_deflation" or cfg["roles_mode_A"]["bonds_in_bust_deflation"] == "etf":
            lines.append(("base", "obligations_etat", inst["bonds"]["symbol"],
                          tgt.get("antifragile_bonds_cash", 0.0) + tgt.get("antifragile_bonds_defensives", 0.0)))
    if gr:
        for t, wb in gr["weights_in_basket"].items():
            lines.append(("base", "antifragile_or", t, tgt["antifragile_gold"] * gr["k"] * wb))
    if gv is not None:
        ch = gv[gv["chosen"]].index
        for t in ch:
            lines.append(("base", "obligations_gave", t, tgt["antifragile_bonds_defensives"] / len(ch)))
    for t, wt in sat_lines.items():
        lines.append(("satellite", pocket["name"], t, float(wt)))
    cash_w = 1 - sum(x[3] for x in lines)
    if mode == "A":                     # §4.1 : le cash va au fonds monétaire EUR, sauf un tampon en compte
        mm = max(cash_w - cfg["roles_mode_A"]["cash_buffer"], 0.0)
        if mm > 0:
            lines.append(("base", "cash_monetaire", inst["cash"]["symbol"], mm))
    lines = pd.DataFrame(lines, columns=["block", "role", "symbol", "weight"])
    cash_w = 1 - lines["weight"].sum()
    out["lines"] = lines
    out["cash_weight"] = cash_w
    if mode == "A":
        out["cash_breakdown"] = {"base_cash": 0.0, "or_non_investi (1-k)": 0.0, "obligations_cash": 0.0,
                                 "satellites_non_investis": 0.0, "tampon": cash_w}
    else:
        out["cash_breakdown"] = {"base_cash": tgt["cash"],
                                 "or_non_investi (1-k)": (tgt.get("antifragile_gold", 0) * (1 - (gr["k"] * sum(gr["weights_in_basket"].values()) if gr else 0))),
                                 "obligations_cash": tgt.get("antifragile_bonds_cash", 0.0),
                                 "satellites_non_investis": out["satellite_cash"]}

    # ---- ordres (montants, tranches R19, garde-fous §11)
    acc = accounts()
    caps = {k: v["capital_eur"] for k, v in acc["accounts"].items()}
    total = sum(caps.values()) or 0.0
    out["accounts"] = caps
    orders = []
    start = d + pd.offsets.BDay(0)
    for _, l in lines.iterrows():
        p = data.last_price(l.symbol, asof + pd.Timedelta(days=5))
        u = data.universe().set_index("symbol")
        cur = ccy_a.get(l.symbol) or (u.loc[l.symbol, "currency"] if l.symbol in u.index else "USD")
        fx = data.fx_eur(cur)
        px_eur = p[0] * fx if p else np.nan
        amount = l.weight * total
        row = scr.loc[l.symbol] if l.symbol in scr.index else None
        sat = l.block == "satellite"
        oc = risk.pretrade(risk.OrderCheck(
            symbol=l.symbol, side="BUY", weight_after=l.weight, is_satellite=sat,
            sector_weight_after=float(sat_lines[chosen["sector_key"].reindex(sat_lines.index) == chosen.loc[l.symbol, "sector_key"]].sum()) if sat else None,
            price=p[0] if p else None, max_price=float(row["max_price"]) if (sat and row is not None) else None,
            valuation_ok=_val_ok(chosen, l.symbol) if sat else None,
            net_debt_ebitda=float(row["net_debt_ebitda"]) if (sat and row is not None) else None,
            interest_cover=float(row["interest_cover"]) if (sat and row is not None) else None,
            short_horizon_money=bool(acc.get("short_horizon_money_eur", 0) > 0 and sat),
            diversified_fund=l.symbol in ccy_a), cfg)
        orders.append({"block": l.block, "role": l.role, "symbol": l.symbol, "weight": l.weight,
                       "amount_eur": amount, "price": p[0] if p else np.nan, "price_date": p[1] if p else None,
                       "currency": cur, "price_eur": px_eur, "shares": amount / px_eur if px_eur else np.nan,
                       "tranche_eur": amount / cfg["timing"]["entry_tranches"],
                       "per_account_eur": {k: amount * c / total for k, c in caps.items()} if total else {},
                       "blocks": oc.blocks,
                       "rules": _rules_for(l, mode)})
    orders = pd.DataFrame(orders)
    out["orders"] = _account_overrides(orders, acc, gr)
    out["tranche_dates"] = [t for t, _ in timing.tranches(1.0, start, cfg)]

    # ---- §10 objectif
    if light:
        return out
    hist = risk.portfolio_history(cfg, satellite_alpha=0.03)
    out["objective"] = risk.block_bootstrap(hist, cfg)
    out["objective_no_alpha"] = risk.block_bootstrap(risk.portfolio_history(cfg, satellite_alpha=0.0), cfg)
    out["journal"] = risk.journal_read()
    return out


def _account_overrides(orders: pd.DataFrame, acc: dict, gr: dict | None) -> pd.DataFrame:
    """Compte avec `gold_miners_max: n` (accounts.yaml) : le montant des minières de ce compte est réparti sur les n
    minières les plus corrélées à l'or (R7), pour éviter des lignes trop petites. R8 (≥ 3 noms) reste respecté."""
    if gr is None or not len(orders):
        return orders
    el = gr["eligibility"]
    miners = el[(el["bucket"] == "gold_miners_large") & el["eligible"]].sort_values("corr_gold", ascending=False)
    for name, a in acc["accounts"].items():
        n = a.get("gold_miners_max")
        if not n:
            continue
        keep = set(miners.index[:max(n, 3)])
        mask = orders["symbol"].isin(miners.index) & orders["role"].eq("antifragile_or")
        tot = sum(x[name] for x in orders.loc[mask, "per_account_eur"])
        for i in orders.index[mask]:
            d = dict(orders.at[i, "per_account_eur"])
            d[name] = tot / len(keep) if orders.at[i, "symbol"] in keep else 0.0
            orders.at[i, "per_account_eur"] = d
    return orders


def _val_ok(chosen: pd.DataFrame, t: str) -> bool | None:
    v = chosen.loc[t, "val_ok"] if t in chosen.index else None
    return None if v is None or pd.isna(v) else bool(v)


def _rules_for(l, mode: str = "B") -> str:
    if l.role == "obligations_etat":
        return "R4 (S_monnaie = +1), §4.1 mode A : ETF obligations d'État 7-10 ans"
    if l.role == "cash_monetaire":
        return "§4.1 mode A : cash en fonds monétaire EUR (tampon en compte)"
    if l.role == "antifragile_or" and mode == "A":
        return "R4 (S_monnaie = −1), §4.1 mode A : ETC or physique"
    if l.role == "croissance_monde":
        return "R1, croissance de la base"
    if l.role == "croissance_energie":
        return "R3 (≥ 20 % énergie)"
    if l.role == "antifragile_or":
        return "R4 (S_monnaie = −1), R7, R8, ajustement k"
    if l.role == "obligations_gave":
        return "R4 (S_monnaie = +1), §4.2 moitié défensive, variante Gave"
    return "R6, R11, R13, R14, R15, R18, R19"
