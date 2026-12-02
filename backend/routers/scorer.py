"""
Multi-factor equity scorer router.
Endpoints: run scorer, get latest scored assets, update weights.
"""

import sys
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from ..auth.jwt_handler import get_current_user
from ..plan_gate import get_limits, get_plan_for_user

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.pf_engine.scorer.scorer import Scorer
from src.core import config as settings
from ..cache.memory_cache import cache

logger = logging.getLogger(__name__)
router = APIRouter()


class ScorerWeightsRequest(BaseModel):
    weights: dict[str, float] | None = Field(default=None, min_length=1)
    profile: str | None = Field(default=None, description="Weight profile from config.SCORING_PROFILES")

    def model_post_init(self, __context) -> None:
        if self.weights is None:
            if self.profile is not None and self.profile not in settings.SCORING_PROFILES:
                raise ValueError(f"Unknown profile '{self.profile}'.")
            return
        for k, v in self.weights.items():
            if v < 0 or v > 1:
                raise ValueError(f"Weight for '{k}' must be in [0, 1].")
        total = sum(self.weights.values())
        if not (0.99 <= total <= 1.01):
            raise ValueError(f"Weights must sum to 1.0 (got {total:.4f}).")


# ---------------------------------------------------------------------------
# POST /scorer/run
# ---------------------------------------------------------------------------
@router.post("/run")
def run_scorer(req: ScorerWeightsRequest, current_user: dict = Depends(get_current_user)) -> Any:
    """
    Runs the Z-score-based multi-factor scorer on the screened asset universe.
    Reads screened_assets.csv as input. Requires the screener to have run first.
    Pro+ only (requires screener access which free users are limited on).
    """
    plan = get_plan_for_user(current_user["sub"])
    if not get_limits(plan).get("ml_alpha", False) and plan == "free":
        # scorer available from pro — free users can only run 3 screens/day, scorer is pro+
        from fastapi import status
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=f"Scorer requires Pro or higher (current plan: {plan}).",
        )
    screened_path = settings.SCREENED_ASSETS_PATH
    if not screened_path.exists():
        raise HTTPException(
            status_code=404,
            detail="screened_assets.csv not found. Run the screener first via POST /screener/run.",
        )

    try:
        df_screened = pd.read_csv(screened_path)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Failed to read screened assets.")

    if df_screened.empty:
        raise HTTPException(status_code=422, detail="Screened asset list is empty.")

    try:
        scorer = Scorer(df_input=df_screened, custom_weights=req.weights, profile=req.profile)
        df_scored = scorer.ComputeScore()
    except Exception as exc:
        logger.error("Scorer execution error: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Scorer failed: {exc}")

    if df_scored is None or df_scored.empty:
        return {"count": 0, "assets": []}

    # Tri sécurisé insensible à la casse
    sort_col = "Total_Score" if "Total_Score" in df_scored.columns else "TOTAL_SCORE" if "TOTAL_SCORE" in df_scored.columns else None
    if sort_col:
        df_scored = df_scored.sort_values(sort_col, ascending=False).reset_index(drop=True)

    # Sauvegarde sur disque requise pour que le endpoint /latest fonctionne
    try:
        df_scored.to_csv(settings.FINAL_SCORED_PATH, index=False)
    except Exception as exc:
        logger.warning(f"Could not save scored assets: {exc}")

    # Arrondi sécurisé uniquement sur les colonnes numériques pour éviter les TypeError
    numeric_cols = df_scored.select_dtypes(include=['number']).columns
    df_scored[numeric_cols] = df_scored[numeric_cols].round(4)
    df_scored = df_scored.replace([np.inf, -np.inf], np.nan).astype(object).where(df_scored.notna(), None)
    records = df_scored.to_dict(orient="records")
    return {"count": len(records), "assets": records, "profile": req.profile,
            "factor_diagnostics": scorer.factor_diagnostics}


# ---------------------------------------------------------------------------
# POST /scorer/factor-validation
# ---------------------------------------------------------------------------
class FactorValidationRequest(BaseModel):
    tickers: list[str] | None = Field(default=None, max_length=300)
    region: str = Field(default="US", pattern="^(US|Europe|North_America|Developed)$")
    months: int = Field(default=36, ge=12, le=84)


@router.post("/factor-validation")
def factor_validation(req: FactorValidationRequest, current_user: dict = Depends(get_current_user)) -> Any:
    """
    Walk-forward rank IC of factor signals (expected return, style premium, low beta, low idiosyncratic
    vol) against next-month returns, re-estimated monthly with information up to each date only.
    Default test set: US large caps (>= 20 bn USD) from the LSE universe, independent of any screen.
    """
    from src.pf_engine.factor_pricing.exposures import FREQ_BY_REGION, ExposureConfig
    from src.pf_engine.factor_pricing.walkforward import predictive_ic
    from .. import lse_fundamentals, price_history

    tickers = req.tickers
    if not tickers:
        try:
            uni = lse_fundamentals.build_universe()
        except Exception:
            raise HTTPException(status_code=503, detail="Universe unavailable: pass tickers explicitly.")
        us = uni[(uni["country"] == "United States") & (uni["marketCapUSD"] >= 2e10) & (uni["avgDollarVolumeM"] >= 50)
                 & ~uni["symbol"].str.contains(r"\.")]
        tickers = list(us.sort_values("marketCapUSD", ascending=False)["symbol"][:150])
    raw = price_history.download(tickers, period="10y", interval="1d", total_return=True)
    close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw
    if close.empty:
        raise HTTPException(status_code=503, detail="No price history available.")
    res = predictive_ic(close, req.region, months=req.months, cfg=ExposureConfig(freq=FREQ_BY_REGION.get(req.region, "W")))
    res["tickers"] = len(close.columns)
    return res


# ---------------------------------------------------------------------------
# GET /scorer/profiles
# ---------------------------------------------------------------------------
@router.get("/profiles")
def scoring_profiles(current_user: dict = Depends(get_current_user)) -> Any:
    """Weight profiles (priors, never fitted in-sample)."""
    return settings.SCORING_PROFILES


# ---------------------------------------------------------------------------
# GET /scorer/latest
# ---------------------------------------------------------------------------
@router.get("/latest")
def get_latest_scored() -> Any:
    """Returns the last scorer output saved to disk (equity_scored.csv)."""
    path = settings.FINAL_SCORED_PATH
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail="equity_scored.csv not found. Run POST /scorer/run first.",
        )
    try:
        df = pd.read_csv(path)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Failed to read scored assets.")
    return {"count": len(df), "assets": df.to_dict(orient="records")}


# ---------------------------------------------------------------------------
# GET /scorer/weights/default
# ---------------------------------------------------------------------------
@router.get("/weights/default")
def get_default_weights() -> Any:
    """Returns the current default scoring weights from config."""
    return {"weights": settings.SCORING_WEIGHTS}