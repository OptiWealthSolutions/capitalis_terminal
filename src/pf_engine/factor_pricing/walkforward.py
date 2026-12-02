"""
Walk-forward predictive check: do factor-model signals rank next-month returns?

At every month end t (only information up to t: prices, factor returns, premia), exposures are
re-estimated, then each signal is compared with the realized return over (t, t + 1 month] by a
Spearman rank IC. A signal whose mean IC is not distinguishable from zero adds noise to the score.

Caveat: the universe is today's screened list (survivorship bias inflates realized returns of
survivors); the test is about cross-sectional ranking, not about absolute performance.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .exposures import ExposureConfig, estimate_region
from .factors import load_factors

SIGNALS = {
    "exp_return_ann": 1.0,       # model-implied expected return
    "style_premium_ann": 1.0,    # non-market factor premia
    "beta_MKT": -1.0,            # low beta (betting against beta)
    "idio_vol_ann": -1.0,        # low idiosyncratic volatility
}


def predictive_ic(
    prices_usd: pd.DataFrame,
    region: str,
    months: int = 36,
    cfg: ExposureConfig | None = None,
) -> dict:
    cfg = cfg or ExposureConfig()
    fd = load_factors(region)
    month_ends = prices_usd.resample("ME").last().index
    last_factor = fd.index[-1]
    dates = [d for d in month_ends if d <= last_factor][-months - 1:-1]
    monthly_px = prices_usd.resample("ME").last()

    rows = []
    for t in dates:
        res = estimate_region(prices_usd, region, cfg, factors_daily=fd, asof=t)
        if res.table.empty:
            continue
        nxt = monthly_px.index[monthly_px.index > t]
        if len(nxt) == 0:
            continue
        fwd = (monthly_px.loc[nxt[0]] / monthly_px.loc[t] - 1.0).reindex(res.table.index)
        rec = {"date": t.date().isoformat(), "n": int(fwd.notna().sum()), "model": res.model_for_er}
        for sig, sign in SIGNALS.items():
            s = (sign * res.table[sig]).where(fwd.notna())
            ok = s.notna() & fwd.notna()
            rec[sig] = float(s[ok].rank().corr(fwd[ok].rank())) if ok.sum() >= 10 else np.nan
        rows.append(rec)

    frame = pd.DataFrame(rows)
    summary = {}
    for sig in SIGNALS:
        if frame.empty or frame[sig].dropna().empty:
            summary[sig] = None
            continue
        ic = frame[sig].dropna()
        sd = float(ic.std(ddof=1)) if len(ic) > 1 else float("nan")
        summary[sig] = {
            "mean_ic": round(float(ic.mean()), 4),
            "t_stat": round(float(ic.mean() / sd * math.sqrt(len(ic))), 2) if sd and sd > 0 else None,
            "hit_rate": round(float((ic > 0).mean()), 3),
            "months": int(len(ic)),
        }
    return {"region": region, "months_tested": int(len(frame)), "signals": summary,
            "monthly": frame.to_dict(orient="records")}
