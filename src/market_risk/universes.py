"""Reconstruct a selected index without backfilling today's membership."""

from datetime import timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd


def _read(path, columns, index=None):
    path = Path(path)
    if path.suffix.lower() == ".csv":
        data = pd.read_csv(path, dtype={"date": "string", "index_code": "string", "symbol": "string"})
    else:
        data = pd.read_parquet(path)
    if "latest_revision_replay" in data or "replay_known_at" in data:
        raise ValueError("cannot use latest revision replay")
    required = set(columns)
    if index is not None:
        required.update(["index_code", "known_at"])
    if missing := required - set(data):
        raise ValueError(f"missing fields {sorted(missing)}")
    if index is not None:
        data = data.loc[data.index_code.astype(str) == index].copy()
    if data.empty:
        raise ValueError("empty universe inputs")
    data["date"] = pd.to_datetime(data.date.astype(str), format="mixed", errors="raise")
    if (
        data.date.dt.tz is not None
        or data.date.isna().any()
        or data.date.ne(data.date.dt.normalize()).any()
    ):
        raise ValueError("expected an exchange date")
    keys = ["date"]
    if "symbol" in columns:
        keys.append("symbol")
        if data.symbol.isna().any():
            raise ValueError("missing symbol")
        data["symbol"] = data.symbol.astype(str).str.strip()
        if data.symbol.eq("").any():
            raise ValueError("empty symbol")
    if data.duplicated(keys).any():
        raise ValueError("duplicate universe records")
    if "known_at" in data:
        if not data.known_at.astype(str).str.contains(r"(?:Z|[+-]\d\d:?\d\d)$").all():
            raise ValueError("explicit knowledge timezone required")
        stamp = pd.to_datetime(data.known_at, utc=True, format="mixed")
        start = data.date.dt.tz_localize("Asia/Shanghai")
        if stamp.isna().any() or (stamp > start + timedelta(hours=20)).any():
            raise ValueError("late universe observation")
        if "weight" not in columns and (stamp < start + timedelta(hours=15)).any():
            raise ValueError("daily return known before close")
        data["known_at"] = stamp
    for field in ("published_at", "observed_at"):
        if field in data:
            if (
                "known_at" not in data
                or not data[field].astype(str).str.contains(r"(?:Z|[+-]\d\d:?\d\d)$").all()
            ):
                raise ValueError("incomplete source clocks")
            actual = pd.to_datetime(data[field], utc=True, format="mixed")
            if actual.isna().any() or (actual > data.known_at).any():
                raise ValueError("knowledge earlier than source clock")
    key = columns[-1]
    if key + "_unit" in data and not data[key + "_unit"].fillna("").eq("fraction").all():
        raise ValueError("fraction units required for " + key)
    data[key] = pd.to_numeric(data[key], errors="raise").astype(float)
    values = data[key]
    if np.isinf(values).any() or (key != "r" and values.isna().any()):
        raise ValueError("invalid " + key)
    return data


def _track(quotes, snapshots, official):
    # Weights refer to the close on the snapshot date. Rebalance only after
    # attributing that day's returns to the previous close.
    last = None
    previous = None
    results = []
    weights = pd.Series(index=quotes.index, dtype=float)
    dates = quotes.date.drop_duplicates()
    if set(official.index) != set(dates) or not set(snapshots.date).issubset(dates):
        raise ValueError("session calendars differ")
    updates = {day: group.set_index("symbol").weight for day, group in snapshots.groupby("date")}
    for date, frame in quotes.groupby("date", sort=True):
        returns = frame.set_index("symbol").r
        benchmark = float(official.at[date, "market"])
        reconstructed = coverage = drift = turnover = None
        added = removed = 0
        carried = None
        if previous is not None:
            observed = returns.reindex(previous.index)
            coverage = float(previous[observed.notna()].sum())
            if observed.notna().all():
                reconstructed = float(previous @ observed)
                carried = previous * (1 + observed) / (1 + reconstructed)
                drift = float((carried - previous).abs().sum() / 2)
        if date in updates:
            current = updates[date]
            current = current[current > 0]
            if not np.isclose(current.sum(), 1, rtol=0, atol=0.002):
                raise ValueError(f"weights must sum to one on {date.date()}")
            current = current / current.sum()
            if previous is not None:
                added = len(current.index.difference(previous.index))
                removed = len(previous.index.difference(current.index))
            if carried is not None:
                turnover = float(current.subtract(carried, fill_value=0).abs().sum() / 2)
            last = date
        elif last is None:
            raise ValueError("initial session requires a dated snapshot")
        elif (date - last).days > 45:
            raise ValueError("expired weight snapshot")
        elif carried is None:
            raise ValueError("missing return prevents drift without fresh weights")
        else:
            current = carried
        if not current.index.isin(returns.index).all():
            raise ValueError("missing constituent in panel")
        weights.loc[frame.index] = current.reindex(returns.index, fill_value=0).to_numpy()
        results.append(
            dict(
                date=str(date.date()),
                snapshot=str(last.date()),
                n=len(current),
                rebalance=date in updates,
                added=added,
                removed=removed,
                drift=drift,
                rebalance_turnover=turnover,
                official=benchmark,
                realized_coverage=coverage,
                reconstructed=reconstructed,
                tracking_gap=reconstructed - benchmark if reconstructed is not None else None,
            )
        )
        previous = current
    return weights, results


def build_universe(panel, weights, benchmark, output, index):
    """Write an immutable selected-universe panel and its tracking audit."""
    output = Path(output)
    side = output.with_suffix(".tracking.json")
    if output.suffix.lower() != ".parquet":
        raise ValueError("output must be parquet")
    if output.exists() or side.exists():
        raise FileExistsError("universe output already exists")
    if not isinstance(index, str) or not index.strip():
        raise ValueError("index code required")
    quotes = _read(panel, ["date", "symbol", "r"]).reset_index(drop=True)
    snapshots = _read(weights, ["date", "symbol", "weight"], index)
    official = _read(benchmark, ["date", "market"], index).set_index("date")
    if quotes.r.le(-1).any() or official.market.abs().gt(0.30).any():
        raise ValueError("invalid fractional daily return")
    if not snapshots.weight.between(0, 1).all():
        raise ValueError("weights must be fractions")
    quotes["weight"], audit = _track(quotes, snapshots, official)
    quotes["market"] = quotes.date.map(official.market)
    quotes["index_code"] = index
    quotes["weight_unit"] = quotes["market_unit"] = "fraction"
    synthetic_clock = "known_at" not in quotes
    if synthetic_clock:
        quotes["known_at"] = quotes.date.dt.tz_localize("Asia/Shanghai").dt.tz_convert("UTC") + timedelta(
            hours=20
        )
    # All components of each day's weights must be known before the derived
    # values can be used, including prices of other names in the same index.
    clocks = pd.concat(
        [
            quotes.groupby("date").known_at.max(),
            official.known_at,
            snapshots.groupby("date").known_at.max(),
        ],
        axis=1,
    )
    quotes = quotes.rename(columns={k: "quote_" + k for k in ("published_at", "observed_at", "known_at")})
    quotes["known_at"] = quotes.date.map(clocks.max(axis=1))
    gaps = [d["tracking_gap"] for d in audit if d["tracking_gap"] is not None]
    summary = dict(
        status="ok" if len(gaps) == len(audit) - 1 and gaps else "partial",
        index=index,
        output=str(output),
        diagnostics=str(side),
        research_only=True,
        sessions=len(audit),
        expected=len(audit) - 1,
        evaluated=len(gaps),
        minimum_coverage=min((d["realized_coverage"] for d in audit[1:]), default=None),
        tracking_error_annualized=float(np.std(gaps, ddof=1) * np.sqrt(252)) if len(gaps) > 1 else None,
        mean_gap=float(np.mean(gaps)) if gaps else None,
        simulated_panel_clock=synthetic_clock,
        latest=audit[-1],
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        data = Path(tmp) / "panel.parquet"
        record = Path(tmp) / "audit.json"
        quotes.to_parquet(data, index=False)
        record.write_text(
            json.dumps(
                dict(summary, schema_version="universe_tracking/1.0", sessions_detail=audit),
                allow_nan=False,
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        os.link(record, side)
        try:
            os.link(data, output)
        except OSError:
            if side.samefile(record):
                side.unlink()
            raise
    return summary
