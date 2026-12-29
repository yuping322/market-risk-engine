"""Bounded, checksum-verified FullA canonical reader. No provider or write path."""

import json
import re
from datetime import timedelta
import pandas as pd
import pyarrow.parquet as pq
from market_risk_client import Store, sha, timestamp
from .qdata_panel import normalize

FIELDS = {
    "stock_daily": "date symbol adjust change_pct amount turnover_rate open close high low pre_close",
    "stock_valuation": "date symbol pub_date market_cap pb_ratio pe_ttm dv_ttm turnover_ratio",
    "industry": "symbol fetch_date industry_l1",
    "fina_indicator": "symbol pub_date report_date roe netprofit_yoy assets_turn assets_turnover debt_to_assets ocf_to_profit",
    "index_daily": "date index_code close",
    "index_weight": "date index_code symbol weight",
    "money_flow": "date symbol net_inflow",
    "stk_limit_price": "date symbol limit_up_price limit_down_price",
    "trading_calendar": "date is_trading_day",
}


class Lake:
    def __init__(self, root, cache):
        self.store = Store(root, cache)
        self.id = self.store.read("snapshots/CURRENT").decode().strip()
        if not re.fullmatch("snap_[0-9]{14}_[a-f0-9]{10}", self.id):
            raise ValueError("invalid snapshot ID")
        self.doc = json.loads(self.store.read("snapshots/" + self.id + ".json"))
        if self.doc["snapshot_id"] != self.id or self.doc["status"] != "COMMITTED":
            raise ValueError("uncommitted source")
        self.created = timestamp(self.doc["created_at"])
        self.names = {p["dataset"] for p in self.doc["partitions"]}

    def read(self, name, start=None, end=None):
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
            marker = self.store.read(base + "/_COMMITTED").decode().strip()
            prov = json.loads(self.store.read(base + "/provenance.json"))
            if (
                marker != prov["checksum"]
                or version != "v_" + marker[:24]
                or prov["dataset"] != name
                or prov["partition_value"] != year
            ):
                raise ValueError("inconsistent partition")
            path = self.store.fetch(base + "/data.parquet", marker)
            columns = pq.read_schema(path).names
            frame = (
                pq.ParquetFile(path)
                .read(columns=[c for c in FIELDS[name].split() if c in columns])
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
        return closed, sessions[len(closed)]

    def panels(self, sessions, folder, with_index=True):
        if len(sessions) < 433:
            raise ValueError("insufficient warmup calendar")
        start, end = sessions[-433], sessions[-1]
        tables = {}
        for name in FIELDS:
            if name == "trading_calendar" or (name == "index_weight" and not with_index):
                continue
            if name in ("money_flow", "stk_limit_price") and name not in self.names:
                continue
            lower = start
            if name in ("fina_indicator", "industry", "index_weight"):
                lower = str((pd.Timestamp(start) - pd.Timedelta(days=550)).date())
            frame = self.read(name, lower, end)
            if "symbol" in frame:
                frame["symbol"] = (
                    frame.symbol.astype("string")
                    .str.upper()
                    .str.replace(r"^(SH|SZ|BJ)\.(\d{6})$", r"\2.\1", regex=True)
                )
            if "index_code" in frame:
                frame["index_code"] = (
                    frame.index_code.astype("string")
                    .str.upper()
                    .str.replace(r"^(SH|SZ)\.(\d{6})$", r"\2.\1", regex=True)
                )
            if name == "fina_indicator" and "assets_turnover" in frame and "assets_turn" not in frame:
                frame = frame.rename(columns={"assets_turnover": "assets_turn"})
            tables[name] = frame
        stock = tables["stock_daily"]
        if "change_pct" not in stock or stock.change_pct.isna().any():
            if "pre_close" not in stock:
                raise ValueError("missing adjusted daily changes")
            stock["change_pct"] = stock.get("change_pct", pd.Series(index=stock.index, dtype=float)).fillna(
                100 * (stock.close / stock.pre_close - 1)
            )
        if not stock.date.dt.strftime("%Y-%m-%d").isin(sessions).all():
            raise ValueError("unexpected market sessions")
        weights = tables.pop("index_weight", None)
        self.short_industry = False
        result = {}
        for key in ["broad", "csi1000"] if with_index else ["broad"]:
            if key == "csi1000":
                tables.update(index_weight=weights, universe="000852.SH")
            q = normalize(tables, "000300.SH", 100)
            if sorted(q.date.dt.strftime("%Y-%m-%d").unique()) != sessions[-432:]:
                raise ValueError("incomplete daily coverage")
            if with_index and q.groupby("date").cap.count().tail(181).min() < 4000:
                raise ValueError("partial FullA valuations")
            subset = q[q.weight > 0]
            sector = subset.weight.where(subset.industry.notna(), 0).groupby(subset.date).sum().tail(181)
            if len(sector) < 181 or sector.min() < 0.90:
                self.short_industry = True
            target = folder / (key + ".parquet")
            q.to_parquet(target, index=False, compression="zstd")
            result[key] = (target, sha(target))
            del q
        return result
