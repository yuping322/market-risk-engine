"""Single-pass estimation, retaining only recent exposures for portfolio replay."""

from collections import deque
from dataclasses import dataclass, field
import numpy as np
import pandas as pd
from .model import features, snapshot, fit, covariance
from .validation import candidates, evaluate_day, summarize
from .market import axes, observe, regimes, rotation


@dataclass
class Study:
    recent: deque
    daily: pd.DataFrame
    factors: pd.DataFrame
    residuals: pd.DataFrame
    sectors: pd.DataFrame
    calibration: pd.DataFrame
    risk: tuple | None
    issues: list
    returns: pd.DataFrame
    validation: tuple
    coverage: pd.DataFrame = field(default_factory=pd.DataFrame)
    style_history: pd.DataFrame = field(default_factory=pd.DataFrame)
    history_gaps: list = field(default_factory=list)

    boards: pd.DataFrame = field(default_factory=pd.DataFrame)
    gaps: pd.DataFrame = field(default_factory=pd.DataFrame)


def estimate(data, days=180, extended=True):
    from .pulse import measure, finish, GAPS, Ladder, sentiment

    ladder = Ladder()
    gaps = []
    x = features(data, extended)
    dates = x.index.get_level_values(0).unique()
    if days < 1 or len(dates) < days + 252:
        raise ValueError("need 252 warmup sessions plus analysis days")
    recent = deque(maxlen=21)
    market, fac, res, industries, issues, cal = [], {}, {}, [], [], []
    validation = []
    coverage = []
    factors, residuals = pd.DataFrame(), pd.DataFrame()
    prior = None
    risk = None
    ret = x.r.unstack().loc[dates[-days - 1 :]]
    # Only style history gets additional sessions. Keep all model fitting,
    # training and calibration on the requested dates.
    lookback = min(max(days, 256), len(dates) - 252)
    extra, history_gaps = [], []
    for i in range(-lookback, -days):
        prior_day = dates[i - 1]
        raw = x.loc[prior_day]
        try:
            saved = snapshot(prior_day, raw[raw.weight > 0])
            obs, _ = observe(saved, x.loc[dates[i]])
            extra.append({k: v for k, v in obs.items() if k.startswith("spread_")})
        except ValueError as e:
            history_gaps.append({"date": str(dates[i].date()), "reason": str(e)})
            extra.append({})
    for day in dates[-days - 1 :]:
        raw = x.loc[day]
        s = snapshot(day, raw[raw.weight > 0])
        if prior is not None:
            obs, sec = observe(prior, raw)
            # Membership known on the previous session. Compute the mean
            # off-diagonal correlation without an asset-by-asset covariance.
            end = len(market) + 2
            obs["correlation"] = np.nan
            if end >= 20:
                values = ret.iloc[end - 20 : end].reindex(columns=prior.x.index).to_numpy()
                eligible = np.isfinite(values).all(axis=0) & (values.std(axis=0) > 0)
                vals = values[:, eligible]
                count = vals.shape[1]
                if count > 1:
                    z = (vals - vals.mean(axis=0)) / vals.std(axis=0)
                    obs["correlation"] = (z.sum(axis=1).var() - count) / (count * (count - 1))

            obs.update(date=day, model_n=s.meta["model_n"], coverage=s.meta["weight_covered"])
            # A prediction is scored independently of today's cross-sectional fit.
            if len(market) >= 60:
                records = []
                try:
                    predicted = candidates(prior, *risk[:2], factors, residuals) if risk else {}
                    validation.extend(evaluate_day(prior, raw.r, predicted, day, records))
                except (ValueError, np.linalg.LinAlgError) as err:
                    issues.append({"date": str(day.date()), "candidate": str(err)})
                    records = []
                    evaluate_day(prior, raw.r, {}, day, records, "candidate_error")
                coverage.extend(records)
            observed = raw.r.reindex(prior.x.index).notna()
            obs["realized_weight"] = float(prior.x.benchmark[observed].sum())
            obs["calibration_reason"] = "warmup" if len(fac) < 60 else "risk_unavailable"
            try:
                f, u, quality = fit(prior, raw)
                fac[day], res[day] = f, u
                obs.update(quality)
                if risk is not None:
                    F, D, _ = risk
                    # Do not use today's return when forecasting today's risk.
                    w = prior.x.benchmark
                    obs["calibration_reason"] = "incomplete_weight"
                    if w.reindex(u.index).sum() > 0.999999:
                        obs["calibration_reason"] = "included"
                        a = prior.B.T @ w
                        cal.append(
                            dict(
                                date=day,
                                predicted=np.sqrt(a @ F @ a + (w * w) @ D),
                                realized=obs["benchmark"],
                            )
                        )
            except ValueError as e:
                obs["calibration_reason"] = "fit_failed"
                issues.append({"date": str(day.date()), "fit": str(e)})
            if extended:
                measure(day, prior, raw, obs, sec, gaps)
                ladder.update(day, raw, obs)
            industries.append(sec.assign(date=day))
            market.append(obs)
        recent.append(s)
        prior = s
        risk = None
        if len(fac) >= 60 and day in fac:
            try:
                factors = pd.DataFrame(fac).T
                residuals = pd.DataFrame(res).T
                risk = covariance(s, factors, residuals)
            except ValueError as e:
                issues.append({"date": str(day.date()), "risk": str(e)})
    daily = axes(regimes(pd.DataFrame(market).set_index("date")))
    factors = pd.DataFrame(fac).T.reindex(daily.index)
    residuals = pd.DataFrame(res).T.reindex(daily.index)
    history = pd.DataFrame(extra, index=dates[-lookback:-days])
    spreads = daily.filter(regex="^spread_")
    sectors = rotation(pd.concat(industries, ignore_index=True))
    if extended:
        daily, sectors = finish(sentiment(daily), sectors)
    return Study(
        recent,
        daily,
        factors,
        residuals,
        sectors,
        pd.DataFrame(cal),
        risk,
        issues,
        ret,
        summarize(validation),
        pd.DataFrame(coverage),
        pd.concat([history, spreads]) if extra else spreads,
        history_gaps,
        ladder.table(),
        pd.DataFrame(gaps, columns=GAPS),
    )


def styles(study):
    rows = []
    for c in study.daily.columns:
        if not c.startswith("spread_"):
            continue
        key = c[7:]
        raw = study.daily[c]
        if not raw.notna().any():
            continue
        row = dict(style=key)
        for kind, s in [
            ("spread", raw),
            ("within", study.daily.get("within_" + key)),
            ("pure", study.factors.get(key)),
        ]:
            if s is None:
                continue
            for n in [1, 5, 20]:
                row[f"{kind}_{n}"] = s.tail(n).mean() if s.tail(n).count() == n else np.nan
        full = study.style_history.get(c, raw)
        ref = full.rolling(5).mean()
        for n in [60, 252]:
            row[f"valid_{n}"] = int(ref.tail(n).count())
            row[f"percentile_{n}"] = ref.rolling(n).rank(pct=True).iloc[-1]
        row["conflict"] = bool(row.get("pure_5", 0) * row["spread_5"] < 0)
        rows.append(row)
    return pd.DataFrame(rows)
