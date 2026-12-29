"""Holdings diagnostics. Never optimizes or routes orders."""

from itertools import combinations
import numpy as np
import pandas as pd
from quant_core.risk import scenario_returns, stress_pnl
from .model import STYLES
from .book_stress import capacity, history_tail, pair_metrics, reverse_stress, correlation_stress

SHOCKS = {
    "防御": {"beta": -0.01, "size": 0.008, "momentum": -0.004},
    "小盘反弹": {"beta": 0.008, "size": -0.01, "momentum": 0.006},
    "动量反转": {"momentum": -0.02},
    "Beta反转": {"beta": 0.02},
    "全市场下跌": {"country": -0.05},
}


def weights(s, holdings=None):
    b = s.x.benchmark
    if holdings is None:

        def tilt(score):
            w = (np.exp(score)).nlargest(min(40, len(b))).reindex(b.index, fill_value=0)
            return w / w.sum()

        return {
            "低Beta示例": tilt(-0.6 * s.B.beta),
            "小盘动量示例": tilt(-0.5 * s.B["size"] + 0.45 * s.B.momentum),
        }
    records = holdings.loc[holdings.date == s.day]
    if records.empty:
        raise ValueError(f"no exact holdings for {s.day.date()}")
    out = {}
    if records.book.isna().any() or records.symbol.isna().any():
        raise ValueError("null account/symbol")
    for book, x in records.groupby("book"):
        w = x.set_index("symbol").weight
        if (
            w.index.has_duplicates
            or not np.isfinite(w).all()
            or w.min() < 0
            or abs(w.sum() - 1) > 1e-7
            or len(w.index.difference(b.index))
        ):
            raise ValueError(f"{book}: require unique covered symbols and long weights summing to one")
        out[str(book)] = w.reindex(b.index, fill_value=0.0)
    return out


def attribute(prev, w, r, f, u):
    usable = prev.x.index.intersection(r.dropna().index)
    if not len(usable) or w.drop(usable).sum() > 1e-10:
        raise ValueError("missing return for held asset")
    b = prev.x.benchmark.reindex(usable)
    mass = b.sum()
    b = b / mass
    h = w.loc[usable] - b
    B = prev.B.loc[usable]
    cols = B.columns[B.ne(0).any()]
    ff = f.reindex(cols)
    if ff.isna().any() or u.reindex(usable).isna().any():
        raise ValueError("missing fit")
    contributions = (B[cols].T @ h) * ff
    contributions["specific"] = h @ u.loc[usable]
    p = w.loc[usable] @ r.loc[usable]
    ref = b @ r.loc[usable]
    if abs(contributions.sum() - (p - ref)) > 1e-10:
        raise ValueError("attribution mismatch")
    return {
        "portfolio": p,
        "benchmark": ref,
        "benchmark_weight": mass,
        "active": p - ref,
        "effects": contributions.to_dict(),
    }


def carino(days):
    def k(p, b):
        if min(p, b) <= -1:
            raise ValueError("total loss cannot be linked")
        return 1 / (1 + p) if abs(p - b) < 1e-12 else np.log1p((p - b) / (1 + b)) / (p - b)

    p = np.prod([1 + d["portfolio"] for d in days]) - 1
    b = np.prod([1 + d["benchmark"] for d in days]) - 1
    e = pd.DataFrame([d["effects"] for d in days]).fillna(0)
    effects = e.mul([k(d["portfolio"], d["benchmark"]) for d in days], axis=0).sum() / k(p, b)
    if abs(effects.sum() - p + b) > 1e-10:
        raise ValueError("link mismatch")
    return {
        "sessions": len(days),
        "portfolio": p,
        "benchmark": b,
        "active": p - b,
        "effects": effects.to_dict(),
    }


def diagnose(s, w, F, D, shocks, capital):
    if not w.index.equals(s.x.index):
        raise ValueError("position order")
    h = w - s.x.benchmark
    B = s.B
    active = B.T @ h
    v = B.T @ w
    contrib = active * (F @ active)
    specific = h**2 * D
    te = np.sqrt(max(0.0, contrib.sum() + specific.sum()))
    total = np.sqrt(max(0.0, v @ F @ v + (w * w) @ D))
    stress = {}
    for name, shock in shocks.items():
        if not shock or set(shock) - set(B.columns) or not np.isfinite(list(shock.values())).all():
            raise ValueError("empty, unknown or invalid factor shock")
        vec = pd.Series(shock).reindex(B.columns, fill_value=0.0)
        asset = scenario_returns(B.to_numpy(), vec.to_numpy())
        stress[name] = {
            "active": stress_pnl(h.to_numpy(), asset),
            "absolute": stress_pnl(w.to_numpy(), asset),
            "effects": (active * vec).loc[list(shock)].to_dict(),
        }
    days, reason, grid = capacity(s.x, w, capital)
    liquidation = [
        {"volume_fraction": row["volume_fraction"], "sessions": int(n), "unliquidated_weight": left}
        for row in grid
        if row["participation"] == 0.10
        for n, left in row["remaining"].items()
    ]
    top = w.idxmax()
    sector = w.groupby(s.x.industry).sum().idxmax()
    trapped = w[top]
    scenarios = {
        "issuer": top,
        "halt_weight": trapped,
        "three_down_days_loss": trapped * (1 - 0.9**3),
        "industry": sector,
        "industry_gap_loss": w[s.x.industry == sector].sum() * 0.1,
    }
    covariance = B @ (F @ v) + D * w
    notes = []
    if w.max() > 0.1:
        notes.append("单股权重超过 10%")
    if active[STYLES].abs().max() > 1:
        notes.append("主动风格暴露绝对值超过 1")
    if days.max() > 5:
        notes.append("按日成交额 10% 估算，部分持仓变现超过 5 日")
    if days[w > 0].isna().any():
        notes.append("部分持仓无有效成交额或处于停牌、跌停状态")
    security = pd.DataFrame(
        {
            "weight": w,
            "benchmark": s.x.benchmark,
            "active": h,
            "specific_var": specific,
            "days_to_exit": days,
            "blocked_reason": reason,
            "marginal_risk": covariance / total if total > 0 else np.nan,
            "absolute_var_contribution": w * covariance,
            "industry": s.x.industry,
            "active_var_contribution": h * (B @ (F @ active) + D * h),
        }
    )
    return {
        "daily_risk": total,
        "daily_tracking_error": te,
        "active_exposure": active.to_dict(),
        "absolute_exposure": v.to_dict(),
        "factor_variance_contributions": contrib.to_dict(),
        "specific_variance": specific.sum(),
        "effective_names": 1 / (w @ w),
        "max_exit_days": days.max() if not days[w > 0].isna().any() else None,
        "capacity": grid,
        "concentration_stress": scenarios,
        "reverse_stress": {"absolute": reverse_stress(v, F), "active": reverse_stress(active, F)},
        "correlation_stress": correlation_stress(F, D, w, v),
        "stress": stress,
        "alerts": notes,
        "liquidation": liquidation,
        "max_active_issuers": security.active_var_contribution.abs().nlargest(5).index.tolist(),
    }, security


def portfolios(study, holdings=None, custom=None, capital=1e7):
    if not np.isfinite(capital) or capital <= 0:
        raise ValueError("invalid book capital")
    F, D, _ = study.risk
    slices = list(study.recent)
    now = slices[-1]
    books = weights(now, holdings)
    i = study.daily.benchmark.idxmin()
    hist = study.factors.loc[i].reindex(now.B.columns)
    shocks = dict(SHOCKS)
    if hist.notna().all():
        shocks[f"样本最差基准日 {i.date()}"] = hist.to_dict()
    if custom is not None and (
        not isinstance(custom, dict)
        or any(not isinstance(v, dict) for v in custom.values())
        or set(custom) & set(shocks)
    ):
        raise ValueError("expected new named shocks, each a dictionary")
    shocks.update(custom or {})
    by_name = {}
    stocks = []
    for name, w in books.items():
        info, sec = diagnose(now, w, F, D, shocks, capital)
        info["tail"] = history_tail(pd.Series(info["absolute_exposure"]), study.factors)
        for key, shock in shocks.items():
            sec["active_" + key] = (
                now.B @ pd.Series(shock).reindex(now.B.columns, fill_value=0)
            ) * sec.active
        stocks.append(sec.assign(book=name))
        records = []
        for a, b in reversed(list(zip(slices, slices[1:]))):
            if holdings is not None and not ((holdings.date == a.day) & (holdings.book == name)).any():
                break
            prev = weights(a, holdings)[name]
            try:
                result = attribute(
                    a, prev, study.returns.loc[b.day], study.factors.loc[b.day], study.residuals.loc[b.day]
                )
            except ValueError as e:
                info["attribution_cutoff"] = f"{b.day.date()} {e}"
                break
            records.append({"date": str(b.day.date()), **result})
        info["realized"] = records[::-1]
        info["linked"] = carino(records[::-1]) if records else None
        by_name[name] = info
    overlaps = []
    for a, b in combinations(books, 2):
        va = books[a]
        vb = books[b]
        fa = now.B.T @ va
        fb = now.B.T @ vb
        corr = (fa @ F @ fb + (va * vb) @ D) / (by_name[a]["daily_risk"] * by_name[b]["daily_risk"])
        overlaps.append(
            {
                "books": [a, b],
                "overlap": np.minimum(va, vb).sum(),
                "risk_correlation": corr,
                **pair_metrics(now, va, vb, F, D, STYLES),
            }
        )
    return {
        "synthetic_weights": holdings is None,
        "capital_cny": capital,
        "books": by_name,
        "overlaps": overlaps,
        "shocks": shocks,
    }, pd.concat(stocks).reset_index()
