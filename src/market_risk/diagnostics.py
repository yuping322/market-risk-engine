"""Optional read-only diagnostics for one market run. No holdings needed."""

import numpy as np
import pandas as pd
from quant_core.risk import historical_cvar, historical_var, stress_pnl, risk_contribution
from quant_core.risk.covariance import eigenfactor_adjust

from .model import STYLES, EXTRAS
from .outcomes import changes, windows, HORIZONS, environment, horizon_risk, similar_failures
from .validation import calibration


def _json(v):
    if isinstance(v, dict):
        return {str(k): _json(x) for k, x in v.items()}
    if isinstance(v, (tuple, list)):
        return [_json(x) for x in v]
    if isinstance(v, pd.Timestamp):
        return str(v.date())
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float) and not np.isfinite(v):
        return None
    return v


def style_case(study, key, sign=1):
    prev = study.recent[-2]
    d = study.daily
    raw = d["spread_" + key] * sign
    ref = study.style_history.get("spread_" + key, d["spread_" + key]) * sign
    avg = ref.rolling(5).mean()
    n = d["count_" + key].iloc[-1]
    row = dict(
        direction="low_minus_high" if sign < 0 else "high_minus_low",
        n=n,
        universe=prev.meta["universe"],
        model_n=len(prev.x),
        weight=d.observed_weight.iloc[-1],
        exposure_date=prev.day,
        realized_date=d.index[-1],
        industry_effect=None,
        ex_leaders=None,
        contributors=[],
        available=bool(np.isfinite(raw.iloc[-1])),
        imputation=prev.meta["imputation_rates"].get(key),
    )
    for h in (60, 252):
        row[f"valid_{h}"] = avg.tail(h).count()
        row[f"percentile_{h}"] = avg.rolling(h).rank(pct=True).iloc[-1]
    for kind, series in [
        ("spread", raw),
        ("within", d.get("within_" + key)),
        ("pure", study.factors.get(key)),
    ]:
        for h in (1, 5, 20):
            row[f"{kind}_{h}"] = (
                series.tail(h).mean() * (1 if kind == "spread" else sign)
                if series is not None and series.tail(h).count() == h
                else None
            )
    if not row["available"]:
        return row
    z = (prev.B if key in STYLES else prev.x)[key]
    y = study.returns.iloc[-1].reindex(z.index)
    z = z.loc[z.notna() & y.notna()]
    y = y.loc[z.index]
    x = prev.x.loc[z.index]
    k = len(z) // 10

    def side(a):
        cutoff = a.nlargest(k).iloc[-1]
        w = (a > cutoff).astype(float)
        at = a.eq(cutoff)
        w[at] = (k - w.sum()) / at.sum()
        return w / k

    long, short = side(z * sign), side(-z * sign)
    weights = long - short
    contribution = y * weights
    leaders = contribution.abs().nlargest(10).index
    row["contributors"] = [
        dict(
            symbol=str(i),
            industry=x.industry.loc[i],
            weight=weights.loc[i],
            realized=y.loc[i],
            contribution=contribution.loc[i],
        )
        for i in leaders
        if weights.loc[i] != 0
    ]
    # Industry allocation effect uses the full eligible cross-section.
    group_mean = y.groupby(x.industry).transform("mean")
    row["industry_effect"] = weights @ group_mean
    row["selection_effect"] = weights @ (y - group_mean)
    row["leader_share_abs"] = (
        contribution.abs().max() / contribution.abs().sum() if contribution.abs().sum() > 0 else None
    )
    row["ex_leaders"] = None
    if k > 1:

        def trimmed(w):
            w = w.copy()
            w[(w * y).abs().idxmax() if (w * y).abs().max() > 0 else w.idxmax()] = 0
            return w @ y / w.sum()

        row["ex_leaders"] = trimmed(long) - trimmed(short)
    exposure = weights @ prev.B.loc[z.index]
    row["exposure"] = exposure[STYLES].to_dict()
    f = study.factors.iloc[-1].reindex(exposure.index)
    if f.notna().all():
        row["style_effects"] = (exposure[STYLES] * f[STYLES]).to_dict()
        row["fitted_industry"] = (exposure * f).filter(like="sw_").sum()
        row["residual_effect"] = weights @ study.residuals.iloc[-1].reindex(z.index)
    return row


def crowding(study):
    d = study.daily
    series = ["turnover", "concentration", "correlation", "breadth", "vol20", "trend20"]
    measures = {s: d[s].iloc[-1] for s in series}
    measures["percentiles60"] = {s: d[s].rolling(60).rank(pct=True).iloc[-1] for s in series}
    current = study.sectors[study.sectors.date == d.index[-1]]
    measures["industries"] = current.sort_values("turnover_percentile60", ascending=False).to_dict(
        "records"
    )
    return measures


def stress(study):
    d = study.daily
    y = d.benchmark.dropna()
    result = dict(
        var95=historical_var(y.to_numpy()),
        es95=historical_cvar(y.to_numpy()),
        worst_day=y.idxmin() if len(y) else None,
        worst_return=y.min(),
        n=len(y),
        historical={},
        model_available=study.risk is not None,
    )
    for horizon in HORIZONS:
        r = np.expm1(np.log1p(d.benchmark).rolling(horizon).sum()).dropna()
        result["historical"][str(horizon)] = dict(
            n=len(r),
            var95=historical_var(r.to_numpy()),
            es95=historical_cvar(r.to_numpy()),
            worst=r.min(),
            overlapping=horizon > 1,
        )
    if study.risk is None:
        return result
    s = study.recent[-1]
    F, D, count = study.risk
    w = s.x.benchmark.to_numpy()
    a = s.B.to_numpy().T @ w
    vol, rc, _ = risk_contribution(a, F.to_numpy())
    specific = (w * w) @ D.to_numpy()
    variance = vol**2 + specific
    result["daily_sigma"] = np.sqrt(variance)
    result["factor_variance_contributions"] = dict(zip(F.columns, rc * vol))
    result["specific_variance"] = specific
    result["short_history"] = int((study.residuals.reindex(columns=s.x.index).tail(126).count() < 30).sum())
    result["sector_hhi"] = (s.x.benchmark.groupby(s.x.industry).sum() ** 2).sum()
    # Stress the asset correlation matrix toward all +1 without materializing it.
    asset_var = ((s.B.to_numpy() @ F.to_numpy()) * s.B.to_numpy()).sum(axis=1) + D.to_numpy()
    concentrated = (np.sqrt(asset_var) @ w) ** 2
    result["correlation_halfway_sigma"] = np.sqrt(0.5 * (variance + concentrated))
    result["small_cap_drop_10pct"] = stress_pnl(
        w, -0.10 * (s.B["size"] <= s.B["size"].quantile(0.2)).to_numpy()
    )
    result["beta_shock_1pct"] = stress_pnl(w, 0.01 * s.B.beta.to_numpy())
    # Minimum Mahalanobis distance for a 5% loss under linear factor shocks.
    if vol > 1e-12:
        result["reverse_stress"] = dict(
            loss=0.05,
            distance_sigma=0.05 / vol,
            factor_shocks=dict(zip(F.columns, -0.05 * (F.to_numpy() @ a) / (vol * vol))),
        )
    u = study.residuals.reindex(columns=s.x.index).tail(60).dropna(axis=1)
    u = u.loc[:, u.std() > 0]
    n = u.shape[1]
    result["residual_n"] = n
    if n > 1:
        result["mean_residual_correlation"] = (((u - u.mean()) / u.std()).sum(axis=1).var() - n) / (
            n * (n - 1)
        )
    simulations = []
    for seed, reps in [(29, 12), (53, 12), (29, 36)]:
        try:
            adj = eigenfactor_adjust(
                F, n_periods=count, rng=np.random.default_rng(seed), n_simulations=reps, scale=1.1
            )
            sigma = np.sqrt(a @ adj.to_numpy() @ a + specific)
        except (ValueError, np.linalg.LinAlgError):
            sigma = None
        simulations.append(dict(seed=seed, simulations=reps, sigma=sigma))
    result["eigen_sensitivity"] = simulations
    return result


def diagnostics(study):
    evaluated = windows(study.daily)
    return _json(
        dict(
            schema_version="research_diagnostics/1.0",
            research_only=True,
            scope="descriptive_only",
            windows=evaluated,
            environment=environment(study.daily, evaluated),
            horizon_risk=horizon_risk(study),
            similar_failures=similar_failures(study.daily),
            history_gaps=study.history_gaps,
            beta=style_case(study, "beta", -1),
            styles={k: style_case(study, k) for k in STYLES + EXTRAS},
            calibration=calibration(study),
            crowding=crowding(study),
            stress=stress(study),
            rotation=changes(study.daily),
            samples=dict(estimation=len(study.daily), style_history=len(study.style_history), warmup=252),
        )
    )
