"""Versioned external observations. No implicit downloads or forward filling."""

import hashlib
import json
import math
import sqlite3
from datetime import datetime, timezone, date
from pathlib import Path
from zoneinfo import ZoneInfo

UNITS = {
    "index": "points",
    "volatility": "points",
    "fx": "quote/base",
    "yield": "percent",
    "spread": "bp",
    "ratio": "fraction",
    "basis": "points",
    "commodity": "price",
    "etf": "shares",
    "margin": "CNY",
    "event": "event",
    "news": "event",
    "special": "CNY",
    "flow": "CNY",
}


def clock(v):
    t = datetime.fromisoformat(v)
    if not t.tzinfo:
        raise ValueError("explicit timezone required")
    return t.astimezone(timezone.utc)


def number(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ValueError("invalid numeric observation")
    return x


def fingerprint(obj):
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate(row):
    kind = row["kind"]
    if kind not in UNITS or row["unit"] != UNITS[kind]:
        raise ValueError("unsupported unit or domain")
    if not all(
        isinstance(row[k], str) and row[k].strip()
        for k in ("series", "source", "currency", "timezone", "date")
    ):
        raise ValueError("incomplete attribution")
    zone = ZoneInfo(row["timezone"])
    day = date.fromisoformat(row["date"])
    seen = clock(row["observed_at"])
    pub = clock(row["published_at"])
    if seen < pub:
        raise ValueError("receipt predates publication")
    if kind in ("event", "news"):
        if not row["event_id"] or row["state"] not in ("scheduled", "actual", "revised", "cancelled"):
            raise ValueError("invalid event state")
        if row["state"] in ("scheduled", "cancelled") and row.get("value") is not None:
            raise ValueError("premature actual")
        if "consensus" in row:
            number(row["consensus"])
        if row.get("value") is not None:
            number(row["value"])
    else:
        end = clock(row["as_of"])
        if end > pub or end.astimezone(zone).date() != day:
            raise ValueError("invalid market clock")
        v = number(row["value"])
        if kind in ("index", "fx", "commodity") and v <= 0:
            raise ValueError("nonpositive price")
        if kind in ("margin", "etf") and v < 0:
            raise ValueError("negative balance")
        if kind == "fx" and row["series"] != row["base"] + "/" + row["currency"]:
            raise ValueError("ambiguous fx direction")
        if kind in ("commodity", "basis") and not row.get("contract"):
            raise ValueError("instrument required")
        if kind == "spread" and not (row.get("tenor") and row.get("rating")):
            raise ValueError("spread specification required")
    return seen


def load_rows(path):
    result = json.loads(Path(path).read_text())
    if not isinstance(result, list):
        raise ValueError("expected JSON list")
    return result


def archive(source, store):
    records = load_rows(source)
    if not records:
        raise ValueError("empty batch")
    now = datetime.now(timezone.utc)
    with sqlite3.connect(store) as db:
        db.execute("CREATE TABLE IF NOT EXISTS records(digest TEXT PRIMARY KEY,received TEXT,body TEXT)")
        for row in records:
            if validate(row) > now:
                raise ValueError("future receipt")
            db.execute(
                "INSERT OR IGNORE INTO records VALUES(?,?,?)",
                (fingerprint(row), now.isoformat(), json.dumps(row, ensure_ascii=False, allow_nan=False)),
            )
        return {"added": db.total_changes, "batch": fingerprint(records), "received_at": now.isoformat()}


def visible(rows, cutoff):
    grouped = {}
    events = {}
    for row in rows:
        seen = validate(row)
        if seen > cutoff:
            continue
        if row["kind"] in ("event", "news"):
            events.setdefault((row["kind"], row["event_id"]), []).append(row)
            continue
        key = row["series"]
        versions = grouped.setdefault(key, {})
        prev = versions.get(row["date"])
        if prev:
            if seen == clock(prev["observed_at"]) and prev != row:
                raise ValueError("conflicting observations")
            if seen <= clock(prev["observed_at"]):
                continue
        versions[row["date"]] = row
    return grouped, events


def series_change(row, prev):
    kind = row["kind"]
    if not prev:
        return {"reason": "no_prior"}
    for key in (
        "source",
        "currency",
        "kind",
        "unit",
        "timezone",
        "tenor",
        "rating",
        "contract",
        "definition",
    ):
        if prev.get(key) != row.get(key):
            return {"reason": "roll" if key == "contract" else "definition_break"}
    if row.get("prior_date") != prev["date"]:
        return {"reason": "calendar_gap"}
    v, p = row["value"], prev["value"]
    if kind == "margin" and (
        not row.get("venues")
        or any(set(t["venues"]) != set(t["expected_venues"]) for t in (prev, row))
        or set(prev["venues"]) != set(row["venues"])
    ):
        return {"reason": "venue_gap"}
    if kind == "etf":
        if not all(k in row for k in ("split_factor", "nav", "distribution")):
            return {"reason": "missing_adjustment"}
        factor = number(row["split_factor"])
        nav = number(row["nav"])
        if factor <= 0 or nav <= 0 or number(row["distribution"]) < 0:
            raise ValueError("invalid ETF adjustment")
        return {
            "adjusted_share_change": v - p * factor,
            "estimated_subscription": (v - p * factor) * nav,
            "cash_flow": row.get("cash_flow"),
        }
    if kind in ("index", "commodity", "fx"):
        return {"return": v / p - 1}
    if kind == "yield":
        return {"change_bp": (v - p) * 100}
    return {"change": v - p}


def event_review(rows):
    versions = sorted(
        rows, key=lambda r: (clock(r["observed_at"]), clock(r["published_at"]), fingerprint(r))
    )
    current = versions[-1]
    first = next((r for r in versions if r["state"] == "actual"), None)
    estimates = [
        r
        for r in versions
        if first
        and "consensus" in r
        and r["state"] == "scheduled"
        and clock(r["observed_at"]) < clock(first["published_at"])
    ]
    surprise = None
    if (
        estimates
        and first.get("value") is not None
        and estimates[-1].get("measure") == first.get("measure")
        and first.get("measure")
    ):
        surprise = first["value"] - estimates[-1]["consensus"]
    return {
        "current": current,
        "first": first,
        "surprise": surprise,
        "sources": sorted({r["source"] for r in rows}),
        "versions": len(rows),
        "association_only": True,
    }


def snapshot(rows, cutoff, requests):
    groups, events = visible(rows, cutoff)
    output = {}
    for req in requests:
        key = req["series"]
        series = groups.get(key, {})
        if not req.get("supported", True):
            output[key] = {"status": "unsupported"}
            continue
        if not series:
            output[key] = {"status": "missing"}
            continue
        history = [series[d] for d in sorted(series)]
        row = history[-1]
        age = (cutoff - clock(row["as_of"])).total_seconds() / 3600
        change = series_change(row, history[-2] if len(history) > 1 else None)
        status = "stale" if age > number(req["max_hours"]) else "partial" if "reason" in change else "ok"
        output[key] = {
            "status": status,
            "age_hours": age,
            "observation": row,
            "digest": fingerprint(row),
            "history_n": len(history),
            "delta": change if status != "stale" else None,
        }
    return {
        "cutoff": cutoff.isoformat(),
        "series": output,
        "events": [event_review(events[k]) for k in sorted(events)],
    }


def context(plan, output, source=None, store=None):
    if bool(source) == bool(store):
        raise ValueError("choose one source")
    cfg = json.loads(Path(plan).read_text())
    cuts = [clock(v) for v in cfg["cutoffs"]]
    if len({r["series"] for r in cfg["series"]}) != len(cfg["series"]):
        raise ValueError("duplicate series")
    if store and any(t > datetime.now(timezone.utc) for t in cuts):
        raise ValueError("future cutoff")
    if not cuts or len(set(cuts)) != len(cuts):
        raise ValueError("invalid cutoffs")
    if store:
        with sqlite3.connect(Path(store).resolve().as_uri() + "?mode=ro", uri=True) as db:
            saved = db.execute("SELECT digest,received,body FROM records ORDER BY digest").fetchall()
        rows = []
        for digest, ts, body in saved:
            r = json.loads(body)
            if fingerprint(r) != digest:
                raise ValueError("modified archive")
            rows.append((clock(ts), r))
    else:
        rows = [(validate(r), r) for r in load_rows(source)]
    result = [snapshot([r for ts, r in rows if ts <= cut], cut, cfg["series"]) for cut in cuts]
    with Path(output).open("x") as f:
        json.dump(
            {"mode": "receipt" if store else "replay", "snapshots": result},
            f,
            ensure_ascii=False,
            allow_nan=False,
            indent=2,
        )
    return {"cutoffs": len(cuts), "digest": fingerprint(result), "research_only": True}
