"""Frozen candidate risk models and held-out diagnostics. No auto-promotion."""

import numpy as np
import pandas as pd
from quant_core.risk.covariance import newey_west_adjust, eigenfactor_adjust, project_psd


def structural(s, u, D):
    # Ridge regression of log specific variance on the latest common exposures.
    u = u.reindex(columns=s.x.index).tail(126)
    y = u.var()
    ok = (u.count() >= 30) & (y > 0)
    if ok.sum() < 20:
        return None
    X = s.B.loc[ok].to_numpy()
    prior = np.eye(X.shape[1]) * 10
    prior[s.B.columns.get_loc("country"), s.B.columns.get_loc("country")] = 0
    coef = np.linalg.solve(X.T @ X + prior, X.T @ np.log(y[ok].to_numpy()))
    pred = np.exp(np.clip(s.B.to_numpy() @ coef, -22, 1))
    ratio = 0.8 * (u.count() / 126).to_numpy()
    return ratio * y.fillna(D).to_numpy() + (1 - ratio) * pred


def candidates(s, F, D, f, u):
    v = f.reindex(columns=F.columns).tail(252).dropna()
    result = {"ewma": (F.to_numpy(), D.to_numpy()), "sample": (v.cov().to_numpy(), D.to_numpy())}
    nw = newey_west_adjust(v, F, max_lags=3)
    result["newey_west"] = (project_psd(nw.to_numpy()), D.to_numpy())
    adj = eigenfactor_adjust(
        F, n_periods=len(v), rng=np.random.default_rng(29), n_simulations=12, scale=1.1
    )
    result["eigen"] = (project_psd(adj.to_numpy()), D.to_numpy())
    scale = float(np.clip(v.country.tail(20).var() / max(v.country.var(), 1e-12), 0.5, 2))
    result["volatility"] = (F.to_numpy() * scale, D.to_numpy() * scale)
    structural_d = structural(s, u, D)
    if structural_d is not None:
        result["structural"] = (F.to_numpy(), structural_d)
    return result


def test_books(prev):
    b = prev.x.benchmark
    size = prev.B["size"]
    groups = {
        "benchmark": b,
        "equal": np.ones(len(b)),
        "concentrated": b.rank(method="first", ascending=False) <= 10,
        "small": size <= size.quantile(0.2),
        "large": size >= size.quantile(0.8),
        "low_beta": prev.B.beta <= prev.B.beta.quantile(0.2),
    }
    for k, group in prev.x.groupby("industry"):
        if len(group) >= 15:
            groups["sector_" + str(k)] = prev.x.industry == k
    return groups


def evaluate_day(prev, actual, models, day, coverage=None, unavailable="no_forecast"):
    groups = test_books(prev)
    b = prev.x.benchmark
    W = np.array(list(groups.values()), float)
    W /= W.sum(axis=1, keepdims=True)
    y = actual.reindex(b.index).to_numpy()
    missing = W @ (~np.isfinite(y)).astype(float)
    valid = missing < 1e-10
    if coverage is not None:
        for i, name in enumerate(groups):
            reason = unavailable if not models else ("missing_returns" if not valid[i] else "ok")
            coverage.append(dict(date=day, book=name, missing_weight=missing[i], reason=reason))
    if not models:
        return []
    A = W @ prev.B.to_numpy()
    y = W @ np.nan_to_num(y)
    rows = []
    for key, (C, d) in models.items():
        var = ((A @ C) * A).sum(axis=1) + W**2 @ d
        if not np.isfinite(var).all() or np.min(var) <= 0:
            raise ValueError("invalid candidate")
        for i, name in enumerate(groups):
            if valid[i]:
                rows.append([day, name, key, float(np.sqrt(var[i])), float(y[i])])
    return rows


def summarize(rows):
    raw = pd.DataFrame(rows, columns=["date", "book", "model", "sigma", "realized"])
    fields = ["book", "model", "n", "rms", "tail2", "qlike", "first", "last"]
    if raw.empty:
        return raw, pd.DataFrame(columns=fields)
    z = raw.realized / raw.sigma
    raw["z2"] = z * z
    raw["tail2"] = z.abs() > 2
    raw["qlike"] = np.log(raw.sigma**2) + raw.z2
    result = (
        raw.groupby(["book", "model"])
        .agg(
            n=("date", "size"),
            rms=("z2", "mean"),
            tail2=("tail2", "mean"),
            qlike=("qlike", "mean"),
            first=("date", "min"),
            last=("date", "max"),
        )
        .reset_index()
    )
    result["rms"] = np.sqrt(result.rms)
    return raw, result[fields]


def block_test(x, rng):
    """Circular five-session blocks; centered null for a two-sided test."""
    n = len(x)
    if n < 30:
        return [n, None, None, None, None]
    starts = rng.integers(0, n, (999, (n + 4) // 5))
    ids = ((starts[:, :, None] + np.arange(5)) % n).reshape(999, -1)[:, :n]
    means = x[ids].mean(axis=1)
    mean = x.mean()
    p = (1 + np.sum(np.abs(means - mean) >= abs(mean))) / 1000
    return [n, mean, *np.quantile(means, [0.025, 0.975]), p]


def evidence(study):
    rng = np.random.default_rng(409)
    data = {
        **{k: study.daily[k] for k in study.daily if k.startswith("spread_")},
        **{"pure_" + k: study.factors[k] for k in study.factors if not k.startswith("sw_")},
    }
    rows = [[k, *block_test(s.dropna().to_numpy(), rng)] for k, s in data.items()]
    result = pd.DataFrame(rows, columns=["series", "n", "mean", "lower95", "upper95", "p"])
    p = result.p.dropna().sort_values()
    if len(p):
        adjusted = np.minimum.accumulate((p.to_numpy() * len(p) / np.arange(1, len(p) + 1))[::-1])[::-1]
        result.loc[p.index, "q_bh"] = np.minimum(adjusted, 1.0)
    else:
        result["q_bh"] = np.nan
    return result


CANDIDATES = ("ewma", "sample", "newey_west", "eigen", "volatility", "structural")


def calibration(study):
    """Keep missing observations in the coverage denominator, never as zero returns."""
    raw = study.validation[0]
    cov = study.coverage
    coverage, paired, tails = {}, [], {}
    result = dict(
        coverage=coverage,
        paired=paired,
        tails=tails,
        champion="ewma",
        holdout_sessions=60,
        auto_promote=False,
    )
    if cov.empty:
        return result
    split = study.daily.index[-min(60, len(study.daily))]
    for book, group in cov.groupby("book"):
        rows = raw[raw.book.eq(book)]
        n = len(group)
        evaluated = int(group.reason.eq("ok").sum())
        coverage[book] = dict(
            expected=n,
            evaluated=evaluated,
            excluded=n - evaluated,
            reasons=group.reason.value_counts().to_dict(),
            max_missing_weight=group.missing_weight.max(),
            excluded_sessions=group.loc[
                group.reason.ne("ok"), ["date", "reason", "missing_weight"]
            ].to_dict("records"),
            by_model=rows.model.value_counts().reindex(CANDIDATES, fill_value=0).to_dict(),
        )
        if rows.empty:
            continue
        q = rows.pivot(index="date", columns="model", values="qlike").reindex(columns=CANDIDATES)
        shared = q.dropna()
        coverage[book]["joint_n"] = len(shared)
        z = rows.pivot(index="date", columns="model", values="z2").reindex(shared.index)
        for model in CANDIDATES:
            v = rows[rows.model.eq(model)]
            if len(v):
                z_abs = (v.realized / v.sigma).abs()
                tails.setdefault(book, {})[model] = dict(
                    q95=z_abs.quantile(0.95),
                    q99=z_abs.quantile(0.99),
                    worst_date=v.loc[z_abs.idxmax(), "date"],
                    max_abs_z=z_abs.max(),
                )
            if model == "ewma":
                continue
            # Same set of dates for all six models, also within each phase.
            for stage, frame in [
                ("full", shared),
                ("earlier", shared.loc[shared.index < split]),
                ("holdout", shared.loc[shared.index >= split]),
            ]:
                delta = frame[model] - frame.ewma
                _, _, low, high, p = block_test(delta.to_numpy(), np.random.default_rng(29))
                scores = z.loc[frame.index, model] if len(frame) else pd.Series(dtype=float)
                paired.append(
                    dict(
                        book=book,
                        model=model,
                        stage=stage,
                        n=len(frame),
                        delta_qlike=delta.mean(),
                        lower95=low,
                        upper95=high,
                        p=p,
                        rms=np.sqrt(scores.mean()),
                        tail2=(scores > 4).mean(),
                        insufficient=len(frame) < 30,
                    )
                )
    p = pd.Series([r["p"] for r in paired], dtype=float).dropna().sort_values()
    if len(p):
        q_bh = np.minimum.accumulate((p.to_numpy() * len(p) / np.arange(1, len(p) + 1))[::-1])[::-1]
        for i, q in zip(p.index, q_bh):
            paired[i]["q_bh"] = min(1.0, q)
    return result


def diagnostics(daily, pairs):
    """Keep unmatched days, report matched-day EWMA vs trailing volatility separately."""
    audit = daily[["benchmark", "realized_weight", "calibration_reason"]].copy()
    audit["missing_weight"] = (1 - audit.realized_weight).clip(lower=0)
    audit["extreme"] = audit.benchmark.abs() >= 0.03
    audit["trailing20"] = audit.benchmark.shift(1).rolling(20).std()
    books = ["benchmark", "small", "low_beta"]
    selected = pairs.loc[pairs.model.eq("ewma") & pairs.book.isin(books)]
    joined = selected.pivot(index="date", columns="book", values=["sigma", "realized"])
    joined = joined.reindex(
        index=audit.index, columns=pd.MultiIndex.from_product([["sigma", "realized"], books])
    )
    joined.columns = ["_".join(t) for t in joined.columns]
    audit = audit.join(joined)
    match = (
        audit[joined.columns].notna().all(axis=1)
        & audit.trailing20.gt(0)
        & audit.calibration_reason.eq("included")
    )
    audit["common_day"] = match
    audit.index.name = "date"
    metrics = {}
    for k in [*books, "trailing20"]:
        forecast = audit["sigma_" + k] if k in books else audit.trailing20
        actual = audit["realized_" + k] if k in books else audit.realized_benchmark
        z2 = (actual[match] / forecast[match]) ** 2
        metrics[k] = dict(
            n=len(z2),
            rms=float(np.sqrt(z2.mean())),
            qlike=float((np.log(forecast[match] ** 2) + z2).mean()),
        )
    return audit, dict(
        sessions=len(audit),
        reasons=audit.calibration_reason.value_counts().to_dict(),
        extreme_days=int(audit.extreme.sum()),
        extreme_included=int((audit.extreme & audit.calibration_reason.eq("included")).sum()),
        common_day_scores=metrics,
    )
