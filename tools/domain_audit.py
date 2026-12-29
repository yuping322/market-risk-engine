"""Inventory optional FullA partitions without making them required publication inputs."""

import argparse
import json
from pathlib import Path
import pandas as pd
from .fulla import Lake

PROJECTIONS = {
    "limit_data": "date symbol limit_type limit_times first_time last_time open_times",
    "limit_stats": "date limit_up_count limit_down_count break_upboard_count",
    "stock_suspend": "date symbol suspend_type resume_date",
    "margin_trading": "date symbol margin_balance margin_buy margin_repay",
    "etf_share_flow": "date etf_code fd_share ann_date",
    "etf_nav_premium": "date etf_code unit_nav ann_date",
    "dragon_tiger": "date symbol reason net_amount",
    "block_trade": "date symbol amount trade_count",
    "north_money": "date north_net_inflow south_net_inflow",
    "concept_member": "concept_code symbol include_date fetch_date",
    "etf_option_iv_surface": "date underlying_code atm_iv pcr_oi pcr_vol",
    "commodity_futures_daily": "date symbol close open_interest",
    "money_flow": "date symbol net_inflow",
}


def profile(frame, columns, sessions):
    missing = sorted(set(columns) - set(frame))
    result = {
        "fields_missing": missing,
        "rows": len(frame),
        "expected": len(sessions),
        "allowed": "unverified",
    }
    if missing or frame.empty:
        return dict(result, status="schema_gap" if missing else "empty")
    if "date" not in frame:
        return dict(result, status="snapshot_only")
    days = set(pd.to_datetime(frame.date).dt.strftime("%Y-%m-%d"))
    gaps = [d for d in sessions if d not in days]
    tail = 0
    for d in reversed(sessions):
        if d in gaps:
            break
        tail += 1
    counts = frame[columns].count().to_dict()
    return dict(
        result,
        available=len(set(sessions) & days),
        missing=gaps,
        continuous=tail,
        nonnull=counts,
        status="stale"
        if not tail
        else "partial"
        if gaps or min(counts.values()) < len(frame)
        else "observed",
    )


def inspect(lake, sessions, out):
    if not sessions or sorted(set(sessions)) != sessions:
        raise ValueError("calendar required")
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=False)
    info = {}
    for name, fields in PROJECTIONS.items():
        columns = fields.split()
        entry = {
            "declared": columns,
            "partition": name in lake.names,
            "allowed": "unverified",
            "status": "missing",
        }
        if name in lake.names:
            try:
                frame = lake.read(name, sessions[0], sessions[-1], projection=columns)
                entry.update(profile(frame, columns, sessions))
                frame.to_parquet(folder / (name + ".parquet"), index=False)
            except (ValueError, KeyError, OSError) as exc:
                entry.update(status="invalid", reason=str(exc))
        info[name] = entry
    report = {"snapshot": lake.id, "partitions": lake.partitions, "domains": info}
    (folder / "inventory.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("root", "cache", "calendar", "out"):
        p.add_argument("--" + k, required=True)
    p.add_argument("--snapshot")
    a = p.parse_args()
    inspect(Lake(a.root, a.cache, snapshot=a.snapshot), Path(a.calendar).read_text().split(), a.out)
