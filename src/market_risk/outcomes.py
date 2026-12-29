"""Descriptive event studies and strictly trailing forecast comparisons."""

import numpy as np
import pandas as pd

from .validation import block_test

HORIZONS = (1, 5, 10, 20)
MIN_EVENTS = 30
ENVIRONMENT = ("financing_5d", "qvix_300", "pcr_300etf", "if_basis", "gold", "credit_spread", "shibor_1w")


def labels(d, h):
    """All targets start on T+1 and end on T+h, including drawdown from T."""
    panel = np.column_stack([d.benchmark.shift(-i) for i in range(1, h + 1)])
    path = np.cumprod(1 + panel, axis=1)
    peaks = np.maximum.accumulate(np.maximum(path, 1), axis=1)
    return pd.DataFrame(
        dict(
            returns=path[:, -1] - 1,
            realized_rms=np.sqrt((panel**2).mean(axis=1)),
            drawdown=(path / peaks - 1).min(axis=1),
            turnover=d.turnover.rolling(h).mean().shift(-h),
            low_beta=d.low_beta.rolling(h).mean().shift(-h),
        ),
        index=d.index,
    )


def event_stats(signal, future, h, key="returns"):
    change = signal.ne(signal.shift()) & signal.notna() & signal.ne("预热")
    events = []
    for i in np.flatnonzero(change & future[key].notna()):
        if not events or i >= events[-1] + h:
            events.append(i)
    baseline = future.loc[signal.notna() & signal.ne("预热"), key].mean()
    result = {}
    for name in signal.dropna().unique():
        indices = [i for i in events if signal.iloc[i] == name]
        sample = future.iloc[indices]
        target = sample[key]
        count, _, lower, upper, _ = block_test(target.to_numpy(), np.random.default_rng(37))
        result[name] = dict(
            count=count,
            mean=target.mean(),
            median=target.median(),
            p05=target.quantile(0.05),
            p95=target.quantile(0.95),
            lower95=lower,
            upper95=upper,
            baseline=baseline,
            insufficient=count < MIN_EVENTS,
            outcomes=sample.mean().to_dict(),
            failures=[
                dict(date=str(day.date()), value=value)
                for day, value in target[
                    (target > 0) if key == "low_beta" and name == "high" else (target < 0)
                ]
                .tail(5)
                .items()
            ],
            dates=[str(day.date()) for day in target.index],
        )
    return result


def signals(d):
    out = {"state": d.state, "rotation": d.rotation}
    for name, column in [
        ("trend", "trend20"),
        ("volatility", "vol20"),
        ("breadth", "breadth"),
        ("turnover", "turnover"),
        ("concentration", "concentration"),
        ("correlation", "correlation"),
        *((k, k) for k in ENVIRONMENT),
    ]:
        if column in d:
            x = d[column]
            midpoint = x.shift(1).rolling(252, min_periods=30).median()
            out[name] = pd.Series(np.where(x > midpoint, "high", "low"), index=x.index).where(
                x.notna() & midpoint.notna()
            )
    return out


def holdout(d, future, h):
    # Freeze all training labels before the final 60 observations.
    start = min(len(d), max(90, len(d) - 60))
    result = {}
    for name, series in signals(d).items():
        y = future.returns
        train = np.arange(0, max(0, start - h), h)
        valid = series.notna() & series.ne("预热") & y.notna()
        train = train[valid.iloc[train].to_numpy()] if len(train) else train
        base = y.iloc[train].mean()
        rows = []
        for j in range(start, len(d) - h, h):
            if not valid.iloc[j]:
                continue
            subset = train[series.iloc[train].eq(series.iloc[j]).to_numpy(dtype=bool)]
            if len(subset) < 5:
                continue
            forecast = y.iloc[subset].mean()
            rows.append(
                dict(
                    date=str(d.index[j].date()),
                    n_train=len(subset),
                    conditional=forecast,
                    actual=y.iloc[j],
                    baseline=base,
                    error=abs(forecast - y.iloc[j]),
                    baseline_error=abs(base - y.iloc[j]),
                )
            )
        result[name] = dict(
            n=len(rows),
            insufficient=len(rows) < MIN_EVENTS,
            mae=np.mean([r["error"] for r in rows]) if rows else None,
            baseline_mae=np.mean([r["baseline_error"] for r in rows]) if rows else None,
            train_last_realization=str(d.index[train[-1] + h].date()) if len(train) else None,
            tests=rows,
        )
    return result


def windows(d):
    result = {}
    beta = d.low_beta.rolling(5).mean()
    direction = pd.Series(np.where(beta > 0, "low", "high"), index=d.index).where(beta.notna())
    for h in HORIZONS:
        future = labels(d, h)
        states = event_stats(d.state, future, h)
        result[str(h)] = dict(
            current_state=states[d.state.iloc[-1]],
            states=states,
            rotation=event_stats(d.rotation, future, h),
            beta=event_stats(direction, future, h, "low_beta"),
            holdout=holdout(d, future, h),
        )
    return result


def changes(d):
    fields = [
        "dispersion_z",
        "z_low",
        "z_high",
        "smb20",
        "smb_mid",
        "low_beta_z",
        "smb_z",
        "momentum_z",
        "defense_z",
        "reversal_z",
    ]
    result = {}
    for key in ["state", "rotation"]:
        s = d[key]
        mask = s.ne(s.shift()) & s.shift().notna()
        rows = []
        for i in np.flatnonzero(mask):
            rows.append(
                dict(
                    date=str(d.index[i].date()),
                    before=s.iloc[i - 1],
                    after=s.iloc[i],
                    previous=d[fields].iloc[i - 1].to_dict(),
                    current=d[fields].iloc[i].to_dict(),
                )
            )
        result[key] = dict(
            switches=rows,
            frequency=len(rows) / max(1, len(s) - 1),
            duration=int(len(s) - np.flatnonzero(mask)[-1]) if rows else len(s),
        )
    return result


def environment(d, evaluated):
    result = {}
    for col in ENVIRONMENT:
        if col not in d:
            result[col] = dict(n=0, available=False)
            continue
        values = d[col]
        windows = {}
        for h, stats in evaluated.items():
            row = stats["holdout"][col]
            windows[h] = dict(
                n=row["n"],
                with_input_mae=row["mae"],
                without_input_mae=row["baseline_mae"],
                improvement=row["baseline_mae"] - row["mae"] if row["n"] else None,
                insufficient=row["insufficient"],
            )
        result[col] = dict(
            n=values.count(),
            available=values.notna().iloc[-1],
            value=values.iloc[-1],
            last_seen=values.last_valid_index(),
            comparisons=windows,
        )
    return result


def similar_failures(d):
    fields = ["vol20", "breadth", "smb20", "dispersion_z", "trend20", "concentration"]
    result = {}
    for h in HORIZONS:
        historical = d[fields].iloc[:-h]
        standardized = (historical - d[fields].iloc[-1]) / historical.std().replace(0, np.nan)
        distance = standardized.pow(2).sum(axis=1, min_count=len(fields)).pow(0.5)
        future = labels(d, h)
        # Select neighbours before examining the sign of their return.
        nearest = []
        for date in distance.dropna().sort_values(kind="stable").index:
            i = d.index.get_loc(date)
            if all(abs(i - j) >= h for j in nearest):
                nearest.append(i)
            if len(nearest) == 10:
                break
        sample = future.iloc[nearest]
        result[str(h)] = dict(
            n=len(sample),
            mean=sample.returns.mean(),
            failures=[
                dict(date=day, distance=distance.at[day], realized=row.returns, drawdown=row.drawdown)
                for day, row in sample[sample.returns < 0].iterrows()
            ],
        )
    return result


def horizon_risk(study):
    """Ex-ante square-root-of-time benchmark vs non-overlapping complete paths."""
    raw = study.validation[0]
    baseline = raw[raw.model.eq("ewma") & raw.book.eq("benchmark")].set_index("date")
    index = study.daily.index[60:]
    baseline = baseline.reindex(index)
    out = {}
    for h in HORIZONS:
        sample = []
        for j in range(0, len(index) - h + 1, h):
            sigma = baseline.sigma.iloc[j]
            y = baseline.realized.iloc[j : j + h]
            if pd.isna(sigma) or y.isna().any():
                continue
            sample.append(
                dict(
                    date=index[j],
                    end=index[j + h - 1],
                    predicted=sigma * np.sqrt(h),
                    realized=np.sqrt((y * y).sum()),
                    returns=(1 + y).prod() - 1,
                )
            )
        ratios = np.asarray([s["realized"] / s["predicted"] for s in sample])
        out[str(h)] = dict(
            expected=len(index) // h,
            evaluated=len(sample),
            insufficient=len(sample) < MIN_EVENTS,
            rms_ratio=np.sqrt(np.mean(ratios**2)) if len(ratios) else None,
            paths=sample,
        )
    return out
