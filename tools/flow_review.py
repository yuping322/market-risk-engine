"""Pair vendor money-flow exports without filling missing tickers or converting definitions."""

import argparse
from pathlib import Path
import numpy as np
import pandas as pd

KEY = ["date", "symbol"]
SCALE = {"CNY": 1, "1000_CNY": 1000, "10000_CNY": 10000}


def normalize(frame):
    x = frame.copy()
    x["date"] = pd.to_datetime(x.date)
    if x.empty or x.duplicated(KEY).any() or x[KEY + ["definition", "source"]].isna().any().any():
        raise ValueError("invalid flow identity")
    for field in ("net", "amount"):
        scale = x[field + "_unit"].map(SCALE)
        if scale.isna().any():
            raise ValueError("unverified flow unit")
        x[field + "_cny"] = pd.to_numeric(x[field]) * scale
        if not np.isfinite(x[field + "_cny"].dropna()).all():
            raise ValueError("non-finite flow")
    if x.amount_cny.lt(0).any():
        raise ValueError("negative turnover")
    x["intensity"] = x.net_cny / x.amount_cny.where(x.amount_cny > 0)
    return x


def compare(left, right):
    x = normalize(left).merge(
        normalize(right), on=KEY, how="outer", suffixes=("_a", "_b"), indicator=True, validate="1:1"
    )
    matched = (
        x._merge.eq("both")
        & x.definition_a.eq(x.definition_b)
        & x.intensity_a.notna()
        & x.intensity_b.notna()
    )
    x["net_difference_cny"] = (x.net_cny_a - x.net_cny_b).where(matched)
    x["intensity_difference"] = (x.intensity_a - x.intensity_b).where(matched)
    x["status"] = np.select(
        [
            x._merge.ne("both"),
            x.definition_a.ne(x.definition_b),
            ~matched,
            x.net_difference_cny.abs().gt(0.01) | x.intensity_difference.abs().gt(1e-10),
        ],
        ["source_gap", "definition_break", "unavailable", "difference"],
        default="matched",
    )
    return x.sort_values(KEY)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("left", "right", "output"):
        p.add_argument("--" + k, type=Path, required=True)
    a = p.parse_args()
    result = compare(pd.read_parquet(a.left), pd.read_parquet(a.right))
    with a.output.open("x") as f:
        result.to_csv(f, index=False)
    print(result.status.value_counts().to_dict())
