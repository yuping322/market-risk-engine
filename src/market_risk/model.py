"""Daily exposures, sector-constrained regression and risk estimates."""

from dataclasses import dataclass
import numpy as np
import pandas as pd
from quant_core.risk import ewma_covariance

STYLES = [
    "beta",
    "momentum",
    "size",
    "non_linear_size",
    "book_to_price",
    "earnings_yield",
    "growth",
    "profitability",
    "residual_volatility",
    "liquidity_barra",
]
CORE = STYLES + ["country"]
EXTRAS = [
    "reversal",
    "defense",
    "flow",
    "cashflow",
    "leverage",
    "efficiency",
    "beta_pool60",
    "intraday",
    "pattern",
    "dividend",
    "analyst",
]
K = len(STYLES)


@dataclass
class Slice:
    day: pd.Timestamp
    x: pd.DataFrame
    B: pd.DataFrame
    meta: dict


def features(data, extended=False):
    required = {
        "date",
        "symbol",
        "industry",
        "weight",
        "market",
        "cap",
        "r",
        "amount",
        "pb",
        "pe_ttm",
        "roe",
        "netprofit_yoy",
        "turnover",
    }
    if missing := required - set(data):
        raise ValueError(f"missing columns {sorted(missing)}")
    x = data.copy()
    if x[["date", "symbol"]].isna().any().any() or x.duplicated(["date", "symbol"]).any():
        raise ValueError("missing or duplicate date/symbol")
    if (x.weight < 0).any() or (x.r.dropna() <= -1).any() or not np.isfinite(x.weight).all():
        raise ValueError("invalid weight or return")
    if x.groupby("date").market.nunique().ne(1).any():
        raise ValueError("market series inconsistent")
    if x.symbol.astype(str).str.strip().eq("").any():
        raise ValueError("empty symbol")
    if np.isinf(x[["r", "market", "cap"]]).any().any():
        raise ValueError("infinite input")
    x = x.set_index(["date", "symbol"]).sort_index()
    for key in [
        "shibor_1w",
        "open",
        "low",
        "close",
        "high",
        "up_limit",
        "down_limit",
        "net_mf_amount",
        "assets_turn",
        "debt_to_assets",
        "ocf_to_profit",
        "dividend",
        "analyst",
    ]:
        if key not in x:
            x[key] = np.nan

    for key in EXTRAS + [
        "amount",
        "pb",
        "pe_ttm",
        "roe",
        "cap",
        "turnover",
        "netprofit_yoy",
        "close",
        "open",
        "high",
        "low",
    ]:
        if key in x:
            x[key] = pd.to_numeric(x[key], errors="raise").astype(float)

    def mat(key):
        return x[key].unstack()

    r = mat("r")
    m = mat("market").mean(axis=1)
    pool = r.where(mat("weight") > 0).mean(axis=1)

    def beta(index, n, min_n):
        cov = r.rolling(n, min_periods=min_n).cov(index)
        # Pairwise denominator over the same dates, including for suspended names.
        base = (r * 0).add(index, axis=0).rolling(n, min_periods=min_n).var()
        return cov / base.where(base > 1e-12)

    b = beta(m, 252, 210)
    logr = np.log1p(r)
    vol = r.rolling(252, min_periods=210).var()
    resvar = vol - b * r.rolling(252, min_periods=210).cov(m)
    nav = logr.cumsum()
    complete = logr.rolling(60).count() == 60
    computed = {
        "new_high60": (nav == nav.rolling(60).max()).astype(float).where(complete),
        "new_low60": (nav == nav.rolling(60).min()).astype(float).where(complete),
        "beta": b,
        "beta_pool60": beta(pool, 60, 48),
        "residual_volatility": np.sqrt(resvar.clip(lower=0)),
        "momentum": logr.shift(20).rolling(232, min_periods=190).sum(),
        "reversal": -logr.rolling(20, min_periods=16).sum(),
        "liquidity_barra": np.log1p(mat("turnover").clip(lower=0).rolling(20, min_periods=16).mean()),
        "adv20": mat("amount").rolling(20, min_periods=16).mean(),
        "flow": mat("net_mf_amount").rolling(5, min_periods=4).sum()
        / mat("amount").rolling(5, min_periods=4).sum().replace(0, np.nan),
        "high60": logr.rolling(60, min_periods=55).sum(),
    }
    if extended:
        levels = np.exp(nav)
        for window in (20, 60, 120):
            full = logr.rolling(window).count().eq(window)
            if window != 60:
                computed[f"new_high{window}"] = nav.eq(nav.rolling(window).max()).astype(float).where(full)
                computed[f"new_low{window}"] = nav.eq(nav.rolling(window).min()).astype(float).where(full)
            if window != 120:
                computed[f"above_ma{window}"] = (
                    levels.gt(levels.rolling(window).mean()).astype(float).where(full)
                )
    for name, v in computed.items():
        x[name] = v.stack(future_stack=True).reindex(x.index)
    x["intraday"] = x.close / x.open.where(x.open > 0) - 1
    x["pattern"] = (x.close - x.low) / (x.high - x.low).replace(0, np.nan)
    x["size"] = np.log(x.cap.where(x.cap > 0))
    x["book_to_price"] = 1 / x.pb.where(x.pb > 0)
    x["earnings_yield"] = 1 / x.pe_ttm.where(x.pe_ttm != 0)
    x["growth"] = x.netprofit_yoy
    x["profitability"] = x.roe
    x["leverage"] = x.debt_to_assets
    x["efficiency"] = x.assets_turn
    x["cashflow"] = x.ocf_to_profit
    return x.replace([np.inf, -np.inf], np.nan)


def standard(v):
    q = v.quantile([0.01, 0.99])
    y = v.clip(q.iloc[0], q.iloc[1], axis=1)
    return (y - y.mean()) / y.std(ddof=0).replace(0, np.nan)


def snapshot(day, raw):
    x = raw.dropna(
        subset=["industry", "size", "beta", "momentum", "residual_volatility", "liquidity_barra", "r"]
    ).copy()
    mass = x.weight.sum()
    if len(x) < 40 or mass < 0.9 or not 0.98 <= raw.weight.sum() <= 1.02:
        raise ValueError(f"{day} insufficient pool or benchmark mass {mass:.4f}")
    names = [s for s in STYLES + EXTRAS if s not in ("non_linear_size", "defense")]
    z = standard(x[names].astype(float))
    size = z["size"]
    cube = size**3
    nl = cube - cube.mean() - size * (size @ cube) / (size @ size)
    z["non_linear_size"] = nl / nl.std(ddof=0)
    z["defense"] = (-z.beta - z.residual_volatility + z.profitability) / 3
    missing = z[STYLES].isna().mean()
    if missing.max() > 0.5:
        raise ValueError(f"{day} unusable style {missing.idxmax()}")
    # Use the industry median in standardized units, then the style mean if the industry has no observations.
    x["imputed"] = z[STYLES].isna().sum(axis=1)
    B = z[STYLES].fillna(z[STYLES].groupby(x.industry).transform("median")).fillna(0.0)
    B["country"] = 1.0
    B = B.join(pd.get_dummies(x.industry, prefix="sw", dtype=float))
    x[EXTRAS] = z[EXTRAS]
    x["benchmark"] = x.weight / mass
    return Slice(
        day,
        x,
        B,
        {
            "universe": len(raw),
            "model_n": len(x),
            "weight_covered": float(mass / raw.weight.sum()),
            "excluded": sorted(set(raw.index) - set(x.index)),
            "imputation_rates": missing.to_dict(),
        },
    )


def fit(prev, raw):
    y = raw.r.reindex(prev.x.index).dropna()
    x = prev.x.loc[y.index]
    if x.benchmark.sum() < 0.95:
        raise ValueError("insufficient realized weight")
    B = prev.B.loc[y.index]
    B = B.loc[:, (B != 0).any()]
    if not set(CORE) <= set(B):
        raise ValueError("degenerate style")
    a = B.to_numpy()
    cap = x.cap.to_numpy()
    mult = (cap / np.mean(cap)) ** 0.25
    X = a[:, :-1] * mult[:, None]
    v, _, rank, s = np.linalg.lstsq(X, y.to_numpy() * mult, rcond=None)
    if rank != X.shape[1] or len(x) <= rank + 5:
        raise ValueError("rank-deficient regression")
    f = np.r_[v, 0.0]
    shares = cap @ a[:, K + 1 :] / cap.sum()
    shift = shares @ f[K + 1 :]
    f[K] += shift
    f[K + 1 :] -= shift
    u = pd.Series(y.to_numpy() - a @ f, index=x.index)
    return (
        pd.Series(f, index=B.columns),
        u,
        {
            "fit_n": len(y),
            "condition": float(s[0] / s[-1]),
            "residual_rms": np.sqrt(np.mean(u**2)),
            "realized_weight": float(x.benchmark.sum()),
        },
    )


def covariance(s, returns, residuals):
    f = returns.reindex(columns=s.B.columns).tail(252).dropna()
    if len(f) < 60:
        raise ValueError("need 60 joint factor observations")
    F = ewma_covariance(f, halflife_vol=42, halflife_corr=200)
    u = residuals.tail(126).reindex(columns=s.x.index)
    raw = u.var()
    target = raw.where(u.count() >= 30).groupby(s.x.industry).transform("median").fillna(raw.median())
    confidence = (u.count() / 126).clip(0, 1) * 0.8
    D = (confidence * raw.fillna(target) + (1 - confidence) * target).clip(lower=1e-10)
    if (
        not np.isfinite(F).all().all()
        or not np.isfinite(D).all()
        or not np.allclose(F, F.T)
        or np.linalg.eigvalsh(F).min() < -1e-12
    ):
        raise ValueError("invalid covariance")
    return F, D, len(f)


def export_risk(s, F, D, window, header):
    names = s.B.columns.tolist()
    symbols = s.x.index.tolist()
    if list(F.columns) != names or list(F.index) != names or list(D.index) != symbols:
        raise ValueError("risk axes mismatch")
    return {
        "schema_version": "risk_model/2.0",
        **{k: header[k] for k in ["as_of", "known_at", "valid_until"]},
        "factor_names": names,
        "factor_categories": ["style"] * K + ["country"] + ["industry"] * (len(names) - K - 1),
        "symbols": symbols,
        "covered_symbols": symbols,
        "exposures": s.B.to_numpy().tolist(),
        "factor_covariance": F.to_numpy().tolist(),
        "specific_variance": D.tolist(),
        "extensions": {
            "benchmark_weights": s.x.benchmark.tolist(),
            "source_coverage": s.meta,
            "return_unit": "decimal",
            "covariance_horizon": "one_day",
            "sample_days": window,
            "run_id": header["run_id"],
            "research_only": True,
            "model": "CN-style/0.1",
        },
    }
