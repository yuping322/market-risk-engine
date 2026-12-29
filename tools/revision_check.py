"""Independent reconciliation of reconstructed history. Never promote a market or risk product."""

import hashlib
import os
import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from market_risk_client import Store, timestamp
from .brief import TZ, save
from .fulla import Lake
from .publish import transfer
from .revisions import pin, read_frames

KEY = ["date", "symbol"]


def read_archive(store):
    revision = pin(store)
    if not revision:
        raise ValueError("missing historical revision")
    meta = revision["metadata"]
    if pd.Timestamp(meta["through"]).date() > timestamp(meta["observed_at"]).astimezone(TZ).date():
        raise ValueError("future history")
    tables = read_frames(store, revision)
    for frame in tables.values():
        # Different writer versions emit calendar dates at ms, us or ns precision.
        for field in {"in_date", "out_date", "fetch_date", "date", "pub_date"} & set(frame):
            values = pd.to_datetime(frame[field], errors="raise").astype("datetime64[ns]")
            if (values.notna() & values.ne(values.dt.normalize())).any():
                raise ValueError("intraday timestamp in calendar field")
            frame[field] = values
    return dict(id=revision["id"], sha256=revision["manifest_sha256"]), meta, tables


def check_tables(meta, tables, sessions, minimum=4000):
    dates = pd.DatetimeIndex(sessions)
    v, s = tables["stock_valuation"], tables["industry"]
    for frame in (v, s):
        if not frame.symbol.astype("string").str.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", na=False).all():
            raise ValueError("invalid symbol")
    if (
        len(dates) != meta["sessions"]
        or not dates.is_unique
        or not dates.is_monotonic_increasing
        or dates[0] != pd.Timestamp(meta["first"])
        or dates[-1] != pd.Timestamp(meta["through"])
        or v.date.isna().any()
        or v.duplicated(KEY).any()
        or not v.date.eq(v.pub_date).all()
        or not pd.DatetimeIndex(v.date.unique()).sort_values().equals(dates)
    ):
        raise ValueError("valuation calendar or duplicate keys")
    fields = ["market_cap", "pb_ratio", "pe_ttm", "dv_ttm", "turnover_ratio"]
    if (
        np.isinf(v[fields].to_numpy(dtype=float, na_value=np.nan)).any()
        or v.market_cap.le(0).any()
        or v.turnover_ratio.lt(0).any()
    ):
        raise ValueError("valuation values")
    s = s.sort_values(["symbol", "in_date"])
    next_start = s.groupby("symbol").in_date.shift(-1)
    observed_day = timestamp(meta["observed_at"]).astimezone(TZ).date()
    if (
        s.in_date.isna().any()
        or s.out_date.lt(s.in_date).any()
        or (next_start.notna() & (s.out_date.isna() | s.out_date.ge(next_start))).any()
        or s.industry_l1.fillna("").str.strip().eq("").any()
        or not s.fetch_date.eq(pd.Timestamp(observed_day)).all()
        or not s.source.fillna("").eq("SW").all()
    ):
        raise ValueError("membership intervals or receipt")
    # Count inclusive intervals without expanding each membership across the calendar.
    start = dates.searchsorted(s.in_date)
    stop = dates.searchsorted(s.out_date.fillna(pd.Timestamp.max), side="right")
    members = (
        np.bincount(start, minlength=len(dates) + 1) - np.bincount(stop, minlength=len(dates) + 1)
    ).cumsum()[:-1]
    counts = v.groupby("date").market_cap.count()
    if (
        min(members.min(), counts.min()) < minimum
        or members.min() != meta["minimum_members"]
        or counts.min() != meta["minimum_valuations"]
    ):
        raise ValueError("coverage outside contract")
    return pd.DataFrame({"members": members, "valuations": counts}, index=dates)


def attach_membership(prices, sectors):
    """Inclusive intervals with gaps preserved. No substitution of observation timestamps."""
    panel = pd.merge_asof(
        prices.sort_values("date"),
        sectors[["symbol", "industry_l1", "in_date", "out_date"]].sort_values("in_date"),
        left_on="date",
        right_on="in_date",
        by="symbol",
        direction="backward",
    )
    panel.loc[panel.date.gt(panel.out_date), "industry_l1"] = pd.NA
    return panel


def canonical(values):
    return values.astype("string").str.upper().str.replace(r"^(SH|SZ|BJ)\.(\d{6})$", r"\2.\1", regex=True)


def reconcile(lake, meta, tables, dates):
    daily = check_tables(meta, tables, dates)
    first, last = dates[0], dates[-1]
    stock = lake.read("stock_daily", first, last)
    prices = stock.loc[stock.adjust.eq("none"), KEY].copy()
    del stock
    prices["symbol"] = canonical(prices.symbol)
    if prices.duplicated(KEY).any() or not prices.groupby("date").size().index.equals(daily.index):
        raise ValueError("base price keys")
    sectors = tables["industry"].copy()
    sectors["symbol"] = canonical(sectors.symbol)
    v = tables["stock_valuation"]
    joined = attach_membership(prices, sectors).merge(
        v[KEY + ["market_cap", "pb_ratio", "pe_ttm"]], on=KEY, how="left", validate="1:1"
    )
    axis = joined.groupby("date")
    daily["quoted"] = axis.size()
    daily["matched_caps"] = axis.market_cap.count()
    daily["matched_industries"] = axis.industry_l1.count()
    daily["matched_pb"] = axis.pb_ratio.count()
    daily["matched_pe"] = axis.pe_ttm.count()
    valid = joined.industry_l1.notna()
    daily["broad_industry_weight"] = (
        joined.market_cap.where(valid, 0).groupby(joined.date).sum() / axis.market_cap.sum()
    )
    weights = lake.read("index_weight", str((daily.index[0] - pd.Timedelta(days=45)).date()), last)
    weights = weights.loc[canonical(weights.index_code).eq("000852.SH")].copy()
    weights["symbol"] = canonical(weights.symbol)
    if weights.empty or not np.isfinite(weights.weight).all() or weights.weight.lt(0).any():
        raise ValueError("index weights")
    w = weights.pivot(index="date", columns="symbol", values="weight").sort_index() / 100
    if w.sum(axis=1).gt(1.02).any():
        raise ValueError("index weight units")
    w = w.reindex(daily.index, method="ffill", tolerance=pd.Timedelta(days=45))
    w.index.name = "date"
    idx = w.stack(future_stack=True).reindex(pd.MultiIndex.from_frame(joined[KEY])).fillna(0)
    # Missing constituents keep zero contribution. Do not rescale the denominator.
    daily["index_matched_weight"] = idx.groupby(level=0).sum()
    daily["index_industry_weight"] = idx.where(valid.to_numpy(), 0).groupby(level=0).sum()
    daily["index_cap_weight"] = idx.where(joined.market_cap.notna().to_numpy(), 0).groupby(level=0).sum()
    old = lake.read("stock_valuation", first, last)
    old["symbol"] = canonical(old.symbol)
    raw_pub = old.pub_date
    if pd.api.types.is_numeric_dtype(raw_pub):
        raw_pub = raw_pub.astype("Int64").astype("string")
    pub = pd.to_datetime(raw_pub, format="mixed", errors="coerce")
    ok = old.market_cap.gt(0)
    for name, mask in {
        "base_positive_cap": ok,
        "base_undated": ok & pub.isna(),
        "base_later": ok & pub.gt(old.date),
        "base_eligible": ok & pub.le(old.date),
    }.items():
        daily[name] = old.loc[mask].groupby("date").symbol.nunique().reindex(daily.index, fill_value=0)
    # Raw values can agree even when their historical availability is unproved.
    unique = old.loc[ok & ~old.duplicated(KEY, keep=False), KEY + ["market_cap"]]
    paired = unique.merge(v.loc[v.market_cap.notna(), KEY + ["market_cap"]], on=KEY, validate="1:1")
    paired["same"] = np.isclose(paired.market_cap_x, paired.market_cap_y, rtol=1e-6, atol=0.01)
    daily["compared"] = paired.groupby("date").size().reindex(daily.index, fill_value=0)
    daily["agreed"] = paired.groupby("date").same.sum().reindex(daily.index, fill_value=0)
    daily["covered"] = (
        daily.matched_caps.ge(4000)
        & daily.broad_industry_weight.ge(0.90)
        & daily.index_industry_weight.ge(0.90)
        & daily.index_cap_weight.ge(0.90)
    )
    return daily


def main():
    with tempfile.TemporaryDirectory() as temp:
        cache = Path(temp) / "cache"
        root = os.environ["LAKE"]
        store = Store(root, cache)
        output = Store(os.environ["OUTPUT"], cache)
        if output.root == store.root or output.root.startswith(store.root + "/"):
            raise ValueError("source and destination must be separate")
        pointer, meta, tables = read_archive(store)
        lake = Lake(root, cache, snapshot=meta["base_snapshot"])
        now = datetime.now(TZ)
        closed, _ = lake.calendar(now)
        if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
            observed = timestamp(meta["observed_at"]).astimezone(TZ)
            if observed.strftime("%Y-%m") != now.strftime("%Y-%m") or meta["through"] not in closed[-5:]:
                raise ValueError("scheduled history revision is not current")
        days = [d for d in closed if meta["first"] <= d <= meta["through"]]
        if len(days) != 320 or lake.created > timestamp(meta["observed_at"]):
            raise ValueError("base calendar or receipt")
        daily = reconcile(lake, meta, tables, days)
        tail = int(daily.covered.iloc[::-1].cumprod().sum())
        ident = os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
        stage = Path(temp) / "stage"
        dest = stage / "history-audit" / pointer["id"] / ident
        dest.mkdir(parents=True)
        daily.to_csv(dest / "sessions.csv", index_label="date")
        receipt = dict(
            schema="history-audit/1",
            research_only=True,
            historical_reconstruction=True,
            pointer=pointer,
            metadata=meta,
            base_partitions=lake.partitions,
            checked_at=datetime.now(TZ).isoformat(),
            revision=os.environ["GITHUB_SHA"],
            minimum_matched_caps=int(daily.matched_caps.min()),
            comparable_caps=int(daily.compared.sum()),
            agreeing_caps=int(daily.agreed.sum()),
            covered_sessions=int(daily.covered.sum()),
            consecutive_sessions=tail,
            sessions_sha256=hashlib.sha256((dest / "sessions.csv").read_bytes()).hexdigest(),
        )
        save(dest / "receipt.json", receipt)
        save(
            dest / "review.md",
            f"""# 历史重建核对 · {meta["through"]}

仅用于历史研究。修订材料采集于 {meta["observed_at"]}。没有改写原始库或更新正式模型。

- 日历覆盖 {meta["first"]} 至 {meta["through"]}，共 {len(days)} 个交易日。
- 行业和市值联合覆盖通过 {receipt["covered_sessions"]} 天，尾部连续通过 {tail} 天。
- 与未复权行情匹配后，每天至少 {receipt["minimum_matched_caps"]} 只股票有正市值。
- 原库与重建市值可核对 {receipt["comparable_caps"]} 对，其中 {receipt["agreeing_caps"]} 对在容差内。
- 逐日见 sessions.csv。时间、单位、来源版本和文件校验值见 receipt.json。
""",
        )
        transfer(output, stage)
        if tail < 181:
            raise ValueError("insufficient joined coverage")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        import traceback

        frames = [
            f
            for f in traceback.extract_tb(exc.__traceback__)
            if Path(f.filename).name == "revision_check.py"
        ]
        if frames and os.environ.get("GITHUB_OUTPUT"):
            with Path(os.environ["GITHUB_OUTPUT"]).open("a") as out:
                print("phase=failed_L" + str(frames[-1].lineno), file=out)
        raise
