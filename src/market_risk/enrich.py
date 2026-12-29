"""Local historical event series. All public-date series are strictly lagged."""

import numpy as np
import pandas as pd


def dividends(path, dates, prices):
    # Require an actual historical file. "No file" does not mean zero dividends.
    if not path.is_file():
        return pd.Series(np.nan, index=dates)
    payouts = pd.read_parquet(path, columns=["ex_date", "cash_div_tax"]).dropna()
    if payouts.empty:
        return pd.Series(np.nan, index=dates)
    # No event identifier is available. Reject colliding records instead of
    # counting both an original distribution and its correction.
    ex = pd.to_datetime(payouts.ex_date.astype(str), format="mixed")
    if (
        ex.duplicated().any()
        or not np.isfinite(payouts.cash_div_tax).all()
        or payouts.cash_div_tax.lt(0).any()
    ):
        raise ValueError("invalid or ambiguous dividend")
    daily = payouts.groupby(ex).cash_div_tax.sum()
    axis = daily.index.union(dates).sort_values()
    sums = daily.reindex(axis, fill_value=0.0).rolling("365D", closed="left").sum().reindex(dates)
    return sums.where(dates > daily.index.min()) / prices.where(prices > 0)


def macro(panel, root, dates):
    p = root / "tushare/margin/all.parquet"
    if p.exists():
        rows = pd.read_parquet(p)
        # Archive lacks exchange labels. Keep venue count with the observed aggregate.
        g = rows.groupby(pd.to_datetime(rows.trade_date)).rzye
        for name, series in [("financing", g.sum(min_count=1)), ("financing_sources", g.count())]:
            panel[name] = panel.date.map(series.reindex(dates).shift())
    p = root / "cross_asset/cross_asset.parquet"
    if p.exists():
        daily = pd.read_parquet(p).set_index("trade_date").reindex(dates).shift()
        for name in ["qvix_300", "pcr_300etf", "if_basis"]:
            if name in daily:
                panel[name] = panel.date.map(daily[name])
    return panel
