"""Offline observation ledger for a trusted mirror of the joint release store."""

import argparse
import csv
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from market_risk_client import Store, open_client, sha, timestamp, validate_index
from .products import gate

TZ = ZoneInfo("Asia/Shanghai")
POOLS = ("broad", "csi1000")
ERRORS = (ValueError, OSError, LookupError, TypeError, AttributeError, ArithmeticError)


def simulated(record):
    return any(record.get(key) for key in ("simulated", "synthetic", "backfill", "preview", "fixture"))


def check(store, item):
    meta = json.loads(store.fetch(item["path"], item["sha256"]).read_bytes())
    day = item["day"]
    published = timestamp(item["published_at"]).astimezone(TZ)
    known = timestamp(meta["known_at"])
    close = datetime.fromisoformat(day + "T15:00:00").replace(tzinfo=TZ)
    if published.date() != close.date() or not close <= known <= published < timestamp(meta["valid_until"]):
        raise ValueError("late or invalid publication")
    if (
        simulated(meta)
        or simulated(item)
        or meta["mode"] != "daily"
        or meta.get("event") not in {"schedule", "repository_dispatch"}
        or meta.get("repository") != "yuping322/market-risk-engine"
        or not re.fullmatch(r"[1-9]\d*", meta.get("workflow_run") or "")
        or not re.fullmatch(f"daily-{day}-{meta['workflow_run']}-[1-9][0-9]*", item["id"])
        or not re.fullmatch("snap_[0-9]{14}_[a-f0-9]{10}", meta["source"])
    ):
        raise ValueError("missing automated FullA evidence")
    if set(meta["inputs"]) != set(POOLS) or len(set(meta["inputs"].values())) != 2:
        raise ValueError("two distinct panels required")
    for path, digest in meta["files"].items():
        store.fetch(path, digest)
    versions = {}
    for pool in POOLS:
        quality = meta["quality"][pool]
        if (
            simulated(quality)
            or quality["pool"] != pool
            or quality["through"] != day
            or quality["snapshot"] != meta["source"]
            or quality["sha256"] != meta["inputs"][pool]
            or quality["contract"]["source"] != "fulla"
            or quality["short_industry"]
            or not quality["partitions"]
            or not close <= timestamp(quality["created"]) <= known
        ):
            raise ValueError("invalid source receipt")
        client = open_client(store.root, release_id=item["id"], universe=pool)
        obs = client.load(item, "market", historical=True)
        risk = client.load(item, "risk", historical=True)
        if (
            simulated(obs)
            or simulated(risk["extensions"])
            or obs["clock"] != "computed_at"
            or any(timestamp(d["as_of"]) != close for d in (risk, obs))
        ):
            raise ValueError("simulated clock or wrong close")
        gate(obs, risk)
        versions[pool] = [meta["runtime"][pool], quality["contract"], risk["extensions"]["model"]]
    version = hashlib.sha256(json.dumps(versions, sort_keys=True).encode()).hexdigest()
    return dict(
        status="ok",
        published_at=published.isoformat(),
        minutes_after_close=(published - close).total_seconds() / 60,
        version=version,
        valid_until=meta["valid_until"],
    )


def review(root, calendar, as_of=None):
    store = Store(root)
    if store.remote:
        raise ValueError("local mirror required")
    now = datetime.now(timezone.utc)
    cutoff = timestamp(as_of) if as_of else now
    calendar_hash = sha(calendar)
    with Path(calendar).open(encoding="utf-8-sig", newline="") as stream:
        dates = [date.fromisoformat(r["date"]).isoformat() for r in csv.DictReader(stream)]
    if (
        not dates
        or dates != sorted(set(dates))
        or cutoff > now
        or dates[-1] > cutoff.astimezone(TZ).date().isoformat()
    ):
        raise ValueError("ordered historical session calendar required")
    raw = store.read("CURRENT.json")
    index = json.loads(raw)
    validate_index(index)
    by_day = {i["day"]: i for i in index["releases"] if timestamp(i["published_at"]) <= cutoff}
    sessions = set(dates)
    if any(dates[0] <= day <= dates[-1] and day not in sessions for day in by_day):
        raise ValueError("release missing from calendar")
    rows = []
    streak = 0
    previous = None
    for day in dates:
        item = by_day.get(day)
        row = dict(day=day, status="missing")
        if item:
            row["id"] = item["id"]
            try:
                row.update(check(store, item))
            except ERRORS as exc:
                row.update(status="invalid", reason=str(exc))
        if row["status"] != "ok" or row.get("version") != previous:
            streak = 0
        if row["status"] == "ok":
            streak += 1
        previous = row.get("version")
        rows.append(row)
    if store.read("CURRENT.json") != raw or sha(calendar) != calendar_hash:
        raise ValueError("index or calendar changed during review")
    cross_month = bool(streak and dates[-streak][:7] != dates[-1][:7])
    current = bool(streak and max(by_day) == dates[-1] and cutoff < timestamp(rows[-1]["valid_until"]))
    return dict(
        schema="mre-service-review/1",
        status="ok" if streak >= 20 and cross_month and current else "pending",
        research_only=True,
        as_of=cutoff.isoformat(),
        calendar_sha256=calendar_hash,
        index_sha256=hashlib.sha256(raw).hexdigest(),
        expected=len(rows),
        published=sum("id" in r for r in rows),
        verified=sum(r["status"] == "ok" for r in rows),
        consecutive=streak,
        cross_month=cross_month,
        current=current,
        days=rows,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True)
    parser.add_argument("--calendar", required=True)
    parser.add_argument("--as-of")
    parser.add_argument("--out")
    args = parser.parse_args()
    try:
        result = review(args.store, args.calendar, args.as_of)
    except ERRORS as exc:
        result = dict(status="fail", reason=str(exc))
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        with Path(args.out).open("x", encoding="utf8") as stream:
            stream.write(text + "\n")
    print(text)
    return {"ok": 0, "pending": 2, "fail": 1}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
