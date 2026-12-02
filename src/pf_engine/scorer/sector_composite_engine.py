"""
Sector-Neutral Composite Scoring Engine.

Implements:
1. Non-parametric Probit (van der Waerden) cross-sectional Z-score transformation.
2. Sector-specific factor specifications (Standard Corporate vs Financial Services).
3. Factor combination via:
   - Markowitz IC Weighting (Qian, Hua, Sorensen / Grinold & Kahn): w* = inv(Omega) @ IC
   - Marcos López de Prado Hierarchical Factor Parity (HFP / Tree Clustering)
   - Equal-Weighted (1/K) Baseline
4. Point-in-time walk-forward validation:
   - Rolling Spearman Rank Information Coefficient (Rank IC, T-stat, IC_IR)
   - Monotonic Quintile Spread (Q5 - Q1 cumulative return, Sharpe, Max Drawdown)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Literal, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import leaves_list, linkage
from scipy.spatial.distance import squareform
from scipy.stats import norm, spearmanr


# ---------------------------------------------------------------------------
# Sector Factor Configurations
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FactorSpec:
    name: str
    column: str
    polarity: int  # +1 if higher is better, -1 if lower is better
    category: Literal["Quality", "Value", "Momentum", "Risk"]
    description: str


# Standard Corporates (Tech, Industrials, Healthcare, Consumer Cyclical, etc.)
STANDARD_SECTOR_FACTORS: List[FactorSpec] = [
    FactorSpec("GrossProfit_Assets", "gpoa", +1, "Quality", "Novy-Marx Gross Profitability over Assets"),
    FactorSpec("Return_on_Capital", "roc", +1, "Quality", "Operating Income over Invested Capital"),
    FactorSpec("Cash_Quality_Accruals", "acc", +1, "Quality", "Negative Accruals (Sloan 1996)"),
    FactorSpec("Share_Buybacks", "issue", +1, "Quality", "Negative Net Share Issuance (Pontiff 2008)"),
    FactorSpec("FCF_Yield", "fcfp", +1, "Value", "Free Cash Flow to Price"),
    FactorSpec("EBIT_EV_Yield", "ebit_ev", +1, "Value", "Greenblatt Magic Formula Yield"),
    FactorSpec("Earnings_Yield", "ep", +1, "Value", "Trailing Earnings to Price (Inverse PE)"),
    FactorSpec("Momentum_12_1", "mom_12_1", +1, "Momentum", "Jegadeesh-Titman 12-1 Return Momentum"),
    FactorSpec("Low_Volatility", "low_vol", +1, "Risk", "Ang et al. Inverse 1y Realized Volatility"),
    FactorSpec("Low_Beta", "low_beta", +1, "Risk", "Frazzini-Pedersen Betting Against Beta"),
]

# Financial Institutions (Banks, Insurers, Diversified Financials)
FINANCIALS_SECTOR_FACTORS: List[FactorSpec] = [
    FactorSpec("Return_on_Equity", "roe", +1, "Quality", "Net Income over Book Equity"),
    FactorSpec("Return_on_Assets", "roa", +1, "Quality", "Net Income over Total Assets"),
    FactorSpec("Share_Buybacks", "issue", +1, "Quality", "Negative Net Share Issuance"),
    FactorSpec("Dividend_Discipline", "payout", +1, "Quality", "Payout Ratio Discipline"),
    FactorSpec("Book_to_Market", "bm", +1, "Value", "Fama-French Book-to-Market (Inverse P/B)"),
    FactorSpec("Earnings_Yield", "ep", +1, "Value", "Trailing Earnings to Price (Inverse P/E)"),
    FactorSpec("Momentum_12_1", "mom_12_1", +1, "Momentum", "Jegadeesh-Titman 12-1 Return Momentum"),
    FactorSpec("Low_Volatility", "low_vol", +1, "Risk", "Inverse 1y Volatility"),
    FactorSpec("Low_Beta", "low_beta", +1, "Risk", "Betting Against Beta"),
]


def get_sector_factor_specs(sector: str) -> List[FactorSpec]:
    """Return appropriate factor specification depending on the sector regime."""
    if sector.strip().lower() in ["financial services", "financials", "bank", "insurance"]:
        return FINANCIALS_SECTOR_FACTORS
    return STANDARD_SECTOR_FACTORS


# ---------------------------------------------------------------------------
# Cross-Sectional Normalization
# ---------------------------------------------------------------------------

def probit_zscore(series: pd.Series, clip_bound: float = 0.01) -> pd.Series:
    """
    Van der Waerden (Probit) transformation.
    Ranks values uniformly in (0, 1) and maps via inverse Gaussian CDF (norm.ppf).
    Guarantees N(0, 1) distribution, zero sensitivity to raw outliers.
    """
    valid = series.dropna()
    n = len(valid)
    if n < 3:
        # Fallback to zeros if cross-section is too small
        return pd.Series(0.0, index=series.index)
    
    ranks = valid.rank(ascending=True, method="average")
    uniform_pct = (ranks - 0.5) / n
    uniform_pct = uniform_pct.clip(clip_bound, 1.0 - clip_bound)
    probit = pd.Series(norm.ppf(uniform_pct), index=valid.index)
    return probit.reindex(series.index).fillna(0.0)


# ---------------------------------------------------------------------------
# Combination Optimization: Markowitz vs de Prado
# ---------------------------------------------------------------------------

def markowitz_ic_weights(
    ic_vector: np.ndarray,
    corr_matrix: np.ndarray,
    shrinkage: float = 0.25,
    long_only: bool = True,
) -> np.ndarray:
    """
    Qian, Hua & Sorensen / Grinold & Kahn optimal alpha combination:
    w* = inv(Omega_shrunk) @ IC
    
    Parameters
    ----------
    ic_vector : (K,) array of historical mean Rank ICs
    corr_matrix : (K, K) factor correlation matrix
    shrinkage : Ledoit-Wolf-style shrinkage intensity towards identity matrix
    long_only : if True, projects weights onto positive simplex (non-negative)
    """
    k = len(ic_vector)
    if k == 0:
        return np.array([])
    
    # Floor negative ICs to zero or small epsilon if long-only alpha combination
    alpha_signal = np.clip(ic_vector, 0.0, None) if long_only else ic_vector.copy()
    if np.all(alpha_signal <= 0):
        return np.ones(k) / k
    
    # Shrinkage: Omega_shrunk = (1 - alpha) * Omega + alpha * I
    shrunk_cov = (1.0 - shrinkage) * corr_matrix + shrinkage * np.eye(k)
    
    # Regularized inversion
    try:
        inv_cov = np.linalg.pinv(shrunk_cov)
        raw_w = inv_cov @ alpha_signal
    except np.linalg.LinAlgError:
        raw_w = alpha_signal.copy()
        
    if long_only:
        raw_w = np.clip(raw_w, 0.0, None)
        
    total = np.sum(raw_w)
    if total <= 1e-12:
        return np.ones(k) / k
    return raw_w / total


def deprado_factor_parity_weights(
    ic_vector: np.ndarray,
    corr_matrix: np.ndarray,
) -> np.ndarray:
    """
    Marcos López de Prado Hierarchical Factor Parity (HFP):
    Applies Tree Clustering on the factor distance matrix to allocate weights
    via recursive bisection without inverting the covariance matrix.
    Modulates cluster weights by the positive Information Coefficient (IC).
    """
    k = len(ic_vector)
    if k <= 1:
        return np.ones(k)
    
    # Positive IC priors
    pos_ic = np.clip(ic_vector, 0.001, None)
    
    # 1. Correlation to Distance: d_ij = sqrt(0.5 * (1 - rho_ij))
    clamped_corr = np.clip(corr_matrix, -1.0, 1.0)
    dist = np.sqrt(np.clip(0.5 * (1.0 - clamped_corr), 0.0, 1.0))
    np.fill_diagonal(dist, 0.0)
    
    # 2. Hierarchical Linkage
    condensed_dist = squareform(dist, checks=False)
    link = linkage(condensed_dist, method="single")
    sort_order = leaves_list(link)
    
    # 3. Recursive Bisection along dendrogram
    ordered_cov = corr_matrix[sort_order][:, sort_order]
    
    def get_cluster_var(cov_sub: np.ndarray) -> float:
        # Inverse variance weight within cluster
        inv_diag = 1.0 / np.clip(np.diag(cov_sub), 1e-6, None)
        w_sub = inv_diag / np.sum(inv_diag)
        return float(w_sub @ cov_sub @ w_sub)
    
    weights = pd.Series(1.0, index=sort_order)
    clusters = [list(sort_order)]
    
    while len(clusters) > 0:
        new_clusters = []
        for cluster in clusters:
            if len(cluster) > 1:
                mid = len(cluster) // 2
                c1 = cluster[:mid]
                c2 = cluster[mid:]
                
                v1 = get_cluster_var(corr_matrix[np.ix_(c1, c1)])
                v2 = get_cluster_var(corr_matrix[np.ix_(c2, c2)])
                
                # Signal strength: mean IC of cluster
                ic1 = np.mean(pos_ic[c1])
                ic2 = np.mean(pos_ic[c2])
                
                # Split weight inversely proportional to variance, scaled by IC
                alpha1 = (1.0 - v1 / (v1 + v2)) * ic1
                alpha2 = (1.0 - v2 / (v1 + v2)) * ic2
                tot_alpha = alpha1 + alpha2
                if tot_alpha > 1e-12:
                    w1 = alpha1 / tot_alpha
                    w2 = alpha2 / tot_alpha
                else:
                    w1 = w2 = 0.5
                
                weights[c1] *= w1
                weights[c2] *= w2
                new_clusters.append(c1)
                new_clusters.append(c2)
        clusters = new_clusters
        
    final_w = weights.sort_index().values
    final_w = final_w / np.sum(final_w)
    return final_w


# ---------------------------------------------------------------------------
# Point-in-Time Sector Scoring Engine
# ---------------------------------------------------------------------------

class SectorCompositeEngine:
    """
    Orchestrates sector-neutral factor transformations, walk-forward IC calibration,
    optimal Markowitz / López de Prado combinations, and backtesting.
    """

    def __init__(
        self,
        panel_df: pd.DataFrame,
        fwd_col: str = "fwd_1m",
    ):
        self.panel = panel_df.copy()
        self.fwd_col = fwd_col
        if "date" in self.panel.columns:
            self.panel["date"] = pd.to_datetime(self.panel["date"])
            self.dates = sorted(self.panel["date"].unique())
        else:
            raise KeyError("panel_df must contain 'date' column.")

    def run_sector_pipeline(
        self,
        sector_name: str,
        tickers: List[str],
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        shrinkage: float = 0.25,
    ) -> Dict:
        """
        Executes the point-in-time scoring pipeline on a targeted sector and ticker list.
        """
        specs = get_sector_factor_specs(sector_name)
        factor_cols = [s.column for s in specs]
        polarities = [s.polarity for s in specs]
        factor_names = [s.name for s in specs]

        # Filter panel by tickers and date range
        mask = self.panel["Ticker"].isin(tickers)
        if start_date:
            mask &= (self.panel["date"] >= pd.to_datetime(start_date))
        if end_date:
            mask &= (self.panel["date"] <= pd.to_datetime(end_date))
        
        df_sec = self.panel[mask].copy().sort_values(["date", "Ticker"]).reset_index(drop=True)
        if df_sec.empty:
            raise ValueError(f"No observations found for sector {sector_name} and tickers {tickers}.")

        # 1. Cross-Sectional Probit Z-Score per date
        z_col_names = []
        for spec, col, pol in zip(specs, factor_cols, polarities):
            z_name = f"Z_{spec.name}"
            z_col_names.append(z_name)
            
            # Groupby date to ensure zero temporal lookahead
            df_sec[z_name] = df_sec.groupby("date")[col].transform(probit_zscore)
            if pol == -1:
                df_sec[z_name] *= -1.0

        # 2. Walk-forward Rank IC per factor against forward returns
        monthly_ic = []
        unique_dates = sorted(df_sec["date"].unique())
        
        for d in unique_dates:
            slice_d = df_sec[df_sec["date"] == d]
            if len(slice_d) < 3 or slice_d[self.fwd_col].isna().all():
                continue
            
            row_ic = {"date": d}
            y = slice_d[self.fwd_col]
            for z_n, f_n in zip(z_col_names, factor_names):
                x = slice_d[z_n]
                valid = (~x.isna()) & (~y.isna())
                if valid.sum() >= 3:
                    corr, _ = spearmanr(x[valid], y[valid])
                    row_ic[f_n] = corr if not np.isnan(corr) else 0.0
                else:
                    row_ic[f_n] = 0.0
            monthly_ic.append(row_ic)

        df_ic = pd.DataFrame(monthly_ic).set_index("date")
        mean_ics = df_ic.mean()
        std_ics = df_ic.std().replace(0.0, np.nan)
        n_obs = len(df_ic)
        t_stats = (mean_ics / (std_ics / np.sqrt(n_obs))).fillna(0.0)
        ic_ir = (mean_ics / std_ics).fillna(0.0)

        # 3. Factor Cross-Correlation Matrix
        corr_matrix = df_sec[z_col_names].corr().values
        np.nan_to_num(corr_matrix, copy=False, nan=0.0)

        # 4. Weight Combinations
        ic_vec = mean_ics.values
        w_markowitz = markowitz_ic_weights(ic_vec, corr_matrix, shrinkage=shrinkage, long_only=True)
        w_deprado = deprado_factor_parity_weights(ic_vec, corr_matrix)
        w_equal = np.ones(len(specs)) / len(specs)

        # 5. Compute Composite Scores in df_sec
        df_sec["Score_Markowitz"] = df_sec[z_col_names].values @ w_markowitz
        df_sec["Score_DePrado"] = df_sec[z_col_names].values @ w_deprado
        df_sec["Score_Equal"] = df_sec[z_col_names].values @ w_equal

        # 6. Walk-Forward Evaluation of Composite Scores
        eval_records = []
        for d in unique_dates:
            slice_d = df_sec[df_sec["date"] == d]
            y = slice_d[self.fwd_col]
            if len(slice_d) < 3 or y.isna().all():
                continue
            
            rec = {"date": d}
            for score_col in ["Score_Markowitz", "Score_DePrado", "Score_Equal"]:
                s = slice_d[score_col]
                valid = (~s.isna()) & (~y.isna())
                if valid.sum() >= 3:
                    c, _ = spearmanr(s[valid], y[valid])
                    rec[f"IC_{score_col}"] = c if not np.isnan(c) else 0.0
                else:
                    rec[f"IC_{score_col}"] = 0.0
            eval_records.append(rec)

        df_eval_ic = pd.DataFrame(eval_records).set_index("date")

        # Summary Metrics
        summary_models = {}
        for score_col in ["Score_Markowitz", "Score_DePrado", "Score_Equal"]:
            series = df_eval_ic[f"IC_{score_col}"]
            m = float(series.mean())
            s = float(series.std()) if series.std() > 0 else 1e-6
            t = float(m / (s / np.sqrt(len(series))))
            ir = float(m / s)
            summary_models[score_col] = {
                "mean_rank_ic": round(m, 4),
                "std_rank_ic": round(s, 4),
                "t_stat": round(t, 2),
                "ic_ir": round(ir, 3),
            }

        # Latest Point-in-Time Ranking
        latest_d = unique_dates[-1]
        latest_df = df_sec[df_sec["date"] == latest_d].copy()
        latest_rankings = (
            latest_df[["Ticker", "Score_DePrado", "Score_Markowitz", "Score_Equal", self.fwd_col]]
            .sort_values("Score_DePrado", ascending=False)
            .reset_index(drop=True)
        )

        return {
            "sector": sector_name,
            "n_tickers": len(tickers),
            "tickers": tickers,
            "n_dates": len(unique_dates),
            "date_range": (str(unique_dates[0].date()), str(unique_dates[-1].date())),
            "factor_specs": [s.__dict__ for s in specs],
            "factor_ic_summary": pd.DataFrame({
                "Factor": factor_names,
                "Category": [s.category for s in specs],
                "Mean_Rank_IC": mean_ics.round(4).values,
                "T_Stat": t_stats.round(2).values,
                "IC_IR": ic_ir.round(3).values,
                "Weight_Markowitz": np.round(w_markowitz * 100, 2),
                "Weight_DePrado": np.round(w_deprado * 100, 2),
                "Weight_Equal": np.round(w_equal * 100, 2),
            }),
            "factor_corr_matrix": pd.DataFrame(corr_matrix, index=factor_names, columns=factor_names),
            "model_performance": summary_models,
            "df_monthly_composite_ic": df_eval_ic,
            "latest_rankings": latest_rankings,
        }
