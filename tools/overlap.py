"""Read normalized long-only simulation exports offline. No publishing or order routing."""

import argparse
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd


def holdings(rows):
    if rows.empty or rows[["date", "book", "symbol"]].isna().any().any():
        raise ValueError("empty or unidentified holdings")
    if not np.isfinite(rows.weight).all() or (rows.weight < 0).any():
        raise ValueError("long-only weights required")
    panels, pairs, scores = [], [], []
    for date, group in rows.groupby("date"):
        matrix = group.pivot_table(
            index="book", columns="symbol", values="weight", aggfunc="sum", fill_value=0
        )
        invested = matrix.sum(axis=1)
        if invested.gt(1.000001).any() or invested.le(0).any():
            raise ValueError("invalid sleeve total")
        relative = matrix.div(invested, axis=0)
        for a, b in combinations(matrix.index, 2):
            pairs.append(
                dict(
                    date=date,
                    left=a,
                    right=b,
                    nav_overlap=np.minimum(matrix.loc[a], matrix.loc[b]).sum(),
                    invested_overlap=np.minimum(relative.loc[a], relative.loc[b]).sum(),
                )
            )
        panels.append(
            pd.DataFrame(
                dict(
                    date=date,
                    books=(matrix > 0).sum(),
                    mean_nav=matrix.mean(),
                    mean_invested=relative.mean(),
                )
            )
        )
        q = group.reindex(columns=["pb_q", "vol20_q"])
        if ((q < 0) | (q > 1)).any().any():
            raise ValueError("invalid quantile")
        for flag, mask in {
            "low_pb_low_vol": q.le(1 / 3).all(axis=1),
            "unknown": q.isna().any(axis=1),
        }.items():
            exposure = group.weight.where(mask, 0.0).groupby(group.book).sum()
            for book, value in exposure.items():
                scores.append(
                    dict(date=date, book=book, exposure=flag, nav=value, invested=value / invested[book])
                )
    return {
        "symbols": pd.concat(panels).reset_index(),
        "overlap": pd.DataFrame(pairs),
        "exposure": pd.DataFrame(scores),
    }


def stress(fills):
    keys = ["date", "symbol", "side"]
    fields = ["filled_shares", "capacity_shares", "filled_notional"]
    if fills.empty or fills[[*keys, "book"]].isna().any().any() or fills.duplicated([*keys, "book"]).any():
        raise ValueError("provide one filled row per book/day/symbol/side")
    if not np.isfinite(fills[fields]).all().all() or fills[fields].le(0).any().any():
        raise ValueError("positive finite fills and capacities required")
    if not fills.side.isin(["buy", "sell"]).all():
        raise ValueError("unrecognized side")
    grouped = fills.groupby(keys)
    shared = grouped.agg(
        filled_shares=("filled_shares", "sum"),
        filled_notional=("filled_notional", "sum"),
        capacity_shares=("capacity_shares", "min"),
        books=("book", "nunique"),
    )
    rows = []
    for label, x in [("independent", fills), ("shared", shared)]:
        for fraction in (1.0, 0.25):
            for scale in (1, 2, 5, 10):
                short = (1 - fraction * x.capacity_shares / (scale * x.filled_shares)).clip(lower=0)
                rows.append(
                    dict(
                        scope=label,
                        capacity=fraction,
                        scale=scale,
                        observations=len(x),
                        breaches=int(short.gt(0).sum()),
                        shortfall=np.average(short, weights=x.filled_notional),
                    )
                )
    return {"stress": pd.DataFrame(rows), "capacity_groups": shared.reset_index()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--holdings", type=Path, required=True)
    parser.add_argument("--fills", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()

    def read(path):
        x = pd.read_csv(path, dtype={"symbol": str, "book": str})
        x["date"] = pd.to_datetime(x.date, format="%Y-%m-%d").dt.date
        return x

    result = holdings(read(a.holdings))
    if a.fills:
        result.update(stress(read(a.fills)))
    a.out.mkdir(parents=True, exist_ok=False)
    for name, frame in result.items():
        frame.to_csv(a.out / (name + ".csv"), index=False)


if __name__ == "__main__":
    main()
