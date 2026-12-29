"""Single-pass estimation, retaining only recent exposures for portfolio replay."""

from collections import deque
from dataclasses import dataclass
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


def estimate(data, days=180):
    x = features(data)
    dates = x.index.get_level_values(0).unique()
    if days < 1 or len(dates) < days + 252:
        raise ValueError("need 252 warmup sessions plus analysis days")
    recent = deque(maxlen=21)
    market, fac, res, industries, issues, cal = [], {}, {}, [], [], []
    validation = []
    factors, residuals = pd.DataFrame(), pd.DataFrame()
    prior = None
    risk = None
    for day in dates[-days - 1 :]:
        raw = x.loc[day]
        s = snapshot(day, raw[raw.weight > 0])
        if prior is not None:
            obs, sec = observe(prior, raw)
            industries.append(sec.assign(date=day))
            obs.update(date=day, model_n=s.meta["model_n"], coverage=s.meta["weight_covered"])
            observed = raw.r.reindex(prior.x.index).notna()
            obs["realized_weight"] = float(prior.x.benchmark[observed].sum())
            obs["calibration_reason"] = "warmup" if len(fac) < 60 else "risk_unavailable"
            try:
                f, u, quality = fit(prior, raw)
                fac[day], res[day] = f, u
                obs.update(quality)
                if risk is not None:
                    F, D, _ = risk
                    try:
                        predicted = candidates(prior, F, D, factors, residuals)
                        validation.extend(evaluate_day(prior, raw.r, predicted, day))
                    except (ValueError, np.linalg.LinAlgError) as err:
                        issues.append({"date": str(day.date()), "candidate": str(err)})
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
    ret = x.r.unstack().loc[dates[-days - 1 :]]
    return Study(
        recent,
        daily,
        factors,
        residuals,
        rotation(pd.concat(industries, ignore_index=True)),
        pd.DataFrame(cal),
        risk,
        issues,
        ret,
        summarize(validation),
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
        ref = raw.rolling(5).mean()
        for n in [60, 252]:
            row[f"percentile_{n}"] = ref.rolling(n).rank(pct=True).iloc[-1]
        row["conflict"] = bool(row.get("pure_5", 0) * row["spread_5"] < 0)
        rows.append(row)
    return pd.DataFrame(rows)
