"""Join dated trading status and independent limit lists into an offline panel."""

import argparse
from pathlib import Path
import pandas as pd
from market_risk.context import clock
from market_risk.release import digest, dump

KEY = ["date", "symbol"]


def join(panel, observations):
    x = panel.copy()
    o = observations.copy()
    for frame in (x, o):
        frame["date"] = pd.to_datetime(frame.date)
        if frame[KEY].isna().any().any() or frame.duplicated(KEY).any():
            raise ValueError("missing or duplicate identifier")
    for name, allowed in (
        ("board_status", ["sealed", "broken", "none", "unknown"]),
        ("trading_status", ["trading", "suspended", "delisted", "unknown"]),
    ):
        if not o[name].isin(allowed).all():
            raise ValueError("unknown status")
    if o.security_id.isna().any() or o.groupby("symbol").security_id.nunique().gt(1).any():
        raise ValueError("split reused symbols before building price history")
    if o.empty:
        raise ValueError("empty observations")
    observed = o.observed_at.map(clock)
    pub = o.published_at.map(clock)
    cutoff = o.date.dt.tz_localize("Asia/Shanghai") + pd.Timedelta(hours=20)
    if (
        (pub > observed).any()
        or (observed > cutoff).any()
        or (o.board_status.ne("unknown") & (pub < cutoff - pd.Timedelta(hours=5))).any()
    ):
        raise ValueError("invalid observation clock")
    cols = ["board_status", "trading_status", "security_id", "published_at", "observed_at"]
    if set(cols) & set(x):
        raise ValueError("refuse to overwrite prior observations")
    outside = o.merge(x[KEY], on=KEY, how="left", indicator=True)._merge.eq("left_only")
    y = x.merge(o[KEY + cols], on=KEY, how="left", validate="1:1")
    for name in ("board_status", "trading_status"):
        y[name] = y[name].fillna("unknown")
    if (y.trading_status.eq("suspended") & y.r.notna()).any():
        raise ValueError("suspended security with return")
    return y, dict(
        rows=len(y),
        unmatched_source=int(outside.sum()),
        unknown_board=int(y.board_status.eq("unknown").sum()),
        unknown_trading=int(y.trading_status.eq("unknown").sum()),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("panel", "observations", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    a = p.parse_args()
    receipt = a.output.with_suffix(".observations.json")
    if a.output.exists() or receipt.exists():
        raise FileExistsError(a.output)
    y, info = join(pd.read_parquet(a.panel), pd.read_parquet(a.observations))
    y.to_parquet(a.output, index=False, compression="zstd")
    dump(
        receipt,
        dict(**info, panel=digest(a.panel), observations=digest(a.observations), output=digest(a.output)),
    )
