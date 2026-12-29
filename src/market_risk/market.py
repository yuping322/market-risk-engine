"""Realized market diagnostics. Every row carries the realization date."""

import numpy as np
import pandas as pd
from .model import STYLES, EXTRAS


def tails(x, y):
    mask = np.isfinite(x) & np.isfinite(y)
    idx = np.flatnonzero(mask)
    n = len(idx) // 10
    if n < 1:
        return np.nan
    o = idx[np.argsort(x[idx])]
    if x[o[n - 1]] == x[o[n]] or x[o[-n - 1]] == x[o[-n]]:
        return np.nan
    return float(y[o[-n:]].mean() - y[o[:n]].mean())


def fractional_spread(x, y):
    """Use a common fractional weight for all dividend names tied at a boundary."""
    good = np.isfinite(x) & np.isfinite(y)
    x, y = x[good], y[good]
    m = len(x) // 10
    if m == 0 or np.ptp(x) == 0:
        return np.nan

    def side(score):
        cutoff = np.partition(score, m - 1)[m - 1]
        below = score < cutoff
        return (y[below].sum() + (m - below.sum()) * y[score == cutoff].mean()) / m

    return float(side(-x) - side(x))


def observe(prev, raw):
    # Use yesterday's membership for realized returns including rebalance dates.
    y = raw.r.reindex(prev.x.index)
    x = prev.x.loc[y.notna()]
    today = raw.loc[x.index]
    y = y.loc[x.index]
    w = x.benchmark / x.benchmark.sum()
    a = today.amount
    groups = x.groupby("industry").indices
    frame = pd.DataFrame(
        {"r": y, "breadth": (y > 0).astype(float), "share": a / a.sum(), "industry": x.industry}
    )
    sector = frame.groupby("industry").agg(
        ret=("r", "mean"), breadth=("breadth", "mean"), share=("share", "sum"), n=("r", "size")
    )
    sector["ex_leader"] = (sector.ret * sector.n - frame.groupby("industry").r.max()) / (
        sector.n - 1
    ).replace(0, np.nan)
    sector["excess"] = sector.ret - y.mean()
    sector["leader_contribution"] = frame.groupby("industry").r.max() / sector.n
    sector["turnover"] = today.turnover.groupby(x.industry).median()
    sector["net_flow"] = today.net_mf_amount.groupby(x.industry).sum(min_count=1)
    sector["flow_n"] = today.net_mf_amount.groupby(x.industry).count()
    for key in ("new_high60", "new_low60"):
        if key in today:
            sector[key] = today[key].groupby(x.industry).mean()
    lim = today.up_limit.notna() & today.down_limit.notna() & today.close.notna()
    flow = today.net_mf_amount
    info = dict(
        shibor_1w=today.shibor_1w.mean(),
        n=len(y),
        prior_n=len(prev.x),
        prior_universe=prev.meta["universe"],
        observed_weight=x.benchmark.sum(),
        dropped_from_pool=int((today.weight == 0).sum()),
        reference_index=raw.market.mean(),
        tracking_gap=(w @ y - raw.market.mean()) if len(y) else np.nan,
        equal=y.mean(),
        benchmark=w @ y if len(y) else np.nan,
        median=y.median(),
        breadth=(y > 0).mean(),
        dispersion=sector.ret.std(),
        vol_cross=y.std(),
        amount=a.sum(min_count=1),
        concentration=a.nlargest(max(1, len(y) // 10)).sum() / a.sum() if a.sum() > 0 else np.nan,
        turnover=today.turnover.median(),
        flow=flow.sum(min_count=1),
        flow_n=flow.count(),
        limit_up=int((today.close[lim] >= today.up_limit[lim] - 0.0001).sum()) if lim.any() else None,
        limit_down=int((today.close[lim] <= today.down_limit[lim] + 0.0001).sum()) if lim.any() else None,
        opened=int(
            (
                (today.high[lim] >= today.up_limit[lim] - 0.0001)
                & (today.close[lim] < today.up_limit[lim] - 0.0001)
            ).sum()
        )
        if today.high[lim].notna().any()
        else None,
        limit_n=int(lim.sum()),
        pb_median=today.pb.median(),
        pe_positive=today.pe_ttm.where(today.pe_ttm > 0).median(),
    )
    for field in [
        "financing",
        "financing_sources",
        "qvix_300",
        "pcr_300etf",
        "if_basis",
        "gold",
        "credit_spread",
    ]:
        if field in today:
            if today[field].nunique() > 1:
                raise ValueError("inconsistent macro " + field)
            info[field] = today[field].mean()
    Y = y.to_numpy()
    for name in STYLES + EXTRAS:
        z = (prev.B if name in STYLES else x).loc[y.index, name].to_numpy(float)
        info["spread_" + name] = fractional_spread(z, Y) if name == "dividend" else tails(z, Y)
        info["count_" + name] = int(np.isfinite(z).sum())
        if name in STYLES:
            inner = np.array([tails(z[g], Y[g]) for g in groups.values() if len(g) >= 10])
            valid = inner[np.isfinite(inner)]
            info["within_" + name] = valid.mean() if len(valid) else np.nan
            info["groups_" + name] = len(valid)
    info["low_beta"] = -info["spread_beta"]
    info["small_minus_big"] = -info["spread_size"]
    return info, sector.reset_index()


def regimes(frame):
    df = frame.copy()
    d = df.dispersion
    z = (d - d.rolling(60, min_periods=30).mean()) / d.rolling(60, min_periods=30).std().replace(0, np.nan)
    smb = df.small_minus_big.rolling(20).sum()
    hist = z.shift(1).rolling(252, min_periods=60)
    low, high = hist.quantile(0.2), hist.quantile(0.8)
    med = smb.shift(1).rolling(252, min_periods=60).median()

    def surprise(series):
        avg = series.rolling(5).mean()
        ref = avg.shift(1).rolling(60)
        return (avg - ref.mean()) / ref.std().replace(0, np.nan)

    beta = surprise(df.low_beta)
    small = surprise(df.small_minus_big)
    rev = surprise(df.spread_reversal)
    trend = surprise(df.spread_momentum)
    defense = surprise(df.spread_defense)
    df["low_beta_z"] = beta
    df["smb_z"] = small
    df["reversal_z"], df["momentum_z"], df["defense_z"] = rev, trend, defense
    df["rotation"] = np.select(
        [
            beta.isna() | small.isna(),
            (rev > 1.5) & (trend < -0.5),
            (beta > 1.5) & (small < -0.5),
            (defense > 1.5) & (trend < -0.5),
            (trend > 1.5) & (defense < -0.5),
            (small > 1.5) & (defense > 0.5),
            (defense < -1) & (small < -1),
        ],
        ["预热", "反转主导", "低 Beta 防御轮转", "防御占优", "趋势占优", "小盘活跃", "全面承压"],
        default="混合",
    )
    df["dispersion_z"] = z
    df["smb20"] = smb
    df["smb_mid"] = med
    df["z_low"], df["z_high"] = low, high
    df["state"] = np.select(
        [
            z.isna() | low.isna() | med.isna() | smb.isna(),
            (z <= low) & (smb > med),
            (z >= high) & (smb < med * 0.5),
            (z >= high * 0.7) & (smb < med),
        ],
        ["预热", "抱团上行", "轮动投机", "防御"],
        default="平静",
    )
    df["duration"] = df.groupby(df.state.ne(df.state.shift()).cumsum()).cumcount() + 1
    df["vol20"] = df.benchmark.rolling(20).std()
    df["trend20"] = np.expm1(np.log1p(df.benchmark).rolling(20).sum())
    if "financing" in df and "financing_sources" in df:
        base = df.financing.shift(5)
        df["financing_5d"] = (df.financing / base - 1).where(
            df.financing_sources == df.financing_sources.shift(5)
        )
    return df


def history(df):
    state = df.state
    fwd = np.expm1(np.log1p(df.benchmark).rolling(5).sum().shift(-5))
    valid = state != "预热"
    transitions = pd.crosstab(
        state.shift()[valid & valid.shift(fill_value=False)], state[valid], normalize="index"
    )
    episodes = valid & state.ne(state.shift()) & fwd.notna()
    # Non-overlapping event windows across all states.
    keep = []
    for i in np.flatnonzero(episodes):
        if not keep or i >= keep[-1] + 5:
            keep.append(i)
    events = pd.DataFrame({"state": state.iloc[keep], "next5": fwd.iloc[keep]})
    stats = events.groupby("state").next5.agg(["count", "mean", "median", "min", "max"])
    # Standardize with historical statistics, avoid the latest unfinished labels.
    cols = ["vol20", "breadth", "smb20", "dispersion_z", "trend20", "concentration"]
    a = df[cols].iloc[:-5]
    dist = (
        ((a - df[cols].iloc[-1]) / a.std().replace(0, np.nan))
        .pow(2)
        .sum(axis=1, min_count=len(cols))
        .pow(0.5)
    )
    near = []
    for date, v in dist.dropna().sort_values().items():
        if all(abs((date - pd.Timestamp(r["date"])).days) > 8 for r in near):
            near.append({"date": str(date.date()), "distance": v, "next5": fwd[date]})
        if len(near) == 5:
            break
    holdout = []
    # Fixed trailing holdout, non-overlapping five-session windows.
    for j in range(max(90, len(df) - 60), len(df) - 5, 5):
        past = fwd.iloc[: j - 4]
        mask = state.iloc[: j - 4] == state.iloc[j]
        if state.iloc[j] == "预热" or mask.sum() < 5:
            continue
        holdout.append(
            {
                "day": str(df.index[j].date()),
                "state": state.iloc[j],
                "conditional": past[mask].mean(),
                "baseline": past.mean(),
                "realized": fwd.iloc[j],
            }
        )
    windows = {}
    for n in (1, 5, 10, 20):
        future = np.expm1(np.log1p(df.benchmark).rolling(n).sum().shift(-n))
        indices = []
        for j in np.flatnonzero(valid & state.ne(state.shift()) & future.notna()):
            if not indices or j >= indices[-1] + n:
                indices.append(j)
        observed = future.iloc[indices]
        windows[str(n)] = (
            observed.groupby(state.iloc[indices])
            .agg(["count", "mean", "median", "min", "max"])
            .to_dict("index")
        )
    return {
        "forward_windows": windows,
        "walk_forward": holdout,
        "state": state.iloc[-1],
        "duration": int(df.duration.iloc[-1]),
        "transitions": transitions.to_dict("index"),
        "events": stats.to_dict("index"),
        "unconditional_next5": fwd[valid].mean(),
        "similar_sessions": near,
        "scope": "descriptive_only",
    }


def rotation(days):
    x = days.sort_values(["industry", "date"]).copy()
    g = x.groupby("industry")
    x["rank"] = x.groupby("date").ret.rank(ascending=False, method="min")
    x["rank_change5"] = g["rank"].shift(5) - x["rank"]
    x["share_change5"] = x.share - g.share.shift(5)
    x["turnover_percentile60"] = g.turnover.transform(lambda v: v.rolling(60).rank(pct=True))
    x["breadth5"] = g.breadth.transform(lambda v: v.rolling(5).mean())
    x["positive_days5"] = g.ret.transform(lambda v: (v > 0).rolling(5).sum())
    for k in (5, 20):
        x[f"ret{k}"] = g.ret.transform(lambda a: np.expm1(np.log1p(a).rolling(k).sum()))
    return x.sort_values(["date", "rank"])


def themes(members, observations):
    # membership.csv is a daily PIT list, never a static backfill.
    if members.duplicated(["date", "symbol", "theme"]).any():
        raise ValueError("duplicate theme")
    members = members.copy()
    members["date"] = pd.to_datetime(members.date)
    if (
        members[["date", "symbol", "theme"]].isna().any().any()
        or members.duplicated(["date", "symbol", "theme"]).any()
    ):
        raise ValueError("invalid theme key")
    if "known_at" in members:
        from .context import clock

        cutoff = members.date.dt.tz_localize("Asia/Shanghai") + pd.Timedelta(hours=20)
        if members.known_at.map(clock).gt(cutoff).any():
            raise ValueError("late theme membership")
    members["date"] = members.date.map(dict(zip(observations.index[:-1], observations.index[1:])))
    parts = []
    for day, x in members.dropna(subset=["date"]).groupby("date"):
        x = x.join(observations.loc[day].rename("r"), on="symbol")
        x["overlap"] = x.duplicated("symbol", keep=False)
        x["up"] = (x.r > 0).astype(float).where(x.r.notna())
        parts.append(
            x.groupby("theme")
            .agg(
                ret=("r", "mean"),
                breadth=("up", "mean"),
                members=("symbol", "size"),
                n=("r", "count"),
                overlap=("overlap", "sum"),
                best=("r", "max"),
            )
            .assign(date=day)
            .reset_index()
        )
    if not parts:
        raise ValueError("no dated theme coverage")
    out = pd.concat(parts, ignore_index=True)
    out["ex_leader"] = (out.ret * out.n - out.best) / (out.n - 1).where(out.n > 1)
    out["unique_day_members"] = out.date.map(members.groupby("date").symbol.nunique())
    out["gross_day_members"] = out.groupby("date").members.transform("sum")
    out["unknown"] = out.members - out.n
    out["overlap_rate"] = out.overlap / out.members
    return out


def indicators(study):
    """Six observations with trailing dispersion, not a portfolio control signal."""
    d = study.daily
    # Mean of all off-diagonal sample correlations, without a dense N-by-N matrix.
    r = study.returns.reindex(columns=study.recent[-1].x.index).tail(40)
    values = []
    for end in range(20, len(r) + 1):
        w = r.iloc[end - 20 : end].dropna(axis=1)
        w = w.loc[:, w.std() > 0]
        n = w.shape[1]
        z = (w - w.mean()) / w.std()
        values.append((z.sum(axis=1).var() - n) / (n * (n - 1)) if n > 1 else np.nan)
    series = {
        "trend_strength": d.trend20,
        "volatility": d.vol20,
        "breadth": d.breadth,
        "liquidity": d.turnover,
        "crowding": d.concentration,
        "correlation": d.get("correlation", pd.Series(values, dtype=float)),
    }
    measures = {}
    for key, v in series.items():
        sample = v.tail(20)
        if len(sample) and sample.count() >= 2 and pd.notna(sample.iloc[-1]):
            measures[key] = {
                "value": float(sample.iloc[-1]),
                "uncertainty": float(sample.std()),
                "sample_size": int(sample.count()),
            }
    return measures


def price_axes(frame):
    """Price-only indicators shared by partial and complete reports."""
    x = frame.copy()
    r, breadth = x.benchmark, x.breadth
    x["direction"] = np.select([r.isna(), r < 0, r > 0], ["未知", "下跌", "上涨"], default="持平")
    x["pressure"] = np.select(
        [
            (r <= -0.03) | (breadth < 0.1),
            (r <= -0.02) | (breadth < 0.3) | (x.vol20 > 0.02),
            r.isna() | breadth.isna() | x.vol20.isna(),
        ],
        ["显著承压", "承压", "未知"],
        default="未触发",
    )
    return x


def axes(frame):
    """Retain historical state and event definitions."""
    x = price_axes(frame)
    x["structure"] = x.state.replace(
        {
            "平静": "常规分化",
            "抱团上行": "低分化、小盘相对偏强",
            "轮动投机": "高分化、小盘相对偏弱",
            "防御": "分化偏高、小盘相对偏弱",
        }
    )
    ref = x.turnover.shift(1).rolling(20).median()
    x["turnover_relative"] = x.turnover / ref.where(ref > 0)
    ratio = x.turnover_relative
    x["liquidity"] = np.select(
        [ratio.isna(), ratio < 0.7, ratio > 1.3], ["未知", "缩量", "放量"], default="常态"
    )
    x["data_quality"] = np.where(
        (x.coverage >= 0.97)
        & (x.realized_weight >= 0.999999)
        & x.flow_n.gt(0)
        & x.limit_n.gt(0)
        & ratio.notna()
        & x.rotation.ne("预热")
        & x.state.ne("预热")
        & x.pressure.ne("未知"),
        "完整",
        "需核对",
    )
    return x
