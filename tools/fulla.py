"""Bounded, checksum-verified FullA canonical reader. No provider or write path."""

import hashlib
from io import BytesIO
import json
import re
import subprocess
import tempfile
from pathlib import Path
from datetime import timedelta
import pandas as pd
import pyarrow.parquet as pq
from market_risk_client import Store, sha, timestamp
from .qdata_panel import contract, normalize
from .revisions import pin, load_history

WARMUP = 252
DISPLAY = 180
LONG_HISTORY = 252 + 5 - 1


FIELDS = {
    "stock_daily": "date symbol adjust change_pct amount turnover_rate open close high low pre_close",
    "stock_valuation": "date symbol pub_date market_cap pb_ratio pe_ttm dv_ttm turnover_ratio _unit_version",
    "industry": "symbol fetch_date industry_l1 in_date out_date is_new",
    "fina_indicator": "symbol pub_date report_date roe netprofit_yoy assets_turn assets_turnover debt_to_assets ocf_to_profit",
    "index_daily": "date index_code close",
    "index_weight": "date index_code symbol weight",
    "money_flow": "date symbol net_inflow",
    "stk_limit_price": "date symbol limit_up_price limit_down_price",
    "trading_calendar": "date is_trading_day",
}


class PendingSource(ValueError):
    """A verified, older receipt can defer an early probe only."""


class Lake:
    def __init__(self, root, cache, *, snapshot=None, include_history=True):
        self.store = Store(root, cache)
        self.id = self.store.read("snapshots/CURRENT").decode().strip() if snapshot is None else snapshot
        if not re.fullmatch("snap_[0-9]{14}_[a-f0-9]{10}", self.id):
            raise ValueError("invalid snapshot ID")
        self.doc = json.loads(self.store.read("snapshots/" + self.id + ".json"))
        if self.doc["snapshot_id"] != self.id or self.doc["status"] != "COMMITTED":
            raise ValueError("uncommitted source")
        self.created = timestamp(self.doc["created_at"])
        self.history = pin(self.store) if include_history and snapshot is None else None
        self.partitions = {}
        self.names = {p["dataset"] for p in self.doc["partitions"]}

    def prefetch(self, start, earlier, end, with_index):
        """Batch immutable object downloads, retaining normal verification in read()."""
        if not getattr(getattr(self, "store", None), "remote", False):
            return
        keys = []
        for part in self.doc["partitions"]:
            name = part["dataset"]
            if (
                name not in FIELDS
                or name == "trading_calendar"
                or (name == "index_weight" and not with_index)
            ):
                continue
            first = earlier if name in ("industry", "fina_indicator", "index_weight") else start
            year = part["partition_value"]
            version = part["version_id"]
            if year != "all" and not first[:4] <= year[:4] <= end[:4]:
                continue
            if not re.fullmatch(r"all|[0-9]{4}", year) or not re.fullmatch("v_[0-9a-f]{24}", version):
                raise ValueError("invalid partition identity")
            base = f"canonical/dataset={name}/partition={year}/version={version}"
            if part["path"] != base:
                raise ValueError("unexpected partition path")
            keys.extend(
                base + "/" + filename
                for filename in ("_COMMITTED", "provenance.json", "data.parquet", "field_state.parquet")
            )
        if not keys:
            return
        if not hasattr(self, "mirror"):
            self.store.cache.mkdir(parents=True, exist_ok=True)
            self.mirror = Store(tempfile.mkdtemp(dir=self.store.cache))
        with tempfile.TemporaryDirectory(dir=self.store.cache) as temp:
            listing = Path(temp) / "keys"
            listing.write_text("\n".join(sorted(set(keys))) + "\n")
            # A missing optional pool object must not block the other pool.
            # Files absent from the mirror are retried via the original store.
            subprocess.run(
                [
                    "rclone",
                    "copy",
                    self.store.root,
                    self.mirror.root,
                    "--files-from-raw",
                    str(listing),
                    "--no-traverse",
                    "--transfers",
                    "4",
                    "--checkers",
                    "6",
                    "--retries",
                    "1",
                    "--immutable",
                ],
                check=False,
            )

    def read(self, name, start=None, end=None, *, projection=None):
        fields = projection or FIELDS[name].split()
        frames = []
        for p in self.doc["partitions"]:
            if p["dataset"] != name:
                continue
            year, version = p["partition_value"], p["version_id"]
            if year != "all" and start and not start[:4] <= year[:4] <= end[:4]:
                continue
            base = f"canonical/dataset={name}/partition={year}/version={version}"
            if p["path"] != base:
                raise ValueError("unexpected partition path")
            reader = self.store
            if hasattr(self, "mirror") and all(
                self.mirror.path(base + "/" + key).is_file()
                for key in ("_COMMITTED", "provenance.json", "data.parquet")
            ):
                reader = self.mirror
            marker = reader.read(base + "/_COMMITTED").decode().strip()
            prov = json.loads(reader.read(base + "/provenance.json"))
            if (
                marker != prov["checksum"]
                or version != "v_" + marker[:24]
                or prov["dataset"] != name
                or prov["partition_value"] != year
            ):
                raise ValueError("inconsistent partition")
            if name != "trading_calendar":
                if prov.get("source") != "fulla.parquet" or (
                    "source_ids" in prov and prov["source_ids"] != ["fulla.parquet"]
                ):
                    raise ValueError("unknown or mixed partition source")
                if str(prov.get("contract_version", "")).split(".")[0] != "1":
                    raise ValueError("unknown upstream contract")
            key = f"{name}/{year}"
            if self.partitions.get(key, {}).get("sha256", marker) != marker:
                raise ValueError("ambiguous partition version")
            self.partitions[key] = dict(
                sha256=marker,
                version=version,
                source=prov.get("source"),
                contract=prov.get("contract_version"),
                state=prov.get("provenance_state"),
            )
            path = reader.fetch(base + "/data.parquet", marker)
            columns = pq.read_schema(path).names
            if name != "trading_calendar" and "source_ids" not in prov:
                if (
                    self.doc.get("metadata", {}).get("source") != "FullA"
                    or prov.get("provenance_state") != "UNKNOWN_LEGACY"
                    or prov.get("version_id") != version
                ):
                    raise ValueError("unidentified legacy partition")
                raw = reader.read(base + "/field_state.parquet")
                legacy_fields(raw, columns)
                self.partitions[key]["field_state_sha256"] = hashlib.sha256(raw).hexdigest()
            frame = (
                pq.ParquetFile(path)
                .read(columns=[c for c in columns if c in fields or c.removesuffix("_unit") in fields])
                .to_pandas()
            )
            if start and "date" in frame:
                frame["date"] = pd.to_datetime(frame.date.astype(str), format="mixed")
                frame = frame[frame.date.between(start, end)]
            frames.append(frame)
        if not frames:
            raise ValueError("missing dataset " + name)
        return pd.concat(frames, ignore_index=True).drop_duplicates()

    def calendar(self, now):
        frame = self.read("trading_calendar")
        flags = frame.is_trading_day.astype(str).str.lower()
        if not flags.isin(["1", "true", "1.0", "0", "false", "0.0"]).all():
            raise ValueError("invalid calendar flag")
        opened = flags.isin(["1", "true", "1.0"])
        days = pd.to_datetime(frame.date.astype(str), format="mixed")
        if days.isna().any() or opened.groupby(days).nunique().gt(1).any():
            raise ValueError("ambiguous calendar dates")
        sessions = sorted(set(days[opened & (days.dt.weekday < 5)].dt.strftime("%Y-%m-%d")))
        cutoff = (now if now.hour >= 16 else now - timedelta(days=1)).date().isoformat()
        closed = [s for s in sessions if s <= cutoff]
        if not closed or len(closed) == len(sessions) or self.created > now:
            raise ValueError("unconfirmed exchange calendar or future source")
        self.last_session = sessions[-1]
        return closed, sessions[len(closed)]

    def confirm(self, day, now):
        """Require an actual FullA publish receipt for this pinned, committed snapshot."""
        from .brief import TZ
        from datetime import datetime

        doc = json.loads(self.store.read("manifest.json"))
        receipt = doc["routine"]
        through = receipt["through"]
        close = datetime.fromisoformat(through + "T15:00:00").replace(tzinfo=TZ)
        if (
            self.store.read("snapshots/CURRENT").decode().strip() != self.id
            or doc["v2_snapshot_id"] != self.id
            or receipt["snapshot"] != self.id
            or any(receipt.get(flag) or doc.get(flag) for flag in ("preview", "dry_run", "skipped"))
            or not self.created <= timestamp(doc["updated_at_utc"]) <= now
        ):
            raise ValueError("unconfirmed publication")
        if close.date().isoformat() != through or through > day or self.created < close:
            raise ValueError("wrong source session")
        for name in ("stock_daily", "index_daily", "stock_valuation"):
            entry = receipt["coverage"][name]
            if (
                entry["latest"] != through
                or type(entry["rows"]) is not int
                or entry["rows"] <= 0
                or entry["state"] not in ("checked", "ok")
            ):
                raise ValueError("missing closing data")
        if through < day:
            raise PendingSource("upstream not yet current")
        return doc["updated_at_utc"]

    def panels(self, sessions, folder, with_index=True, *, days=LONG_HISTORY):
        if not isinstance(days, int) or days < DISPLAY:
            raise ValueError("need at least 180 research sessions")
        sessions = list(sessions[-(days + WARMUP + 1) :])
        if len(sessions) < DISPLAY + WARMUP + 1:
            raise ValueError("insufficient warmup calendar")
        if sessions != sorted(set(sessions)):
            raise ValueError("duplicate or unsorted exchange sessions")
        self.partitions = {k: v for k, v in self.partitions.items() if k.startswith("trading_calendar/")}
        self.panel_quality, self.short_industry_by_pool, self.pool_errors = {}, {}, {}
        self.analysis_days_by_pool = {}
        start, end = sessions[0], sessions[-1]
        tables = {}
        earlier = str((pd.Timestamp(start) - pd.Timedelta(days=550)).date())
        self.prefetch(start, earlier, end, with_index)
        for name in FIELDS:
            if name in ("trading_calendar", "index_weight"):
                continue
            if name in ("money_flow", "stk_limit_price") and name not in self.names:
                continue
            frame = self.read(name, earlier if name in ("fina_indicator", "industry") else start, end)
            if name == "fina_indicator" and "assets_turnover" in frame and "assets_turn" not in frame:
                frame = frame.rename(columns={"assets_turnover": "assets_turn"})
            tables[name] = frame
        stock = tables["stock_daily"]
        index = tables["index_daily"]
        bench = index[index.index_code.str.upper().isin(["000300.SH", "SH.000300"])]
        # A short prefix is recoverable. Never compact over an interior hole.
        first = max(stock.date.min(), bench.date.min())
        sessions = [d for d in sessions if pd.Timestamp(d) >= first]
        self.analysis_days = len(sessions) - WARMUP - 1
        if self.analysis_days < DISPLAY:
            raise ValueError("insufficient warmup data")
        for series in (stock.date, bench.date):
            observed = sorted(series.drop_duplicates().dt.strftime("%Y-%m-%d"))
            if [day for day in observed if day >= sessions[0]] != sessions:
                raise ValueError("incomplete daily coverage")
        tables["index_daily"] = index[index.date >= sessions[0]]
        history = getattr(self, "history", None)
        if history and history["metadata"]["first"] <= end and history["metadata"]["through"] >= start:
            tables.update(load_history(self.store, history, start, end))
        result = {}
        for key in ["broad", "csi1000"] if with_index else ["broad"]:
            try:
                if key == "csi1000":
                    tables.update(
                        index_weight=self.read("index_weight", earlier, end), universe="000852.SH"
                    )
                q = normalize(tables, "000300.SH", 100, source="fulla")
                if sorted(q.date.drop_duplicates().dt.strftime("%Y-%m-%d")) != sessions[1:]:
                    raise ValueError("incomplete daily coverage")
                quality = coverage(q, self.analysis_days)
                if "history_range" in tables:
                    quality.update(history_revision=history, **q.attrs["repaired"])
                if with_index:
                    counts = q.cap.gt(0).groupby(q.date).sum().tail(self.analysis_days + 1)
                    quality["valuation_gaps"] = [str(day.date()) for day in counts.index[counts.lt(4000)]]
                    quality["min_valuation_count"] = int(counts.min())
                quality.update(
                    snapshot=self.id,
                    created=self.created.isoformat(),
                    pool=key,
                    clock="published_date_only",
                    actual_receipts=False,
                    contract=contract("fulla", 100),
                    partitions=self.partitions.copy(),
                    calendar_sha256=hashlib.sha256("\n".join(sessions).encode()).hexdigest(),
                    requested_days=days,
                    calendar_analysis_days=self.analysis_days,
                    display_days=DISPLAY,
                    warmup_days=WARMUP,
                    raw_sessions=len(sessions),
                    start=sessions[0],
                    through=end,
                    turnover_sources=q.turnover_source.value_counts().to_dict(),
                )
                target = folder / (key + ".parquet")
                q.to_parquet(target, index=False, compression="zstd")
                del q
                quality["sha256"] = sha(target)
                target.with_suffix(".source.json").write_text(json.dumps(quality, allow_nan=False))
                result[key] = (target, quality["sha256"])
                self.panel_quality[key] = quality
                self.analysis_days_by_pool[key] = quality["analysis_days"]
                self.short_industry_by_pool[key] = quality["short_industry"]
            except (ValueError, KeyError, FileNotFoundError) as error:
                self.pool_errors[key] = str(error)
                last_error = error
        self.short_industry = any(self.short_industry_by_pool.values())
        if not result:
            raise ValueError("no usable panels") from last_error
        return result


def coverage(q, days):
    """Zero-weight gaps must survive aggregation. Never renormalize missing members."""
    axis = q.date.drop_duplicates().sort_values().tail(days + 1)
    subset = q.loc[(q.weight > 0) & q.date.ge(axis.iloc[0])]
    fields = {
        "industry": subset.industry.notna(),
        "valuation": subset.cap.gt(0) & subset.pb.notna(),
        "financial": subset.roe.notna() & subset.netprofit_yoy.notna(),
        "benchmark": subset.r.notna() & subset.market.notna(),
        "turnover": subset.turnover.notna(),
    }
    history = pd.DataFrame(
        {
            k: subset.weight.where(mask, 0).groupby(subset.date).sum().reindex(axis, fill_value=0)
            for k, mask in fields.items()
        }
    )
    missing = history.industry.lt(0.90)
    # Preceding exposures need one additional day. Never splice across gaps
    # or borrow a later membership snapshot to backfill the earlier period.
    contiguous = int((~missing).iloc[::-1].cumprod().sum())
    eligible = max(0, contiguous - 1)
    history.index = history.index.strftime("%Y-%m-%d")
    return dict(
        short_industry=eligible < min(days, DISPLAY),
        analysis_days=eligible,
        short_history=eligible < LONG_HISTORY,
        missing_long_sessions=max(0, LONG_HISTORY - eligible),
        industry_gap_sessions=int(missing.sum()),
        first_industry_gap=next(iter(history.index[missing]), None),
        coverage_by_session=history.round(6).to_dict("index"),
    )


def legacy_fields(payload, columns):
    # Older FullA writer ca6b179 emitted one source record per physical column.
    frame = pq.ParquetFile(BytesIO(payload)).read(columns=["field", "state", "source_id"]).to_pandas()
    if (
        frame.empty
        or not {"field", "state", "source_id"} <= set(frame)
        or frame.isna().any().any()
        or frame.field.duplicated().any()
        or set(frame.field) != set(columns)
        or not frame.source_id.eq("fulla.parquet").all()
        or not frame.state.eq("UNKNOWN_LEGACY").all()
    ):
        raise ValueError("incomplete or mixed legacy field sources")
