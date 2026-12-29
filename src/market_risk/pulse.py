"""Additional research observations. Never used by the factor fit or trading logic."""

import numpy as np
import pandas as pd

GAPS = ["date", "symbol", "prior_weight", "reason", "current_pool", "calibration_reason", "extreme"]
BINS = ["le_m5", "m5_m3", "m3_zero", "flat", "zero_3", "3_5", "ge_5"]


def distribution(r):
    r = r.dropna()
    counts = [
        r.le(-0.05),
        r.gt(-0.05) & r.le(-0.03),
        r.gt(-0.03) & r.lt(0),
        r.eq(0),
        r.gt(0) & r.lt(0.03),
        r.ge(0.03) & r.lt(0.05),
        r.ge(0.05),
    ]
    return {
        **{f"bin_{k}": int(v.sum()) for k, v in zip(BINS, counts)},
        **{f"p{k}": r.quantile(k / 100) for k in (5, 10, 25, 75, 90, 95)},
        "advancers": int(r.gt(0).sum()),
        "decliners": int(r.lt(0).sum()),
    }


def price_limits(today):
    valid = (
        today.high.ge(today.close)
        & today.close.gt(0)
        & today.up_limit.gt(0)
        & today.high.le(today.up_limit + 0.0001)
    )
    touched = valid & today.high.ge(today.up_limit - 0.0001)
    sealed = touched & today.close.ge(today.up_limit - 0.0001)
    return valid, touched, sealed


def measure(day, prior, raw, obs, sec, gaps):
    p = prior.x
    t = raw.reindex(p.index)
    missing = t.r.isna()
    for name in p.index[missing]:
        present = name in raw.index
        reason = "absent_row" if not present else "unknown_return"
        if (
            present
            and "trading_status" in t
            and str(t.at[name, "trading_status"]) in ("suspended", "delisted")
        ):
            reason = t.at[name, "trading_status"]
        gaps.append(
            [
                day,
                name,
                p.at[name, "benchmark"],
                reason,
                bool(t.at[name, "weight"] > 0) if present else None,
                obs["calibration_reason"],
                bool(abs(obs["benchmark"]) >= 0.03),
            ]
        )
    for label, values in [
        ("pool", raw.r[raw.weight.gt(0)]),
        ("prior_pool", raw.r.reindex([*p.index, *prior.meta["excluded"]])),
    ]:
        ok = values.dropna()
        obs.update(
            {
                label + "_n": len(values),
                label + "_valid": len(ok),
                label + "_up": int(ok.gt(0).sum()),
                label + "_down": int(ok.lt(0).sum()),
                label + "_flat": int(ok.eq(0).sum()),
                label + "_breadth": ok.gt(0).mean(),
            }
        )
    universe = raw.loc[raw.weight.gt(0)]
    quotes = universe.r.notna()
    classified = quotes & universe.industry.notna()
    obs.update(
        quoted_n=int(quotes.sum()),
        classified_n=int(classified.sum()),
        quote_coverage=quotes.mean(),
        industry_coverage=classified.sum() / quotes.sum() if quotes.any() else np.nan,
        model_coverage=obs["model_n"] / len(universe),
        realization_coverage=obs["n"] / len(p),
        calibration_eligible=obs["calibration_reason"] != "warmup",
        calibration_included=obs["calibration_reason"] == "included",
    )
    t = t.loc[~missing]
    w = p.benchmark.loc[t.index]
    c = w * t.r
    obs.update(
        distribution(t.r),
        missing_n=int(missing.sum()),
        pool_price_n=int((raw.weight.gt(0) & raw.r.notna()).sum()),
        prior_excluded_n=prior.meta["universe"] - len(p),
        industry_up=int(sec.ret.gt(0).sum()),
        industry_n=len(sec),
        divergence=bool(obs["benchmark"] > 0 and obs["breadth"] < 0.5),
        positive_contribution=c.clip(lower=0).sum(),
        negative_contribution=c.clip(upper=0).sum(),
        contribution_mass=w.sum(),
        weighted_observed=c.sum(min_count=1),
    )
    for side, part in [("up", c[c > 0].nlargest(10)), ("down", c[c < 0].nsmallest(10))]:
        other = w.drop(part.index)
        obs.update(
            {
                f"top10_{side}": part.sum(),
                f"top10_{side}_n": len(part),
                f"ex10_{side}_weight": other.sum(),
                f"ex10_{side}": c.loc[other.index].sum() / other.sum() if other.sum() > 0 else np.nan,
            }
        )
    for key in (
        "above_ma20",
        "above_ma60",
        *(f"new_{k}{n}" for k in ("high", "low") for n in (20, 60, 120)),
    ):
        obs[key] = t[key].mean()
        obs[key + "_n"] = t[key].count()
    valid, touched, sealed = price_limits(t)
    obs.update(
        board_valid=int(valid.sum()),
        touched_n=int(touched.sum()) if valid.any() else np.nan,
        sealed_n=int(sealed.sum()) if valid.any() else np.nan,
        broken_n=int((touched & ~sealed).sum()) if valid.any() else np.nan,
        seal_rate=sealed[touched].mean(),
        break_rate=(~sealed[touched]).mean(),
    )
    ok = t.amount.gt(0) & np.isfinite(t.net_mf_amount) & np.isfinite(t.amount)
    net = (t.net_mf_amount * 10000).where(ok)
    amt = (t.amount * 1000).where(ok)
    industry = p.industry.loc[t.index]
    for key, v in {
        "flow_cny": net,
        "matched_cny": amt,
        "flow_positive": net.gt(0).where(ok).astype(float),
        "matched_n": ok.astype(int),
    }.items():
        obs[key] = v.sum(min_count=1)
        sec[key] = sec.industry.map(v.groupby(industry).sum(min_count=1))
    sec["fragile"] = sec.ret.gt(0) & sec.ex_leader.lt(0)
    sec["matched_return"] = sec.industry.map(t.r.where(ok).groupby(industry).mean())
    obs["matched_return"] = t.r.where(ok).mean()
    obs["fragile_industries"] = int(sec.fragile.sum())


def flow_windows(frame):
    frame = frame.copy()
    frame["flow_coverage"] = frame.matched_n / frame.n
    frame["flow_breadth"] = frame.flow_positive / frame.matched_n.replace(0, np.nan)
    for k in (1, 5, 10, 20):
        frame[f"flow_intensity{k}"] = frame.flow_cny.rolling(k).sum() / frame.matched_cny.rolling(
            k
        ).sum().replace(0, np.nan)
        frame[f"flow_min_coverage{k}"] = frame.flow_coverage.rolling(k).min()
    z = frame.flow_cny * frame.matched_return
    frame["price_flow"] = np.select(
        [z.isna() | frame.flow_coverage.lt(0.95), z.eq(0), z.lt(0) & frame.flow_cny.lt(0), z.lt(0)],
        ["未知", "中性", "涨价净流出", "跌价净流入"],
        default="同向",
    )
    return frame


def lifecycle(group):
    g = group.copy()
    ref = g.ret.rolling(5).mean()
    strong = ref.gt(0) & g.breadth.ge(0.6)
    g["phase"] = np.select(
        [
            ref.isna() | g.breadth.isna(),
            strong & ~strong.shift(fill_value=False),
            strong,
            ref.gt(0),
            g.breadth.lt(0.4),
        ],
        ["未知", "启动", "持续", "分化", "回落"],
        default="整理",
    )
    if "share" in g:
        g["share_expansion"] = g.share / g.share.shift().rolling(20).median().replace(0, np.nan)
    return g


def phases(frame, calendar, key):
    x = frame.sort_values([key, "date"]).copy()
    # Do not roll through missing sessions or classification changes.
    ids = x.date.map(dict(zip(calendar, range(len(calendar)))))
    breaks = ids.groupby(x[key]).diff().ne(1)
    if "classification_version" in x:
        breaks |= x.classification_version.ne(x.groupby(key).classification_version.shift())
    pieces = []
    for _, g in x.groupby(breaks.cumsum()):
        pieces.append(lifecycle(flow_windows(g) if "matched_n" in g else g))
    return pd.concat(pieces).reindex(frame.index)


def finish(daily, sectors):
    d = flow_windows(daily)
    s = phases(sectors, d.index, "industry")
    prev = None
    d["top5_retention"] = np.nan
    for day, g in s.groupby("date"):
        top = set(g.sort_values(["rank", "industry"]).industry.head(5))
        names = set(g.industry)
        if prev and prev[0] == names and len(names) >= 5:
            d.loc[day, "top5_retention"] = len(prev[1] & top) / 5
        prev = names, top
    for field in ("seal_rate", "break_rate", "touched_n", "sealed_n"):
        d[field + "_pct60"] = d[field].rolling(60).rank(pct=True)
    d["crowding_pct"] = d.concentration.rolling(60).rank(pct=True)
    d["down_tail"] = (d.bin_le_m5 + d.bin_m5_m3) / d.n
    d["quality_alert"] = np.where(
        d.data_quality.eq("完整") & d.flow_coverage.ge(0.95) & d.board_valid.ge(0.95 * d.n), "完整", "待核"
    )
    d["risk_alert"] = np.select(
        [d.breadth.isna() | d.realized_weight.lt(0.95), d.down_tail.ge(0.3), d.divergence],
        ["未知", "下跌扩散", "上涨背离"],
        default="未触发",
    )
    a = d.risk_alert
    comparable = a.ne("未知") & a.shift().notna() & a.shift().ne("未知")
    d["risk_change"] = np.select(
        [~comparable, a.eq(a.shift()), a.eq("未触发"), a.shift().eq("未触发")],
        ["不可比较", "延续", "解除", "新增"],
        default="变化",
    )
    return d, s


class Ladder:
    """Only confirmed consecutive closes count. First observed streaks are censored."""

    def __init__(self):
        self.last = {}
        self.valid = set()
        self.records = []

    def update(self, day, raw, obs):
        pool = raw.loc[raw.weight.gt(0)]
        valid, touched, sealed = price_limits(pool)
        domain = set(pool.index[valid])
        current = set(pool.index[sealed])
        previous = self.last
        self.last = {
            s: previous[s] + 1 if previous.get(s) else (1 if s in self.valid and s not in previous else 0)
            for s in current
        }
        self.valid = domain
        obs["board_pool_n"] = len(pool)
        obs["board_pool_valid"] = len(domain)
        obs["censored_streaks"] = sum(v == 0 for v in self.last.values()) if domain else np.nan
        obs["board_conflicts"] = np.nan
        reported = set()
        if "board_status" in pool:
            reported = set(pool.index[pool.board_status.isin(["sealed", "broken"])])
            known = valid & pool.board_status.isin(["sealed", "broken", "none"])
            inferred = pd.Series(
                np.select([sealed, touched], ["sealed", "broken"], default="none"), index=pool.index
            )
            obs["board_conflicts"] = (
                int((known & inferred.ne(pool.board_status)).sum()) if known.any() else np.nan
            )
        for k in range(1, 5):
            candidates = {s for s, n in previous.items() if min(n, 4) == k}
            scored = candidates & domain
            obs[f"ladder{k}"] = sum(min(n, 4) == k for n in self.last.values()) if domain else np.nan
            obs[f"eligible{k}"] = len(candidates)
            obs[f"scored{k}"] = len(scored)
            obs[f"promotion{k}"] = len(scored & current) / len(scored) if scored else np.nan
        prior = raw.reindex(sorted(previous))
        obs["yesterday_sealed"] = len(previous)
        obs["board_next_missing"] = int(prior.r.isna().sum())
        obs["board_next_return"] = prior.r.mean()
        obs["board_next_exit"] = len(set(previous) - set(pool.index))
        for symbol in sorted(set(previous) | set(pool.index[touched]) | reported):
            state = (
                "sealed"
                if symbol in current
                else "broken"
                if symbol in pool.index and touched[symbol]
                else "none"
                if symbol in domain
                else "unscored"
            )
            self.records.append(
                [
                    day,
                    symbol,
                    previous.get(symbol),
                    self.last.get(symbol),
                    state,
                    symbol in pool.index,
                    raw.at[symbol, "trading_status"]
                    if symbol in raw.index and "trading_status" in raw
                    else None,
                    raw.at[symbol, "r"] if symbol in raw.index else None,
                    raw.at[symbol, "board_status"]
                    if symbol in raw.index and "board_status" in raw
                    else None,
                ]
            )

    def table(self):
        return pd.DataFrame(
            self.records,
            columns=[
                "date",
                "symbol",
                "previous_streak",
                "streak",
                "price_state",
                "in_pool",
                "trading_status",
                "return",
                "reported",
            ],
        )


def sentiment(d):
    d = d.copy()
    usable = (
        (d.board_pool_valid >= d.board_pool_n * 0.95)
        & (d.board_valid >= d.n * 0.95)
        & d.seal_rate.notna()
        & d.yesterday_sealed.ge(5)
        & d.board_next_missing.eq(0)
    )
    x = (d.sealed_n / d.board_valid.replace(0, np.nan)).where(usable)
    p = x.rolling(60, min_periods=40).rank(pct=True)
    d["sealed_percentile"] = p
    d["sentiment"] = np.select(
        [
            ~usable | p.isna() | p.shift().isna() | d.board_conflicts.gt(0),
            (p <= 0.1) & (d.breadth < 0.3),
            (p.shift() <= 0.2) & (p > 0.2) & (d.board_next_return > 0),
            (p >= 0.9) & (d.seal_rate >= 0.8) & (d.breadth > 0.6),
            (p >= 0.6) & (d.break_rate > 0.4),
            (p.diff() < -0.2) & (d.board_next_return < 0),
            (p.diff() > 0.1) & (d.breadth > 0.5) & (d.board_next_return > 0),
        ],
        ["未知", "冰点", "修复", "高潮", "分歧", "退潮", "升温"],
        default="未知",
    )
    return d
