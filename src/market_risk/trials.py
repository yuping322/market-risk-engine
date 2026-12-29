"""Non-overlapping walk-forward evaluation, without automatic model selection."""

import numpy as np
import pandas as pd
from .validation import block_test
from .outcomes import HORIZONS, event_stats, labels


def compare_signals(d, features, warmup=60):
    trials = []
    for h in HORIZONS:
        y = np.expm1(np.log1p(d.benchmark).rolling(h).sum().shift(-h)).to_numpy()
        origins = np.arange(warmup, len(y) - h, h)
        for name, x in features.items():
            if not d.index.equals(x.index):
                raise ValueError("unaligned feature")
            v = x.to_numpy(dtype=float)
            diffs = []
            dates = []
            losses = []
            for i in origins:
                # For T validation, the last training target ends strictly before T.
                cut = i - h
                good = np.isfinite(v[:cut]) & np.isfinite(y[:cut])
                if good.sum() < 30 or not np.isfinite(v[i] + y[i]):
                    continue
                a = v[:cut][good]
                b = y[:cut][good]
                z = a - a.mean()
                scale = z @ z
                if scale <= 1e-14:
                    continue
                pred = b.mean() + (v[i] - a.mean()) * (z @ b) / scale
                base = (b.mean() - y[i]) ** 2
                loss = (pred - y[i]) ** 2
                losses.append((base, loss))
                diffs.append(loss - base)
                dates.append(str(d.index[i].date()))
            n, delta, low, high, p = block_test(np.array(diffs), np.random.default_rng(702))
            trials.append(
                dict(
                    feature=name,
                    horizon=h,
                    expected=len(origins),
                    scored=n,
                    missing=len(origins) - n,
                    insufficient=n < 30,
                    base_mse=np.mean(losses, axis=0)[0] if n else None,
                    augmented_mse=np.mean(losses, axis=0)[1] if n else None,
                    delta_mse=delta,
                    lower95=low,
                    upper95=high,
                    p=p,
                    earlier_delta=np.mean(diffs[: n // 2]) if n >= 2 else None,
                    later_delta=np.mean(diffs[n // 2 :]) if n >= 2 else None,
                    dates="|".join(dates),
                    decision="descriptive_only",
                )
            )
    table = pd.DataFrame(trials)
    if table.empty:
        return table
    order = table.p.dropna().astype(float).sort_values()
    table["q_bh"] = np.nan
    if len(order):
        adjusted = order.to_numpy() * len(table) / np.arange(1, len(order) + 1)
        table.loc[order.index, "q_bh"] = np.minimum.accumulate(adjusted[::-1])[::-1].clip(max=1)
    return table


def research_tables(d):
    keys = (
        "divergence",
        "down_tail",
        "above_ma20",
        "crowding_pct",
        "seal_rate",
        "flow_intensity5",
        "qvix_300",
        "if_basis",
        "pcr_300etf",
        "shibor_1w",
    )
    series = {key: d[key] for key in keys if key in d}
    tests = compare_signals(d, series)
    # Sensitivity is a range of hypothetical shocks, never a replacement for calibration.
    audit = d[["calibration_reason", "realized_weight", "benchmark", "weighted_observed"]].copy()
    gap = (1 - d.realized_weight).clip(lower=0)
    audit["extreme"] = d.benchmark.abs().ge(0.03)
    audit["missing_weight"] = gap
    for pct in (-10, -5, 5, 10):
        audit[f"shock_{pct}"] = d.weighted_observed + gap * pct / 100
    style = d.small_minus_big.rolling(20).mean()
    state = (d.sentiment + "/" + pd.Series(np.where(style > 0, "小盘", "大盘"), index=d.index)).where(
        style.notna() & d.sentiment.ne("未知")
    )
    cells = {str(h): event_stats(state, labels(d, h), h) for h in HORIZONS}
    return tests, audit, cells
