"""Research scenarios for today's risk model, with no execution assumptions."""

import numpy as np
import pandas as pd
from quant_core.execution import max_participation_weights
from quant_core.risk import historical_cvar, historical_var


def reverse_stress(exposure, F, loss=0.05):
    """Smallest covariance-distance common shock reaching a given linear loss."""
    if not np.isfinite(loss) or loss <= 0:
        raise ValueError("positive target loss required")
    cov = F @ exposure
    variance = exposure @ cov
    if variance <= 1e-20:
        return {"target_loss": loss, "distance_sigma": None, "shock": None}
    shock = -loss * cov / variance
    return {
        "target_loss": loss,
        "distance_sigma": loss / np.sqrt(variance),
        "shock": shock.to_dict(),
        "effects": (exposure * shock).to_dict(),
    }


def history_tail(exposure, factors):
    """Replay *current* exposures, requiring complete observations for non-zero factors."""
    v = exposure[exposure.ne(0)]
    returns = factors.reindex(columns=v.index).dropna() @ v
    out = {
        "expected": len(factors),
        "sessions": len(returns),
        "var_95": None,
        "expected_shortfall_95": None,
    }
    if len(returns):
        out["worst"] = [{"day": str(day.date()), "return": r} for day, r in returns.nsmallest(5).items()]
    if len(returns) >= 60:
        out.update(var_95=historical_var(returns), expected_shortfall_95=historical_cvar(returns))
    return out


def capacity(x, w, capital):
    """Participation scenarios in opening value units. Observed blocks are held constant."""
    if not np.isfinite(capital) or capital <= 0:
        raise ValueError("invalid book capital")
    adv = x.adv20.where(np.isfinite(x.adv20) & (x.adv20 > 0), 0.0) * 1000
    reason = pd.Series("", index=w.index)
    reason.loc[adv.eq(0)] = "no_adv"
    if "amount" in x:
        reason.loc[x.amount.le(0)] = "zero_volume"
    if "suspended" in x:
        reason.loc[x.suspended.eq(True)] = "suspended"
    if {"close", "down_limit"} <= set(x):
        reason.loc[(x.down_limit > 0) & (x.close <= x.down_limit)] = "limit_down"
    adv = adv.where(reason.eq(""), 0.0)
    blocked = (w > 0) & adv.eq(0)
    out = []
    for rate in (0.05, 0.10, 0.20):
        for volume in (1.0, 0.5, 0.25):
            daily = pd.Series(
                max_participation_weights(adv.to_numpy() * volume, capital, max_participation=rate),
                index=w.index,
            )
            days = w / daily.where(daily > 0)
            if rate == 0.10 and volume == 1.0:
                normal = days
            out.append(
                {
                    "participation": rate,
                    "volume_fraction": volume,
                    "blocked_weight": w[blocked].sum(),
                    "max_exit_days": None if blocked.any() else days.max(),
                    "remaining_5d": (w - 5 * daily).clip(lower=0).sum(),
                    "remaining": {str(i): (w - i * daily).clip(lower=0).sum() for i in (1, 3, 5, 10)},
                }
            )
    return normal, reason, out


def correlation_stress(F, D, w, v, blend=0.5):
    # Blend the factor covariance with the rank-one common move. Diagonal unchanged.
    independent_specific = (w * w) @ D
    risk = (1 - blend) * (v @ F @ v) + blend * (v @ np.sqrt(np.diag(F).clip(min=0))) ** 2
    return {"blend": blend, "daily_risk": np.sqrt(max(0.0, risk + independent_specific))}


def pair_metrics(s, a, b, F, D, styles):
    group = s.x.industry
    va, vb = s.B.T @ a, s.B.T @ b
    sa, sb = va[styles], vb[styles]
    norm = np.linalg.norm(sa) * np.linalg.norm(sb)
    x, y = a - s.x.benchmark, b - s.x.benchmark
    fx, fy = s.B.T @ x, s.B.T @ y
    variance_x = fx @ F @ fx + (x * x) @ D
    variance_y = fy @ F @ fy + (y * y) @ D
    active_cov = fx @ F @ fy + (x * y) @ D
    shared = np.minimum(a, b)
    return {
        "industry_overlap": np.minimum(a.groupby(group).sum(), b.groupby(group).sum()).sum(),
        "shared_issuers": int(shared.gt(0).sum()),
        "shared_top": shared[shared.gt(0)].nlargest(10).to_dict(),
        "style_cosine": sa @ sb / norm if norm > 1e-15 else None,
        "factor_covariance": va @ F @ vb,
        "specific_covariance": (a * b) @ D,
        "active_risk_correlation": active_cov / np.sqrt(variance_x * variance_y)
        if min(variance_x, variance_y) > 1e-20
        else None,
    }
