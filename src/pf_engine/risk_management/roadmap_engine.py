"""
Road Map Systematic Execution Engine.
Implements institutional portfolio execution rules:
1. Cash for Crash reserve monitoring (10% target in risk-free monetary assets).
2. Dynamic Chandelier ATR trailing stops and profit targets.
3. 3-tier selling discipline (Thesis invalidation, profit scale-out, liquidity arbitrage).
4. 3-tranche scale-in entry execution with anti-martingale protection.
5. Actionable Broker Order Tickets (Market, Limit GTC, Stop-Loss) with detailed quant rationales.
"""

from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd
import logging

from backend.price_history import download as download_history

logger = logging.getLogger(__name__)


def calculate_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    """Calculates Average True Range (ATR) using Wilder's exponential smoothing."""
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1.0 / period, adjust=False).mean()
    return atr


def calculate_rsi(close: pd.Series, period: int = 14) -> float:
    """Computes standard Relative Strength Index (RSI)."""
    if len(close) < period + 1:
        return 50.0
    delta = close.diff().dropna()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.rolling(window=period, min_periods=period).mean().iloc[-1]
    avg_loss = loss.rolling(window=period, min_periods=period).mean().iloc[-1]
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return float(100.0 - (100.0 / (1.0 + rs)))


_TICKER_FETCH_MAP: dict[str, str] = {
    "BRK.B": "BRK-B",
    "BRK B": "BRK-B",
    "VUAA": "VUAA.DE",
    "SGLD": "SGLD.L",
    "DTLE": "2B78.DE",
    "RMS": "RMS.PA",
    "ASML": "ASML.AS",
}


def build_portfolio_roadmap(
    tickers: List[str],
    positions: Optional[List[Dict[str, Any]]] = None,
    weights: Optional[List[float]] = None,
    total_capital: float = 20000.0,
    cash_reserve_pct: float = 10.0,
    atr_period: int = 14,
    chandelier_multiplier: float = 2.8,
    pullback_atr_multiplier: float = 0.8,
    max_loss_atr_multiplier: float = 1.5,
) -> Dict[str, Any]:
    """
    Main computational pipeline generating the complete daily Road Map for a portfolio.
    Supports both live active positions and pre-launch positions awaiting execution.
    """
    if not tickers:
        raise ValueError("Aucun ticker fourni pour la feuille de route.")

    clean_tickers = [t.strip().upper() for t in tickers if t.strip()]
    fetch_symbols = list(set([_TICKER_FETCH_MAP.get(t, t) for t in clean_tickers] + ["^GSPC", "^VIX"]))

    # 1. Fetch 1y OHLCV: LSE -> yfinance -> local DB, stale series rejected (backend.price_history)
    raw_data = download_history(fetch_symbols, period="1y", interval="1d")
    closes = pd.DataFrame()
    highs = pd.DataFrame()
    lows = pd.DataFrame()

    if raw_data is not None and not raw_data.empty:
        if isinstance(raw_data.columns, pd.MultiIndex):
            closes = raw_data["Close"].copy() if "Close" in raw_data else pd.DataFrame()
            highs = raw_data["High"].copy() if "High" in raw_data else closes.copy()
            lows = raw_data["Low"].copy() if "Low" in raw_data else closes.copy()
        else:
            closes = raw_data[["Close"]].copy() if "Close" in raw_data else raw_data.copy()
            highs = closes.copy()
            lows = closes.copy()

    # Remap downloaded columns to match clean_tickers
    for t in clean_tickers:
        mapped = _TICKER_FETCH_MAP.get(t, t)
        if mapped != t and not closes.empty and mapped in closes.columns and t not in closes.columns:
            closes[t] = closes[mapped]
            if not highs.empty and mapped in highs.columns:
                highs[t] = highs[mapped]
            if not lows.empty and mapped in lows.columns:
                lows[t] = lows[mapped]

    if closes.empty or not any(t in closes.columns for t in clean_tickers):
        raise ValueError("Impossible de télécharger les données de marché pour la Road Map.")

    # 2. Process Macro & Crash Radar (^GSPC and ^VIX)
    sp500_close = pd.Series()
    if "^GSPC" in closes.columns:
        sp500_close = closes["^GSPC"].dropna()
    elif "SPY" in closes.columns:
        sp500_close = closes["SPY"].dropna()

    vix_close = closes["^VIX"].dropna() if "^VIX" in closes.columns else pd.Series()

    sp500_curr = float(sp500_close.iloc[-1]) if len(sp500_close) > 0 else 5800.0
    sp500_52w_high = float(sp500_close.max()) if len(sp500_close) > 0 else sp500_curr
    sp500_drawdown_pct = float(((sp500_curr / max(sp500_52w_high, 1.0)) - 1.0) * 100.0)

    vix_curr = float(vix_close.iloc[-1]) if len(vix_close) > 0 else 16.0

    # 3. Cash for Crash reserve calculations
    target_cash_eur = round(total_capital * (cash_reserve_pct / 100.0), 2)
    invested_target_eur = round(total_capital - target_cash_eur, 2)
    monetary_yield_pct = 3.60  # Typical €STR annual yield (CSH2 / XEON)
    annual_interest_eur = round(target_cash_eur * (monetary_yield_pct / 100.0), 2)

    # Crash radar triggers
    tranche_1_trigger = bool(sp500_drawdown_pct <= -10.0)
    tranche_2_trigger = bool(sp500_drawdown_pct <= -18.0 or vix_curr >= 32.0)

    if tranche_2_trigger:
        deployable_cash = target_cash_eur
        crash_action_text = (
            f"DÉPLOIEMENT URGENCE : Marché à {sp500_drawdown_pct:.1f}% / VIX {vix_curr:.1f}. "
            f"Activer Tranches 1 & 2 ({target_cash_eur:.0f} € disponibles pour accumulation creux)."
        )
        crash_status_badge = "URGENCE_CRASH"
    elif tranche_1_trigger:
        deployable_cash = round(target_cash_eur * 0.5, 2)
        crash_action_text = (
            f"DÉPLOIEMENT VOLATILITÉ : Marché à {sp500_drawdown_pct:.1f}%. "
            f"Déployer Tranche 1 ({deployable_cash:.0f} € sur replis sectoriels)."
        )
        crash_status_badge = "ALERTE_REPLI"
    else:
        deployable_cash = 0.0
        crash_action_text = (
            f"VEILLE MONÉTAIRE : Conditions stables (S&P 500 à {sp500_drawdown_pct:+.1f}%, VIX {vix_curr:.1f}). "
            f"Maintenir 100% de la réserve ({target_cash_eur:.0f} €) sur support monétaire €STR (~{annual_interest_eur:.0f} €/an sans risque)."
        )
        crash_status_badge = "VEILLE_ACTIVE"

    crash_reserve = {
        "target_cash_eur": target_cash_eur,
        "invested_target_eur": invested_target_eur,
        "cash_reserve_pct": cash_reserve_pct,
        "support_monetaire": "ETF Monétaire €STR (ex: CSH2 / XEON)",
        "taux_sans_risque_pct": monetary_yield_pct,
        "interets_annuels_estimes_eur": annual_interest_eur,
        "sp500_current": round(sp500_curr, 2),
        "sp500_drawdown_pct": round(sp500_drawdown_pct, 2),
        "vix_current": round(vix_curr, 2),
        "tranche_1_trigger": tranche_1_trigger,
        "tranche_2_trigger": tranche_2_trigger,
        "deployable_cash_today_eur": deployable_cash,
        "crash_action_text": crash_action_text,
        "status_badge": crash_status_badge,
    }

    # 4. Map user positions if provided
    pos_map: Dict[str, Dict[str, Any]] = {}
    if positions:
        for p in positions:
            t = str(p.get("ticker", "")).strip().upper()
            if t:
                pos_map[t] = {
                    "shares": float(p.get("shares", 0.0) or 0.0),
                    "entry_price": float(p.get("entry_price", 0.0) or 0.0),
                    "entry_date": str(p.get("entry_date", "")).strip(),
                    "notes": str(p.get("notes", "")).strip(),
                    "weight": float(p.get("weight", 0.0) or 0.0),
                    "is_entered": bool(p.get("is_entered", True) if float(p.get("shares", 0.0) or 0.0) > 0 and float(p.get("entry_price", 0.0) or 0.0) > 0 else False),
                }

    # Weight resolution per ticker
    weight_by_ticker: Dict[str, float] = {}
    if weights and len(weights) == len(clean_tickers):
        for sym, w in zip(clean_tickers, weights):
            if float(w or 0.0) > 0:
                weight_by_ticker[sym] = float(w)
    for sym, p_info in pos_map.items():
        w_p = float(p_info.get("weight", 0.0) or 0.0)
        if w_p > 0 and sym not in weight_by_ticker:
            weight_by_ticker[sym] = w_p

    # 5. Target Budget per line
    n_tickers = len(clean_tickers)
    eq_budget_per_line = round(invested_target_eur / max(1, n_tickers), 2)

    # 6. Asset-by-Asset quantitative analysis
    asset_rows = []
    total_mv = 0.0
    total_cost = 0.0

    for idx, t in enumerate(clean_tickers):
        if t not in closes.columns:
            continue
        c = closes[t].dropna()
        h = highs[t].dropna() if t in highs.columns else c
        l = lows[t].dropna() if t in lows.columns else c

        if len(c) < 20:
            continue

        p_curr = float(c.iloc[-1])
        pos = pos_map.get(t, {})

        raw_shares = float(pos.get("shares", 0.0))
        raw_entry = float(pos.get("entry_price", 0.0))
        entry_date = pos.get("entry_date", "")
        notes = pos.get("notes", "")

        # Target weight allocation (strictly respects portfolio optimization weights)
        line_weight_pct = 100.0 / n_tickers
        if t in weight_by_ticker and weight_by_ticker[t] > 0:
            w_val = float(weight_by_ticker[t])
            line_weight_pct = w_val * 100.0 if w_val <= 1.0 else w_val
        elif weights and idx < len(weights) and float(weights[idx] or 0.0) > 0:
            w_val = float(weights[idx])
            line_weight_pct = w_val * 100.0 if w_val <= 1.0 else w_val
        elif pos.get("weight") and float(pos.get("weight", 0.0) or 0.0) > 0:
            w_val = float(pos.get("weight"))
            line_weight_pct = w_val * 100.0 if w_val <= 1.0 else w_val
        line_target_budget = round(invested_target_eur * (line_weight_pct / 100.0), 2)

        # Detect whether position is already live in the market or awaiting launch
        is_entered = bool(raw_shares > 0 and raw_entry > 0 and pos.get("is_entered", True))

        if is_entered:
            shares = raw_shares
            entry_price = raw_entry
            cost = round(shares * entry_price, 2)
            mv = round(shares * p_curr, 2)
            pnl_eur = round(mv - cost, 2)
            pnl_pct = round(((p_curr / entry_price) - 1.0) * 100.0, 2)
            total_mv += mv
            total_cost += cost
            status_text = "POSITION ACTIVE"
        else:
            # Pre-launch position
            shares = 0.0
            entry_price = p_curr
            cost = 0.0
            mv = 0.0
            pnl_eur = 0.0
            pnl_pct = 0.0
            status_text = "EN ATTENTE DE LANCEMENT"

        # Technical indicators
        sma20 = float(c.rolling(20).mean().iloc[-1]) if len(c) >= 20 else p_curr
        sma50 = float(c.rolling(50).mean().iloc[-1]) if len(c) >= 50 else sma20
        sma200 = float(c.rolling(200).mean().iloc[-1]) if len(c) >= 200 else sma50

        atr_series = calculate_atr(h, l, c, period=atr_period)
        atr_curr = float(atr_series.iloc[-1]) if len(atr_series) > 0 else p_curr * 0.02
        atr_pct = float((atr_curr / p_curr) * 100.0)

        rsi_14 = calculate_rsi(c, period=14)

        # Period High since entry
        h_since_entry = pd.Series(dtype=float)
        if entry_date:
            try:
                h_since_entry = h.loc[h.index >= str(entry_date)[:10]]
            except Exception:
                h_since_entry = pd.Series(dtype=float)

        if not is_entered:
            h_max = p_curr
            chandelier_stop = round(max(0.01, p_curr - (chandelier_multiplier * atr_curr)), 2)
            dist_to_stop_pct = round(((p_curr - chandelier_stop) / p_curr) * 100.0, 2)
            dist_from_ath_pct = 0.0
            is_stop_triggered = False
        else:
            if len(h_since_entry) > 0:
                h_max = max(float(h_since_entry.max()), entry_price, p_curr)
            else:
                recent_lookback = min(len(h), 60)
                h_recent = float(h.iloc[-recent_lookback:].max()) if recent_lookback > 0 else p_curr
                h_max = max(entry_price, p_curr, min(h_recent, entry_price * 1.35))

            dist_from_ath_pct = float(((p_curr / h_max) - 1.0) * 100.0)

            # Chandelier Trailing Stop
            initial_stop = max(0.01, entry_price - (chandelier_multiplier * atr_curr))
            ratchet_stop = max(0.01, h_max - (chandelier_multiplier * atr_curr))
            chandelier_stop = round(max(initial_stop, ratchet_stop), 2)

            dist_to_stop_pct = float(((p_curr - chandelier_stop) / p_curr) * 100.0)
            is_stop_triggered = bool(p_curr < chandelier_stop)

        # Profit Targets
        target_1 = max(entry_price * 1.15, sma50 + 2.0 * atr_curr)
        target_2 = max(entry_price * 1.30, sma50 + 3.5 * atr_curr)
        is_target_1_hit = bool(p_curr >= target_1)
        is_target_2_hit = bool(p_curr >= target_2)

        # Thesis invalidation
        is_below_sma200 = bool(p_curr < sma200)
        is_death_cross = bool(sma50 < sma200)
        is_thesis_invalidated = bool(is_below_sma200 and is_death_cross)

        # Scale-in Tranche 2 Pullback level
        tranche_2_limit = round(max(0.01, sma20 - (pullback_atr_multiplier * atr_curr)), 2)
        dist_to_tranche_2_pct = float(((p_curr - tranche_2_limit) / p_curr) * 100.0)
        is_in_buy_zone = bool(dist_to_tranche_2_pct <= 1.0 and p_curr >= sma200)

        # Anti-Martingale rule
        max_allowed_loss_eur = max_loss_atr_multiplier * atr_curr
        loss_from_entry = entry_price - p_curr
        anti_martingale_warning = bool(is_entered and loss_from_entry > max_allowed_loss_eur)

        # Liquidity Arbitrage Priority
        if rsi_14 < 45.0 and p_curr < sma50:
            liquidity_priority = "HAUTE"
            liquidity_reason = "Momentum faible (RSI < 45 & sous SMA50)"
        elif p_curr < sma20:
            liquidity_priority = "MOYENNE"
            liquidity_reason = "Consolidation sous SMA20"
        else:
            liquidity_priority = "FAIBLE"
            liquidity_reason = "Tendance saine (Ligne à conserver)"

        # Shares calculations for launch tranches
        tr1_budget = round(line_target_budget * 0.33, 2)
        tr2_budget = round(line_target_budget * 0.33, 2)
        tr1_shares_calc = max(1, int(round(tr1_budget / max(p_curr, 0.01))))
        tr2_shares_calc = max(1, int(round(tr2_budget / max(tranche_2_limit, 0.01))))

        # ── ACTION DIRECTIVE & BROKER ORDER TICKET ──
        if not is_entered:
            # Pre-launch Mode
            action_code = "PRE_LAUNCH_BUY"
            action_badge = "success"
            action_title = "LANCEMENT : ACHAT TRANCHE 1 (33%)"
            action_desc = (
                f"Initier la ligne éclaireur : Acheter {tr1_shares_calc} actions @ {p_curr:.2f} € "
                f"(~{tr1_shares_calc * p_curr:.0f} €). Placer l'ordre limite Tranche 2 à {tranche_2_limit:.2f} € "
                f"et le Stop Chandelier initial à {chandelier_stop:.2f} €."
            )
            order_ticket = {
                "order_action": "ACHAT",
                "order_type": "ORDRE AU MARCHÉ / LIMITE",
                "shares_to_execute": tr1_shares_calc,
                "price_target": round(p_curr, 2),
                "estimated_amount_eur": round(tr1_shares_calc * p_curr, 2),
                "time_in_force": "GTC",
                "stop_loss_initial": round(chandelier_stop, 2),
                "order_instruction": (
                    f"ACHAT TRANCHE 1 : {tr1_shares_calc} actions {t} au cours actuel ({p_curr:.2f} €). "
                    f"Stop initial calibré à {chandelier_stop:.2f} € (-{chandelier_multiplier}x ATR)."
                ),
                "detailed_rationale": (
                    f"Ligne non encore en position dans le portefeuille. Budget cible total : {line_target_budget:.0f} €. "
                    f"Processus d'entrée systématique : Tranche 1 (33% = {tr1_budget:.0f} €) à exécuter pour ancrer la ligne. "
                    f"La Tranche 2 (33% = {tr2_budget:.0f} €) sera accumulée sur ordre limite de repli à {tranche_2_limit:.2f} €."
                ),
            }
        elif is_stop_triggered:
            action_code = "STOP_LOSS"
            action_badge = "danger"
            action_title = "STOP-LOSS EXÉCUTABLE"
            action_desc = f"Clôturer à {p_curr:.2f} € (en-dessous du Chandelier Stop {chandelier_stop:.2f} €)."
            order_ticket = {
                "order_action": "VENTE TOTALE",
                "order_type": "ORDRE AU MARCHÉ / STOP DÉCLENCHÉ",
                "shares_to_execute": shares,
                "price_target": round(p_curr, 2),
                "estimated_amount_eur": round(shares * p_curr, 2),
                "time_in_force": "IMMEDIAT",
                "stop_loss_initial": round(chandelier_stop, 2),
                "order_instruction": f"VENTE 100% : Liquider {shares} actions {t} au marché ({p_curr:.2f} €). Stop Chandelier ({chandelier_stop:.2f} €) violé.",
                "detailed_rationale": (
                    f"Le cours actuel ({p_curr:.2f} €) a cassé le trailing stop Chandelier ({chandelier_stop:.2f} €). "
                    f"Selon Kaminski & Lo (2014), la sortie immédiate prévient les momentum crashes et protège le capital."
                ),
            }
        elif is_thesis_invalidated:
            action_code = "THESIS_EXIT"
            action_badge = "danger"
            action_title = "THÈSE INVALIDÉE (SORTIE STRUCTURELLE)"
            action_desc = f"Sortie structurelle : cours sous SMA200 ({sma200:.2f} €) avec Death Cross."
            order_ticket = {
                "order_action": "VENTE TOTALE",
                "order_type": "ORDRE AU MARCHÉ",
                "shares_to_execute": shares,
                "price_target": round(p_curr, 2),
                "estimated_amount_eur": round(shares * p_curr, 2),
                "time_in_force": "IMMEDIAT",
                "stop_loss_initial": round(chandelier_stop, 2),
                "order_instruction": f"VENTE 100% : Clôturer {shares} actions {t}. Rupture de tendance SMA200 ({sma200:.2f} €) et SMA50 < SMA200.",
                "detailed_rationale": (
                    f"La structure technique fondamentale est invalidée : le titre est passé sous sa moyenne mobile 200 jours ({sma200:.2f} €) "
                    f"avec une moyenne 50 jours baissière ({sma50:.2f} €). Sortie sans attendre de faux rebond."
                ),
            }
        elif is_target_2_hit:
            trim_shares = max(1, int(round(shares * 0.33)))
            action_code = "TAKE_PROFIT_2"
            action_badge = "warning"
            action_title = "TAKE PROFIT (PALIER 2 - ALLÉGER 33%)"
            action_desc = f"Alléger 33% supplémentaires ({trim_shares} actions @ {p_curr:.2f} €). Cible Palier 2 ({target_2:.2f} €) atteinte."
            order_ticket = {
                "order_action": "VENTE PARTIELLE (33%)",
                "order_type": "ORDRE LIMITE",
                "shares_to_execute": trim_shares,
                "price_target": round(p_curr, 2),
                "estimated_amount_eur": round(trim_shares * p_curr, 2),
                "time_in_force": "DAY",
                "stop_loss_initial": round(chandelier_stop, 2),
                "order_instruction": f"ALLÉGEMENT 33% : Vendre {trim_shares} actions {t} @ {p_curr:.2f} €. Conserver le solde ({shares - trim_shares} actions) en trailing stop.",
                "detailed_rationale": (
                    f"Le titre a atteint le Palier 2 de valorisation ({target_2:.2f} €, extension > +3.5x ATR). "
                    f"Sécurisation des profits : prise de bénéfices sur un tiers du bloc pour verrouiller la plus-value."
                ),
            }
        elif is_target_1_hit:
            trim_shares = max(1, int(round(shares * 0.33)))
            action_code = "TAKE_PROFIT_1"
            action_badge = "warning"
            action_title = "TAKE PROFIT (PALIER 1 - ALLÉGER 33%)"
            action_desc = f"Sécuriser les gains : alléger 33% ({trim_shares} actions @ {p_curr:.2f} €). Cible Palier 1 ({target_1:.2f} €) atteinte."
            order_ticket = {
                "order_action": "VENTE PARTIELLE (33%)",
                "order_type": "ORDRE LIMITE",
                "shares_to_execute": trim_shares,
                "price_target": round(p_curr, 2),
                "estimated_amount_eur": round(trim_shares * p_curr, 2),
                "time_in_force": "DAY",
                "stop_loss_initial": round(chandelier_stop, 2),
                "order_instruction": f"ALLÉGEMENT 33% : Vendre {trim_shares} actions {t} @ {p_curr:.2f} €. Remonter le Stop Chandelier sur le reste de la position.",
                "detailed_rationale": (
                    f"La première cible de surperformance ({target_1:.2f} €, +15% / +2x ATR) est atteinte. "
                    f"Allégement méthodique d'un tiers pour passer la position en 'risk-free trade'."
                ),
            }
        elif is_in_buy_zone and not anti_martingale_warning:
            action_code = "BUY_TRANCHE_2"
            action_badge = "success"
            action_title = "ORDRE LIMITE TRANCHE 2 (ACCUMULATION)"
            action_desc = f"Zone de repli atteinte : poser ordre limite d'accumulation pour {tr2_shares_calc} actions à {tranche_2_limit:.2f} €."
            order_ticket = {
                "order_action": "ACHAT TRANCHE 2",
                "order_type": "ORDRE LIMITE GTC",
                "shares_to_execute": tr2_shares_calc,
                "price_target": round(tranche_2_limit, 2),
                "estimated_amount_eur": round(tr2_shares_calc * tranche_2_limit, 2),
                "time_in_force": "GTC",
                "stop_loss_initial": round(chandelier_stop, 2),
                "order_instruction": f"ACHAT LIMITE GTC : Acheter {tr2_shares_calc} actions {t} @ {tranche_2_limit:.2f} € (Repli optimal SMA20 - 0.8 ATR).",
                "detailed_rationale": (
                    f"Le titre teste son support dynamique (SMA20 - 0.8 ATR = {tranche_2_limit:.2f} €) dans le cadre d'une tendance saine (cours > SMA200). "
                    f"Cette entrée en repli permet de capter la moyenne harmonique avantageuse sans antisélection."
                ),
            }
        elif anti_martingale_warning:
            action_code = "HOLD_NO_ADD"
            action_badge = "caution"
            action_title = "CONSERVER (ACCUMULATION BLOQUÉE)"
            action_desc = f"Perte > 1.5 ATR ({max_allowed_loss_eur:.2f} €). Moyennage à la baisse strictement interdit."
            order_ticket = {
                "order_action": "CONSERVER SANS RENFORT",
                "order_type": "SURVEILLANCE STRICTE",
                "shares_to_execute": 0,
                "price_target": round(p_curr, 2),
                "estimated_amount_eur": 0.0,
                "time_in_force": "N/A",
                "stop_loss_initial": round(chandelier_stop, 2),
                "order_instruction": f"AUCUN ACHAT AUTORISÉ : La perte ({loss_from_entry:.2f} €) dépasse 1.5x ATR. Stop actif à {chandelier_stop:.2f} €.",
                "detailed_rationale": (
                    f"Barrière Anti-Martingale déclenchée. Le cours ({p_curr:.2f} €) est trop éloigné du prix d'entrée ({entry_price:.2f} €). "
                    f"Règle quantitative : ne jamais moyenner à la baisse un titre en sous-performance prononcée."
                ),
            }
        elif liquidity_priority == "HAUTE":
            action_code = "LIQUIDITY_CANDIDATE"
            action_badge = "neutral"
            action_title = "CANDIDAT LIQUIDITÉ (ARBITRAGE)"
            action_desc = f"Ligne prioritaire à alléger en cas de nouvelle opportunité à score supérieur (+20 pts)."
            order_ticket = {
                "order_action": "ARBITRAGE POTENTIEL",
                "order_type": "VENTE CONDITIONNELLE",
                "shares_to_execute": shares,
                "price_target": round(p_curr, 2),
                "estimated_amount_eur": round(shares * p_curr, 2),
                "time_in_force": "SURVEILLANCE",
                "stop_loss_initial": round(chandelier_stop, 2),
                "order_instruction": f"CANDIDAT VENTE : En cas de nouvelle idée à Sharpe incrémental supérieur, céder en priorité {shares} actions {t}.",
                "detailed_rationale": (
                    f"Règle de Garleanu & Pedersen : le titre affiche un momentum essoufflé (RSI = {rsi_14:.1f} < 45, sous SMA50). "
                    f"C'est la première ligne à sacrifier pour libérer du capital sans dégrader le ratio de Sharpe global."
                ),
            }
        else:
            action_code = "HOLD"
            action_badge = "info"
            action_title = "CONSERVER LA POSITION"
            action_desc = f"Tendance saine. Trailing stop actif à {chandelier_stop:.2f} € (+{dist_to_stop_pct:.1f}% de marge)."
            order_ticket = {
                "order_action": "CONSERVER",
                "order_type": "AUCUN ORDRE REQUIS",
                "shares_to_execute": 0,
                "price_target": round(p_curr, 2),
                "estimated_amount_eur": 0.0,
                "time_in_force": "N/A",
                "stop_loss_initial": round(chandelier_stop, 2),
                "order_instruction": f"MAINTENIR : Laisser courir la position avec Stop Chandelier surveillé à {chandelier_stop:.2f} €.",
                "detailed_rationale": (
                    f"Le titre évolue en tendance haussière régulière au-dessus de ses moyennes mobiles. "
                    f"Marge de sécurité confortable (+{dist_to_stop_pct:.1f}%) par rapport au trailing stop."
                ),
            }

        asset_rows.append({
            "ticker": t,
            "is_entered": is_entered,
            "status_text": status_text,
            "entry_date": entry_date,
            "notes": notes,
            "shares": shares,
            "entry_price": round(entry_price, 2),
            "current_price": round(p_curr, 2),
            "cost_eur": cost,
            "market_value_eur": mv,
            "pnl_eur": pnl_eur,
            "pnl_pct": pnl_pct,
            "target_budget_eur": line_target_budget,
            "target_weight_pct": round(line_weight_pct, 2),
            "indicators": {
                "atr_14": round(atr_curr, 2),
                "atr_pct": round(atr_pct, 2),
                "sma_20": round(sma20, 2),
                "sma_50": round(sma50, 2),
                "sma_200": round(sma200, 2),
                "rsi_14": round(rsi_14, 1),
                "ath_period": round(h_max, 2),
                "dist_ath_pct": round(dist_from_ath_pct, 2),
            },
            "stops_and_targets": {
                "chandelier_stop": round(chandelier_stop, 2),
                "dist_to_stop_pct": round(dist_to_stop_pct, 2),
                "is_stop_triggered": is_stop_triggered,
                "target_palier_1": round(target_1, 2),
                "target_palier_2": round(target_2, 2),
                "is_target_1_hit": is_target_1_hit,
                "is_target_2_hit": is_target_2_hit,
            },
            "tranches": {
                "tranche_1_shares": tr1_shares_calc,
                "tranche_1_budget": tr1_budget,
                "tranche_2_shares": tr2_shares_calc,
                "tranche_2_limit_price": tranche_2_limit,
                "tranche_2_dist_pct": round(dist_to_tranche_2_pct, 2),
                "is_in_buy_zone": is_in_buy_zone,
                "anti_martingale_warning": anti_martingale_warning,
            },
            "liquidity": {
                "priority": liquidity_priority,
                "reason": liquidity_reason,
            },
            "action": {
                "code": action_code,
                "badge": action_badge,
                "title": action_title,
                "description": action_desc,
            },
            "order_ticket": order_ticket,
        })

    # Summary statistics
    n_entered = sum(1 for r in asset_rows if r["is_entered"])
    n_pre_launch = sum(1 for r in asset_rows if not r["is_entered"])
    n_actions_required = sum(
        1 for r in asset_rows if r["action"]["code"] in ("PRE_LAUNCH_BUY", "STOP_LOSS", "THESIS_EXIT", "TAKE_PROFIT_1", "TAKE_PROFIT_2", "BUY_TRANCHE_2")
    )
    n_stops_warning = sum(
        1 for r in asset_rows if r["is_entered"] and (r["stops_and_targets"]["dist_to_stop_pct"] < 4.0 or r["stops_and_targets"]["is_stop_triggered"])
    )
    n_buy_opportunities = sum(1 for r in asset_rows if r["tranches"]["is_in_buy_zone"])

    return {
        "total_capital": total_capital,
        "invested_capital": round(total_cost if total_cost > 0 else invested_target_eur, 2),
        "current_market_value": round(total_mv if total_mv > 0 else invested_target_eur, 2),
        "cash_reserve": crash_reserve,
        "summary": {
            "total_assets": len(asset_rows),
            "positions_entered": n_entered,
            "positions_awaiting_launch": n_pre_launch,
            "actions_required_today": n_actions_required,
            "stop_loss_warnings": n_stops_warning,
            "buy_opportunities_tranche_2": n_buy_opportunities,
        },
        "assets": asset_rows,
    }
