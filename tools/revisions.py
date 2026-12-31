"""Pin and authenticate the independent FullA historical reconstruction."""

from datetime import date, datetime, timezone
import json
import re
import pyarrow.parquet as pq
import pandas as pd
from market_risk_client import Store, timestamp

SOURCES = {"industry": "tushare.index_member_all", "stock_valuation": "tushare.daily_basic"}


def pin(store):
    archive = Store(store.root + "/history", store.cache)
    raw = archive.read("CURRENT.json", missing=True)
    if raw is None:
        return None
    ref = json.loads(raw)
    sid = ref["id"]
    if not re.fullmatch(r"snap_[0-9]{14}_[a-f0-9]{10}", sid):
        raise ValueError("invalid history ID")
    file = archive.fetch(f"releases/{sid}/manifest.json", ref["sha256"])
    doc = json.loads(file.read_bytes())
    meta = doc["metadata"]
    if (
        doc["status"] != "COMMITTED"
        or doc["snapshot_id"] != sid
        or meta["schema"] != "fulla-history/1"
        or meta["membership"] != "inclusive"
        or meta["cap_unit"] != "CNY"
        or meta["turnover_unit"] not in ("percentage_points", "ratio")
        or meta["historical_reconstruction"] is not True
        or not timestamp(meta["observed_at"]) <= timestamp(doc["created_at"]) <= datetime.now(timezone.utc)
        or date.fromisoformat(meta["first"]) > date.fromisoformat(meta["through"])
        or min(meta["minimum_members"], meta["minimum_valuations"]) < 4000
        or sorted(p["dataset"] for p in doc["partitions"]) != sorted(SOURCES)
    ):
        raise ValueError("incompatible history revision")
    return dict(id=sid, manifest_sha256=ref["sha256"], metadata=meta, partitions=doc["partitions"])


def read_frames(store, revision):
    meta = revision["metadata"]
    archive = Store(store.root + "/history/releases/" + revision["id"], store.cache)
    frames = {}
    for part in revision["partitions"]:
        name = part["dataset"]
        digest = meta["sha256"][name]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("invalid revision checksum")
        version = "v_" + digest[:24]
        base = f"canonical/dataset={name}/partition=all/version={version}"
        if part["path"] != base or part["partition_value"] != "all" or part["version_id"] != version:
            raise ValueError("invalid revision path")
        marker = archive.read(base + "/_COMMITTED").decode().strip()
        prov = json.loads(archive.read(base + "/provenance.json"))
        if (
            marker != digest
            or prov["checksum"] != digest
            or prov["dataset"] != name
            or prov["partition_value"] != "all"
            or prov["version_id"] != version
            or not prov["contract_version"].startswith("1.")
            or prov["source"] != SOURCES[name]
            or prov["source_ids"] != [SOURCES[name]]
            or prov["observed_at"] != meta["observed_at"]
            or prov["historical_reconstruction"] is not True
        ):
            raise ValueError("inconsistent history partition")
        frames[name] = pq.ParquetFile(archive.fetch(base + "/data.parquet", digest)).read().to_pandas()
    return frames


def load_history(store, revision, start, end):
    meta = revision["metadata"]
    frames = read_frames(store, revision)
    values = frames["stock_valuation"]
    counts = values.groupby("date").market_cap.count()
    if (
        len(counts) != meta["sessions"]
        or counts.min() != meta["minimum_valuations"]
        or str(counts.index[0].date()) != meta["first"]
        or str(counts.index[-1].date()) != meta["through"]
        or not values.date.eq(values.pub_date).all()
        or values.duplicated(["symbol", "date"]).any()
    ):
        raise ValueError("incomplete valuation revision")
    sectors = frames["industry"].sort_values(["symbol", "in_date"])
    next_start = sectors.groupby("symbol").in_date.shift(-1)
    if (
        sectors[["symbol", "industry_l1", "in_date"]].isna().any().any()
        or sectors.out_date.lt(sectors.in_date).any()
        or (next_start.notna() & (sectors.out_date.isna() | next_start.le(sectors.out_date))).any()
    ):
        raise ValueError("ambiguous membership history")
    # The independent archive has no per-row version. Its
    # manifest declares the input unit for the entire valuation partition.
    valuation = values.loc[values.date.between(start, end)].copy()
    if meta["turnover_unit"] == "ratio":
        valuation["turnover_ratio"] = pd.to_numeric(valuation["turnover_ratio"], errors="raise") * 100.0
    elif meta["turnover_unit"] != "percentage_points":
        raise ValueError("unknown history turnover unit")
    return dict(
        history_valuation=valuation,
        history_industry=sectors[["symbol", "industry_l1", "in_date", "out_date"]],
        history_range=(pd.Timestamp(meta["first"]), pd.Timestamp(meta["through"])),
    )
