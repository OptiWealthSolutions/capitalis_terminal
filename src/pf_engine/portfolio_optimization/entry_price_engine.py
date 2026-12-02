"""
Optimal Entry Price Detection Engine.
Identifies ideal accumulation levels, support zones, and limit order entry prices
for each asset in the portfolio using multi-timeframe moving averages, Bollinger bands, and RSI.
"""

from typing import Any
import numpy as np
import pandas as pd
import logging

from backend.price_history import download as download_history

logger = logging.getLogger(__name__)


def calculate_rsi(series: pd.Series, period: int = 14) -> float:
    """Computes standard 14-day Relative Strength Index (RSI)."""
    if len(series) < period + 1:
        return 50.0
    delta = series.diff().dropna()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.rolling(window=period, min_periods=period).mean().iloc[-1]
    avg_loss = loss.rolling(window=period, min_periods=period).mean().iloc[-1]
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return float(100.0 - (100.0 / (1.0 + rs)))


def find_ideal_entry_prices(tickers: list[str]) -> list[dict[str, Any]]:
    """
    Scans historical 1y/2y OHLCV data for each ticker to compute optimal buy levels:
    - 200-day Simple Moving Average (SMA200)
    - 50-day Simple Moving Average (SMA50)
    - 20-day Lower Bollinger Band (2σ)
    - 14-day RSI
    - Statistical dip target & recommended Limit Order price
    """
    if not tickers:
        return []

    # Download 1y history for all tickers
    def _fetch():
        return download_history(tickers, period="1y", interval="1d")  # LSE -> yfinance -> DB, never raises

    raw = _fetch()
    if raw is None or raw.empty:
        return []

    if isinstance(raw.columns, pd.MultiIndex):
        closes = raw["Close"]
        highs = raw["High"] if "High" in raw else closes
        lows = raw["Low"] if "Low" in raw else closes
    else:
        closes = raw[["Close"]] if "Close" in raw else raw
        highs = closes
        lows = closes
        if len(tickers) == 1:
            closes.columns = tickers
            highs.columns = tickers
            lows.columns = tickers

    results = []

    for t in tickers:
        if t not in closes.columns:
            continue
        c = closes[t].dropna()
        if len(c) < 20:
            continue

        p_curr = float(c.iloc[-1])
        sma50 = float(c.rolling(50).mean().iloc[-1]) if len(c) >= 50 else float(c.mean())
        sma200 = float(c.rolling(200).mean().iloc[-1]) if len(c) >= 200 else sma50

        # Bollinger Bands (20-day, 2 std)
        roll20 = c.rolling(20)
        sma20 = float(roll20.mean().iloc[-1])
        std20 = float(roll20.std().iloc[-1])
        bb_lower = max(0.01, sma20 - 2.0 * std20)
        bb_upper = sma20 + 2.0 * std20

        # RSI 14
        rsi = calculate_rsi(c, period=14)

        # 52-week High / Low
        hi_52 = float(c.max())
        lo_52 = float(c.min())

        # Quantitative Ideal Entry Price calculation:
        # In an uptrend (P > SMA200), ideal accumulation is on a test of SMA50,
        # or the lower Bollinger band, or ~2% above SMA200.
        # In a consolidation/downtrend, optimal accumulation level is the lower band or deep support.
        if p_curr >= sma200:
            # Bullish / Uptrend regime: pullback to dynamic support
            candidates = [
                sma50 * 0.99,            # 1% under SMA50
                bb_lower,                # Lower Bollinger Band
                sma200 * 1.02,           # Retest of SMA200 (+2% bounce zone)
                p_curr * 0.96            # Default -4% dip
            ]
            # Filter candidates that are below or at current price
            valid_targets = [val for val in candidates if val <= p_curr * 1.005 and val > 0]
            if valid_targets:
                ideal_buy = float(np.median(valid_targets))
            else:
                ideal_buy = p_curr * 0.96
        else:
            # Bearish or Deep value regime: accumulate near lower band or bottom consolidation
            candidates = [
                bb_lower,
                lo_52 * 1.03,            # +3% above 52w low
                p_curr * 0.95,
            ]
            ideal_buy = float(min(candidates))

        ideal_buy = round(ideal_buy, 2)
        gap_pct = round(((ideal_buy - p_curr) / p_curr) * 100.0, 2)

        # Status & Technical Rationale
        if p_curr <= ideal_buy * 1.015:
            status = "OPPORTUNITE_ACHAT"
            status_label = "Zone d'Achat Immédiate"
            status_color = "var(--green)"
            rationale = (
                f"Cours actuel ({p_curr:.2f}€) en zone d'accumulation optimale. "
                f"Proche de la borne basse Bollinger ({bb_lower:.2f}€) et support technique."
            )
            limit_order = round(p_curr, 2)
        elif rsi >= 70 or (p_curr > sma200 * 1.20):
            status = "SURACHAT"
            status_label = "Zone de Surachat"
            status_color = "var(--red)"
            rationale = (
                f"RSI tendu ({rsi:.1f}) et extension marquée (+{((p_curr/sma200 - 1)*100):.1f}% vs SMA200). "
                f"Risque de consolidation élevé. Patienter vers {ideal_buy:.2f}€."
            )
            limit_order = ideal_buy
        else:
            status = "ATTENTE_REPLI"
            status_label = "Attente de Repli"
            status_color = "var(--orange)"
            rationale = (
                f"Repli attendu de {abs(gap_pct):.1f}% pour atteindre le support clé "
                f"(SMA50 à {sma50:.2f}€ / Borne basse à {bb_lower:.2f}€)."
            )
            limit_order = ideal_buy

        results.append({
            "ticker": t,
            "current_price": round(p_curr, 2),
            "ideal_buy_price": ideal_buy,
            "gap_to_target_pct": gap_pct,
            "suggested_limit_order": round(limit_order, 2),
            "sma_50": round(sma50, 2),
            "sma_200": round(sma200, 2),
            "bollinger_lower": round(bb_lower, 2),
            "bollinger_upper": round(bb_upper, 2),
            "rsi_14": round(rsi, 1),
            "high_52w": round(hi_52, 2),
            "low_52w": round(lo_52, 2),
            "status": status,
            "status_label": status_label,
            "status_color": status_color,
            "rationale": rationale,
        })

    return results
