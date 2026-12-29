"""Recompute archived paper paths. No initial-capital pooling or live execution."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile
import numpy as np
import pandas as pd
from market_risk.release import digest, clean


def stocks(paths, comparison):
    key = ["book", "case"]
    numbers = ["opening_equity_cny", "equity_cny", "fees_cny", "net_return"]
    if (
        paths.empty
        or paths.duplicated(key + ["trade_date"]).any()
        or comparison.duplicated(key).any()
        or not np.isfinite(paths[numbers]).all().all()
        or paths[numbers[:2]].le(0).any().any()
        or paths.fees_cny.lt(0).any()
    ):
        raise ValueError("invalid path records")
    p = paths.sort_values("trade_date").copy()
    p["error"] = (p.equity_cny - p.opening_equity_cny * (1 + p.net_return)).abs()
    p["gap"] = (p.opening_equity_cny - p.groupby(key).equity_cny.shift()).abs()
    if p.error.gt(0.01).any() or p.gap.gt(0.01).any():
        raise ValueError("equity mismatch")
    p["growth"] = 1 + p.net_return
    g = p.groupby(key)
    summary = g.agg(days=("trade_date", "size"), growth=("growth", "prod"), fees=("fees_cny", "sum"))
    summary["net"] = summary.pop("growth") - 1
    check = summary.join(comparison.set_index(key)[["net", "fees", "days"]], how="outer", rsuffix="_ref")
    if check.isna().any().any() or not all(
        np.allclose(check[k], check[k + "_ref"], rtol=0, atol=tol)
        for k, tol in (("days", 0), ("fees", 0.01), ("net", 1e-9))
    ):
        raise ValueError("path summary discrepancy")
    details = []
    for (book, case), x in g:
        ref = p[(p.book == book) & (p.case == "original_baseline")]
        common = x.merge(ref, on="trade_date", suffixes=("", "_base"), validate="1:1")
        details.append(
            dict(
                book=book,
                case=case,
                days=len(x),
                baseline_days=len(ref),
                paired=len(common),
                paired_delta=common.growth.prod() - common.growth_base.prod() if len(common) else None,
                complete_window=len(common) == len(x) == len(ref),
                expenses=x.fees_cny.sum(),
            )
        )
    return dict(sessions=len(paths), books=paths.book.nunique(), cases=len(details), paths=details)


def etf(frame):
    if frame.empty or frame.execution_date.isna().any() or frame.execution_date.duplicated().any():
        raise ValueError("invalid ETF execution dates")
    returns = pd.to_numeric(frame["净收益率%"]) / 100
    if not np.isfinite(returns).all() or returns.le(-1).any():
        raise ValueError("invalid ETF returns")
    fields = ["technical_pass", "valid_forward_session"]
    if not all(pd.api.types.is_bool_dtype(frame[k]) for k in fields):
        raise ValueError("expected boolean gates")
    return dict(
        due=len(frame),
        technical=int(frame.technical_pass.sum()),
        recorded_forward=int(frame.valid_forward_session.sum()),
        disputed_dates=frame.loc[
            frame.technical_pass.ne(frame.valid_forward_session), "execution_date"
        ].tolist(),
        disagreement=int(frame.technical_pass.ne(frame.valid_forward_session).sum()),
        joint=int(frame[fields].all(axis=1).sum()),
        statement_compounded=(1 + returns).prod() - 1,
        qualification="not_assessed",
    )


def review(archive, output):
    before = digest(archive)
    with ZipFile(archive) as z:

        def read(suffix):
            matches = [k for k in z.namelist() if k.endswith("/" + suffix)]
            if len(matches) != 1:
                raise ValueError("ambiguous archive entry")
            with z.open(matches[0]) as f:
                return pd.read_csv(f)

        results = dict(
            source_sha256=before,
            scope="exports_only",
            research_only=True,
            stock=stocks(read("股票重估/paths.csv"), read("股票重估/comparison.csv")),
            etf=etf(read("ETF个人模拟审计.csv")),
        )
    if digest(archive) != before:
        raise ValueError("source changed")
    with Path(output).open("x") as file:
        json.dump(clean(results), file, ensure_ascii=False, indent=2, allow_nan=False)
    return results


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", required=True)
    p.add_argument("--output", required=True)
    a = p.parse_args()
    results = review(a.archive, a.output)
    print(json.dumps({"cases": results["stock"]["cases"], "etf_days": results["etf"]["due"]}))
