"""Run in a qdata v2 environment. Only reads the requested immutable snapshot."""

import argparse
from pathlib import Path
from datetime import timedelta
import hashlib
import json
import numpy as np
import pandas as pd

# Keep this adapter standalone so the QData interpreter need not install the engine.
TURNOVER_UNITS = {"fulla": "percentage_points", "qdata_tushare": "fraction"}


def contract(source, weight_divisor):
    if source is not None and source not in TURNOVER_UNITS:
        raise ValueError("unknown turnover source")
    if isinstance(weight_divisor, bool) or weight_divisor not in (1, 100):
        raise ValueError("weight unit required")
    return {
        "version": "1.0",
        "source": source or "quotes_only",
        "inputs": {
            "turnover_rate": "fraction",
            "turnover_ratio": TURNOVER_UNITS.get(source),
            "change_pct": "percentage_points",
            "dv_ttm": "percentage_points",
            "net_inflow": "CNY",
            "amount": "CNY",
            "market_cap": "CNY",
            "weight": "fraction" if weight_divisor == 1 else "percentage_points",
        },
        "outputs": {
            "r": "fraction",
            "market": "fraction",
            "weight": "fraction",
            "turnover": "percentage_points",
            "dividend": "fraction",
            "cap": "CNY",
            "amount": "1000_CNY",
            "net_mf_amount": "10000_CNY",
        },
        "prices": "unadjusted, reference close on ex-date",
        "symbol": "exchange suffix when present",
        "membership": "effective on snapshot date, forward only, expires after 45 calendar days",
    }


def verify_units(frame, units):
    for field, expected in units.items():
        key = field + "_unit"
        if field in frame and key in frame:
            labels = frame.loc[frame[field].notna(), key]
            if labels.isna().any() or (len(labels) and set(labels) != {expected}):
                raise ValueError(f"unknown or mixed units for {field}")


def unique(x, keys):
    if x[keys].isna().any().any() or x.duplicated(keys).any():
        raise ValueError(f"missing or ambiguous keys {keys}")
    return x


def normalize(tables, index_code, weight_divisor, *, source=None):
    units = contract(source, weight_divisor)
    required = {"stock_daily", "stock_valuation", "industry", "fina_indicator", "index_daily"}
    if missing := required - tables.keys():
        raise ValueError(f"missing datasets {sorted(missing)}")

    def dates(key):
        x = tables[key].copy()
        # Unlike an entirely legacy schema, unversioned rows in an r6
        # partition were not verified. Keep the other valuation fields
        # but do not use these rows as a fallback for missing turnover.
        if source == "fulla" and key == "stock_valuation" and "_unit_version" in x:
            versions = x["_unit_version"]
            fractional = versions.eq("shares-cny-ratio-v1").fillna(False)
            if (versions.notna() & ~fractional).any():
                raise ValueError("unknown FullA valuation unit version")
            if "turnover_ratio" in x:
                if "turnover_ratio_unit" in x:
                    verify_units(x.loc[fractional], {"turnover_ratio": "fraction"})
                    x.loc[fractional, "turnover_ratio_unit"] = "percentage_points"
                raw = pd.to_numeric(x["turnover_ratio"].where(fractional), errors="raise")
                x["turnover_ratio"] = raw.astype(float) * 100.0
        verify_units(x, units["inputs"])
        for col in ["date", "fetch_date", "pub_date", "report_date", "in_date", "out_date"]:
            if col in x:
                values = x[col]
                if pd.api.types.is_numeric_dtype(values):
                    values = values.astype("Int64").astype("string")
                x[col] = pd.to_datetime(values, format="mixed").astype("datetime64[ns]")
                if (x[col].notna() & x[col].ne(x[col].dt.normalize())).any():
                    raise ValueError("intraday value in date-only column")
        for col in ("symbol", "index_code"):
            if col in x:
                x[col] = (
                    x[col]
                    .astype("string")
                    .str.upper()
                    .str.replace(r"^(SH|SZ|BJ)\.(\d{6})$", r"\2.\1", regex=True)
                )
                if x[col].str.strip().eq("").any():
                    raise ValueError("empty identifier")
        return x

    key = ["date", "symbol"]
    quotes = dates("stock_daily")
    q = unique(quotes.loc[quotes.adjust == "none"].copy(), key)
    if q.empty:
        raise ValueError("no unadjusted observations")
    changes = q.get("change_pct", pd.Series(index=q.index, dtype=float))
    if changes.isna().any():
        if not {"close", "pre_close"} <= set(q):
            raise ValueError("missing daily changes and ex-date reference")
        reference = q.pre_close.where(q.pre_close.gt(0))
        changes = changes.fillna(100 * (q.close / reference - 1))
    q["r"] = changes / 100
    if not np.isfinite(q.r).all() or q.r.le(-1).any():
        raise ValueError("invalid adjusted daily changes")
    q["amount"] = q.amount / 1000
    q["turnover"] = (
        pd.to_numeric(q.get("turnover_rate", pd.Series(index=q.index, dtype=float)), errors="raise").astype(
            float
        )
        * 100
    )
    v = dates("stock_valuation")
    if "history_range" in tables:
        if source != "fulla":
            raise ValueError("FullA revisions require FullA units")
        revision = dates("history_valuation")
        eligible = v.loc[(v.pub_date <= v.date) & (v.market_cap > 0)]
        counts = eligible.groupby("date").symbol.nunique()
        repair = revision.loc[~revision.date.isin(counts.index[counts >= 4000])]
        repaired_days = sorted(repair.date.dt.strftime("%Y-%m-%d").unique())
        v = pd.concat([v.loc[~v.date.isin(repair.date)], repair], ignore_index=True)
    v = v.rename(columns={"market_cap": "cap", "pb_ratio": "pb", "dv_ttm": "dividend"})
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
    if "dividend" in q:
        q["dividend"] /= 100
    q["turnover_source"] = np.where(q.turnover.notna(), "quotes", "missing")
    if "turnover_ratio" in q:
        fallback = q.turnover.isna() & q.turnover_ratio.notna()
        if fallback.any() and source is None:
            raise ValueError("declare valuation turnover source")
        scale = 100 if units["inputs"]["turnover_ratio"] == "fraction" else 1
        if fallback.any():
            values = pd.to_numeric(q.loc[fallback, "turnover_ratio"], errors="raise").astype(float)
            q.loc[fallback, "turnover"] = values * scale
            q.loc[fallback, "turnover_source"] = source
    for field in ("amount", "turnover"):
        values = q[field].dropna()
        if values.lt(0).any() or not np.isfinite(values).all():
            raise ValueError("invalid " + field)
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
    industry["industry"] = industry.industry.astype("string").str.strip().replace("", pd.NA)
    # The upstream retroactive writer may set fetch_date to the entry date
    # for retired (N) members. Those rows are not observations. Keep a null
    # boundary to stop any older observation; only the verified archive can fill it.
    if "is_new" in industry:
        retired = industry.is_new.astype("string").str.strip().str.upper().eq("N").fillna(False)
        industry.loc[retired, "industry"] = pd.NA
    bounds = [f for f in ("in_date", "out_date") if f in industry]
    q = pd.merge_asof(
        q.sort_values("date"),
        unique(industry[key + ["industry"] + bounds], key).sort_values("date"),
        on="date",
        by="symbol",
        direction="backward",
    )
    if "in_date" in bounds:
        q.loc[q.date.lt(q.in_date), "industry"] = pd.NA
    if "out_date" in bounds:
        q.loc[q.date.gt(q.out_date), "industry"] = pd.NA
    q.drop(columns=bounds, inplace=True)
    if "history_range" in tables:
        spans = dates("history_industry").sort_values("in_date")
        matches = pd.merge_asof(
            q[key], spans, left_on="date", right_on="in_date", by="symbol", direction="backward"
        )
        valid = (
            q.industry.isna()
            & q.date.between(*tables["history_range"])
            & matches.in_date.notna()
            & (matches.out_date.isna() | q.date.le(matches.out_date))
        )
        q.loc[valid, "industry"] = matches.loc[valid, "industry_l1"]
        repaired_rows = int(valid.sum())
        del matches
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
    if bench.empty or not np.isfinite(bench.close).all() or bench.close.le(0).any():
        raise ValueError("invalid benchmark close")
    q["market"] = q.date.map(unique(bench, ["date"]).set_index("date").close.pct_change(fill_method=None))
    q = q[q.date > bench.date.min()].copy()
    if q.empty or q.market.isna().any():
        raise ValueError("missing benchmark day")
    q["weight"] = q.cap.where((q.cap > 0) & q.r.notna(), 0.0)
    total = q.groupby("date").weight.transform("sum")
    # Price-only warmup dates have no eligible names. Never synthesize equal weights.
    q["weight"] = q.weight / total.where(total > 0, 1.0)
    if "index_weight" in tables:
        w = dates("index_weight")
        w = w[w.index_code == tables["universe"]]
        if w.empty or not np.isfinite(w.weight).all() or w.weight.lt(0).any():
            raise ValueError("invalid index weights")
        totals = w.groupby("date").weight.sum() / weight_divisor
        if (totals > 1.02).any():
            raise ValueError("inconsistent index weight unit")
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
    if "history_range" in tables:
        q.attrs["repaired"] = dict(
            reconstructed_industry_rows=repaired_rows, reconstructed_valuation_days=repaired_days
        )
    return q.sort_values(key).reset_index(drop=True)


def export(
    root, snapshot, output, benchmark, universe=None, weight_divisor=100, analyst=False, source=None
):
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
    q = normalize(data, benchmark, weight_divisor, source=source)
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
        "contract": contract(source, weight_divisor),
        "turnover_sources": q.turnover_source.value_counts().to_dict(),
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
    p.add_argument("--source", choices=list(TURNOVER_UNITS), help="valuation turnover origin")
    p.add_argument("--analyst", action="store_true")
    print(json.dumps(export(**vars(p.parse_args())), indent=2))
