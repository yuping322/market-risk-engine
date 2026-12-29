"""Run in a qdata v2 environment. Only reads the requested immutable snapshot."""

import argparse
from pathlib import Path
from datetime import timedelta
import hashlib
import json
import pandas as pd


def unique(x, keys):
    if x[keys].isna().any().any() or x.duplicated(keys).any():
        raise ValueError(f"missing or ambiguous keys {keys}")
    return x


def normalize(tables, index_code, weight_divisor):
    if weight_divisor not in (1, 100):
        raise ValueError("weight unit required")

    def dates(key):
        x = tables[key].copy()
        for col in ["date", "fetch_date", "pub_date", "report_date"]:
            if col in x:
                x[col] = pd.to_datetime(x[col]).astype("datetime64[ns]")
        return x

    key = ["date", "symbol"]
    quotes = dates("stock_daily")
    q = unique(quotes.loc[quotes.adjust == "none"].copy(), key)
    if q.empty:
        raise ValueError("no unadjusted observations")
    q["r"] = q.change_pct / 100
    q["amount"] = q.amount / 1000
    q["turnover"] = q.get("turnover_rate", pd.Series(index=q.index, dtype=float)) * 100
    v = dates("stock_valuation").rename(
        columns={"market_cap": "cap", "pb_ratio": "pb", "dv_ttm": "dividend"}
    )
    v = v.loc[v.pub_date.notna() & (v.pub_date <= v.date)]
    if v.empty:
        raise ValueError("no dated valuations")
    v = unique(v, [*key, "pub_date"]).sort_values("pub_date").drop_duplicates(key, keep="last")
    q = q.merge(
        v[[*key, "cap", "pb", "pe_ttm"] + [c for c in ("dividend", "turnover_ratio") if c in v]],
        on=key,
        how="left",
        validate="1:1",
    )
    if "turnover_ratio" in q:
        # FullA daily_basic appends the Tushare percentage field without rescaling it.
        q["turnover"] = q.turnover.fillna(q.turnover_ratio)
    for table, columns in [
        ("money_flow", {"net_inflow": "net_mf_amount"}),
        ("stk_limit_price", {"limit_up_price": "up_limit", "limit_down_price": "down_limit"}),
    ]:
        if table in tables:
            extra = unique(dates(table)[key + list(columns)], key).rename(columns=columns)
            if table == "money_flow":
                extra["net_mf_amount"] /= 10000
            q = q.merge(extra, on=key, how="left", validate="1:1")
    industry = dates("industry").rename(columns={"fetch_date": "date", "industry_l1": "industry"})
    q = pd.merge_asof(
        q.sort_values("date"),
        unique(industry[key + ["industry"]], key).sort_values("date"),
        on="date",
        by="symbol",
        direction="backward",
    )
    fin = (
        dates("fina_indicator")
        .dropna(subset=["pub_date", "report_date"])
        .sort_values(["pub_date", "report_date"])
    )
    fin = unique(fin, ["symbol", "pub_date", "report_date"])
    fin = fin[fin.report_date <= fin.pub_date]
    fin = fin[fin.report_date == fin.groupby("symbol").report_date.cummax()].drop_duplicates(
        ["symbol", "pub_date"], keep="last"
    )
    q = pd.merge_asof(
        q,
        fin[
            ["symbol", "pub_date", "roe", "netprofit_yoy"]
            + [c for c in ("assets_turn", "debt_to_assets", "ocf_to_profit") if c in fin]
        ],
        left_on="date",
        right_on="pub_date",
        by="symbol",
        allow_exact_matches=False,
        tolerance=timedelta(days=190),
    )
    bench = dates("index_daily")
    bench = bench[bench.index_code == index_code].sort_values("date")
    q["market"] = q.date.map(unique(bench, ["date"]).set_index("date").close.pct_change(fill_method=None))
    q = q[q.date > bench.date.min()].copy()
    if q.empty or q.market.isna().any():
        raise ValueError("missing benchmark day")
    q["weight"] = q.cap.where((q.cap > 0) & q.r.notna(), 0.0)
    q["weight"] = q.weight / q.groupby("date").weight.transform("sum")
    if "index_weight" in tables:
        w = dates("index_weight")
        w = w[w.index_code == tables["universe"]]
        pivot = unique(w, key).pivot(index="date", columns="symbol", values="weight").sort_index()
        axis = pd.DatetimeIndex(q.date.unique()).sort_values()
        weight = (
            pivot.reindex(axis, method="ffill", tolerance=timedelta(days=45)).fillna(0) / weight_divisor
        )
        q["weight"] = (
            weight.stack(future_stack=True).reindex(pd.MultiIndex.from_frame(q[key])).fillna(0).to_numpy()
        )
    if "analyst_forecast" in tables:
        a = dates("analyst_forecast").rename(columns={"eps_mean": "analyst"})
        a = unique(a, ["symbol", "report_date"])
        q = pd.merge_asof(
            q,
            a[["report_date", "symbol", "analyst"]].sort_values("report_date"),
            left_on="date",
            right_on="report_date",
            by="symbol",
            allow_exact_matches=False,
            tolerance=timedelta(days=90),
        )
    return q.sort_values(key).reset_index(drop=True)


def export(root, snapshot, output, benchmark, universe=None, weight_divisor=100, analyst=False):
    from qdata import DataQuery, open_client

    if not snapshot or snapshot == "latest" or Path(snapshot).name != snapshot:
        raise ValueError("pin snapshot ID")
    target = Path(output)
    if target.exists() or target.with_suffix(".source.json").exists():
        raise FileExistsError(target)
    client = open_client(root)
    data = {}
    sources = {}
    required = ["stock_daily", "stock_valuation", "industry", "fina_indicator", "index_daily"]
    for k in required + (["index_weight"] if universe else []) + (["analyst_forecast"] if analyst else []):
        result = client.query(DataQuery(k, snapshot_id=snapshot, all_revisions=True))
        status = result.status.value.lower()
        if status not in ("complete", "ok"):
            raise ValueError(f"{k} {status}")
        data[k] = result.to_pandas()
        sources[k] = {"rows": len(data[k]), "status": status}
    if universe:
        data["universe"] = universe
    q = normalize(data, benchmark, weight_divisor)
    target.parent.mkdir(parents=True, exist_ok=True)
    q.to_parquet(target, compression="zstd", index=False)
    with target.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    meta = {
        "snapshot": snapshot,
        "tables": sources,
        "rows": len(q),
        "sha256": sha,
        "benchmark": benchmark,
        "universe": universe or "cap_weighted",
        "weight_divisor": weight_divisor,
        "clock": "published_date_only",
        "actual_receipts": False,
    }
    target.with_suffix(".source.json").write_text(json.dumps(meta, indent=2))
    return meta


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("root", "snapshot", "output", "benchmark"):
        p.add_argument("--" + k, required=True)
    p.add_argument("--universe")
    p.add_argument("--weight-divisor", type=int, choices=[1, 100], default=100)
    p.add_argument("--analyst", action="store_true")
    print(json.dumps(export(**vars(p.parse_args())), indent=2))
