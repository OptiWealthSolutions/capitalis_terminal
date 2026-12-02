import numpy as np
import pandas as pd
from pathlib import Path
import sys
import time
import logging

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from src.core import config as settings

logger = logging.getLogger(__name__)

CACHE_DIR = settings.DATA_DIR / "cache"
CACHE_DIR.mkdir(exist_ok=True)


def get_historical_returns(tickers, period="10y", interval="1d"):
    """
    Retourne les log-rendements quotidiens (ln(P_t / P_{t-1})) pour la liste de tickers.

    Utilise les log-returns (et non les rendements discrets pct_change) afin d'être
    cohérent avec les hypothèses log-normales du moteur Monte Carlo et des modèles GARCH.
    """
    # Sanitize tickers for filesystem use — replace / and . that break paths
    def _safe(t: str) -> str:
        return t.replace("/", "-").replace("\\", "-").replace(":", "-")

    sorted_tickers = sorted(_safe(t) for t in tickers)
    ticker_str = "_".join(sorted_tickers)
    # macOS/ext4 filename limit ~255 chars. Hash when too long.
    if len(ticker_str) > 180:
        import hashlib
        digest = hashlib.sha1(ticker_str.encode()).hexdigest()[:12]
        ticker_str = f"{sorted_tickers[0]}_n{len(sorted_tickers)}_{digest}"
    cache_filename = f"logreturns_{ticker_str}_{period}_{interval}.csv"
    cache_path = CACHE_DIR / cache_filename

    if cache_path.exists():
        file_mod_time = cache_path.stat().st_mtime
        if (time.time() - file_mod_time) / 3600 < 24:
            logger.info(f"Lecture des log-rendements depuis le cache : {cache_path}")
            try:
                returns = pd.read_csv(cache_path, index_col='Date', parse_dates=True)
                if not returns.empty and len(returns) >= 20 and all(ticker in returns.columns for ticker in tickers):
                    return returns
                else:
                    logger.debug("Le cache est incomplet ou vide, téléchargement nécessaire.")
            except Exception as e:
                logger.warning(f"Erreur de lecture du cache ({e}), téléchargement nécessaire.")

    # LSE -> yfinance -> local DB, stale series rejected (backend.price_history).
    from backend.price_history import download as download_history

    data = download_history(list(tickers), period=period, interval=interval, total_return=True)
    if data is None or data.empty:
        logger.warning("Aucune donnée de prix fraîche pour %s", tickers)
        return pd.DataFrame()
    prices = data["Close"].copy()

    prices = prices.ffill(limit=5)
    log_rets = np.log(prices / prices.shift(1)).dropna(how="all")

    valid_cols = [c for c in log_rets.columns if log_rets[c].count() >= 20]
    if not valid_cols:
        return pd.DataFrame()

    log_rets = log_rets[valid_cols]

    strict_rets = log_rets.dropna()
    if len(strict_rets) >= 30:
        returns = strict_rets
    else:
        returns = log_rets.bfill().ffill().fillna(0.0)

    if not returns.empty and len(returns) >= 20:
        returns.to_csv(cache_path)

    return returns
