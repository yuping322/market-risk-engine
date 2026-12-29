"""Read-only review of holdings and returns under the ETF statement convention."""

import numpy as np
import pandas as pd
from .books import carino


def optional(frame, key):
    x = pd.to_numeric(frame.get(key, pd.Series(0.0, index=frame.index)), errors="raise")
    if x.isna().any() or not np.isfinite(x).all():
        raise ValueError(f"invalid {key}")
    return x


def security_bridge(h, t, calendar):
    keys = ["trade_date", "security_code"]
    closing = h.assign(share_adjustment=optional(h, "share_adjustment")).set_index(keys)[
        ["shares", "market_value", "share_adjustment"]
    ]
    opening = closing[["shares", "market_value"]].reset_index()
    opening["trade_date"] = opening.trade_date.map(pd.Series(calendar, index=calendar).shift(-1))
    opening = opening.dropna().set_index(keys).add_prefix("opening_")
    sign = t.side.map({"buy": 1, "sell": -1})
    fills = (
        t.assign(traded_shares=sign * t.filled_shares, trade_flow=-sign * t.filled_notional)
        .groupby(keys)[["traded_shares", "trade_flow"]]
        .sum()
    )
    frame = pd.concat([opening, closing, fills], axis=1).fillna(0).sort_index()
    frame["share_gap"] = frame.shares - frame.opening_shares - frame.traded_shares - frame.share_adjustment
    frame["marked_pnl"] = frame.market_value - frame.opening_market_value + frame.trade_flow
    return frame


def linked_periods(effects, nav, benchmark, start, end, *, active=False, absolute=False):
    daily = effects.div(nav.loc[effects.index], axis=0)
    if not active:
        daily["benchmark_offset"] = -benchmark
    dates = daily.loc[start:end].index
    if dates.empty:
        raise ValueError("empty attribution period")

    def link(idx):
        days = [
            dict(
                portfolio=daily.loc[d].sum() + benchmark.loc[d],
                benchmark=benchmark.loc[d],
                effects=daily.loc[d].to_dict(),
            )
            for d in idx
        ]
        summary = carino(days)
        if absolute:
            summary.pop("active")
            summary.pop("benchmark")
            summary["effects"].pop("benchmark_offset", None)
            summary["basis"] = "absolute_net"
        return dict(first=str(idx[0].date()), last=str(idx[-1].date()), **summary)

    result = {"interval": link(dates)}
    for period in ("M", "Q", "Y"):
        result[period] = {str(k): link(idx) for k, idx in dates.groupby(dates.to_period(period)).items()}
    return result


def factor_bridge(panel, securities, effects, nav, benchmark, start, end):
    """Re-estimate yesterday's exposures on demand. No retention limit or forward filling."""
    from .model import features, snapshot, fit
    from .books import attribute

    dates = effects.loc[start:end].index
    data = pd.read_parquet(panel)
    data["date"] = pd.to_datetime(data.date)
    data = data[data.date <= dates[-1]]
    if "known_at" in data:
        if not data.known_at.astype(str).str.contains(r"(?:Z|[+-]\d\d:?\d\d)$").all():
            raise ValueError("explicit knowledge timezone required")
        known = pd.to_datetime(data.known_at, utc=True, errors="raise", format="mixed")
        cut = data.date.dt.tz_localize("Asia/Shanghai") + pd.Timedelta(hours=20)
        if (known.isna() | (known > cut)).any():
            raise ValueError("late observation")
    x = features(data)
    calendar = x.index.get_level_values(0).unique()
    if not calendar[calendar >= dates[0]].equals(dates) or len(calendar) - len(dates) < 252:
        raise ValueError("require 252 warmup dates and complete ledger calendar")
    if dates[0] != nav.index[0] and calendar[-len(dates) - 1] != nav.index[nav.index.get_loc(dates[0]) - 1]:
        raise ValueError("missing prior ledger day")
    values = securities.opening_market_value
    opening = values[values.ne(0)].unstack(fill_value=0.0)
    records = {}
    for yesterday, day in zip(calendar[-len(dates) - 1 :], dates):
        raw = x.loc[yesterday]
        prior = snapshot(yesterday, raw[raw.weight > 0])
        w = pd.Series(0.0, index=prior.x.index)
        if day in opening.index:
            equity = opening.loc[day]
            equity = equity[equity.ne(0)]
            if equity.isna().any() or len(equity.index.difference(w.index)):
                raise ValueError(f"{day.date()} uncovered opening holding")
            w.loc[equity.index] = equity / nav[day]
        today = x.loc[day]
        f, u, _ = fit(prior, today)
        attribution = attribute(prior, w, today.r, f, u)
        records[day] = {k: v * nav[day] for k, v in attribution["effects"].items()}
        # The model benchmark may differ from the statement. Keep that basis explicit.
        records[day]["benchmark_basis"] = (attribution["benchmark"] - benchmark[day]) * nav[day]
        records[day]["execution_and_valuation_gap"] = (
            effects.loc[day, "valuation_and_trading_before_cost"] - attribution["portfolio"] * nav[day]
        )
    return (
        effects.loc[dates]
        .drop(columns="valuation_and_trading_before_cost")
        .join(pd.DataFrame.from_dict(records, orient="index").fillna(0.0))
    )
