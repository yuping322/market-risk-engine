"""Frozen 90-day protocol. No backfilled decisions, trading or exposure sizing."""

from datetime import date, datetime, time
import json
from pathlib import Path
from zoneinfo import ZoneInfo
from .context import clock, fingerprint, number, load_rows

TZ = ZoneInfo("Asia/Shanghai")
START, END = date(2027, 1, 4), date(2027, 4, 3)


def stats(rows, key):
    eligible = [row for row in rows if row.get(key) is not None and row.get("event") is not None]
    a, b, c, d = [
        sum(x[key] == signal and x["event"] == actual for x in eligible)
        for signal, actual in ((True, True), (True, False), (False, True), (False, False))
    ]
    return dict(
        n=len(eligible),
        tp=a,
        fp=b,
        fn=c,
        tn=d,
        recall=a / (a + c) if a + c else None,
        precision=a / (a + b) if a + b else None,
    )


def score(records, sessions, cutoff, decisions=(), registration=None):
    dates = [date.fromisoformat(s) for s in sessions]
    if sorted(set(dates)) != dates or not dates:
        raise ValueError("invalid session calendar")
    lookup = {d: i for i, d in enumerate(dates)}
    seen = {}
    decisions_by_day = {}
    for entry in records:
        if entry["mode"] != "schedule":
            continue
        at = clock(entry["observed_at"])
        if at > cutoff:
            continue
        data = entry["report"]
        if entry["digest"] != fingerprint(data):
            raise ValueError("invalid receipt digest")
        if (
            data["status"] != "index_only"
            or data["source"] != "Tencent"
            or data["schema"] != "index-brief/1"
        ):
            continue
        day = date.fromisoformat(data["day"])
        if day not in lookup:
            raise ValueError("calendar mismatch")
        checked = clock(data["checked_at"])
        if not datetime.combine(day, time(15), TZ) <= checked <= at:
            raise ValueError("bad report clock")
        i = lookup[day]
        if i not in seen or at < seen[i][0]:
            indices = data["indices"]
            seen[i] = (
                at,
                number(indices["sh000852"]["5"]),
                number(indices["sh000300"]["5"]),
                entry["digest"],
            )
        elif at == seen[i][0] and entry["digest"] != seen[i][3]:
            raise ValueError("ambiguous first receipt")
    for entry in decisions:
        day = date.fromisoformat(entry["day"])
        at = clock(entry["observed_at"])
        key = entry["group"]
        if key not in ("C", "D") or type(entry["signal"]) is not bool:
            raise ValueError("bad decision")
        if at > cutoff or day not in lookup:
            continue
        if key == "D" and (
            not registration
            or entry["trial"] != registration["trial"]
            or at <= clock(registration["registered_at"])
        ):
            continue
        pair = (lookup[day], key)
        if pair not in decisions_by_day or at < decisions_by_day[pair][0]:
            decisions_by_day[pair] = (at, entry["signal"], entry["digest"])
    rows = []
    origin = None
    for i, t in enumerate(dates[:-1]):
        session = dates[i + 1]
        if not START <= session <= END:
            continue
        deadline = datetime.combine(session, time(9, 30), TZ)
        if deadline > cutoff:
            continue
        record = seen.get(i)
        timely = bool(record and record[0] < deadline)
        if origin is None and timely:
            origin = i
        selected = origin is not None and (i - origin) % 5 == 0
        row = dict(
            day=str(t),
            deadline=deadline.isoformat(),
            timely=timely,
            grid=selected,
            A=False if timely else None,
            B=None,
            C=None,
            D=None,
            event=None,
            maturity="pending",
        )
        if record:
            at, small, large, digest = record
            row.update(observed_at=at.isoformat(), digest=digest)
            if timely:
                row["B"] = small <= -0.05 + 1e-12 and small - large <= -0.02 + 1e-12
                for key in ("C", "D"):
                    decision = decisions_by_day.get((i, key))
                    if decision and at <= decision[0] < deadline and decision[2] == digest:
                        row[key] = decision[1]
        if i + 5 < len(dates) and datetime.combine(dates[i + 5], time(15), TZ) <= cutoff:
            row["maturity"] = "missing"
            if i + 5 in seen:
                row.update(
                    event=seen[i + 5][1] <= -0.03 + 1e-12, maturity="mature", target_digest=seen[i + 5][3]
                )
        rows.append(row)
    grid = [r for r in rows if r["grid"]]
    comparisons = {}
    for group in ["AB", "ABC", "ABD"]:
        paired = [r for r in grid if all(r[k] is not None for k in group)]
        comparisons[group] = {k: stats(paired, k) for k in group}
    segments = {
        k: sum(r[k] is True and (j == 0 or rows[j - 1][k] is not True) for j, r in enumerate(rows))
        for k in "BCD"
    }
    return dict(
        protocol="research-90/v1",
        expected=len(rows),
        timely=sum(r["timely"] for r in rows),
        grid=len(grid),
        pending=sum(r["maturity"] == "pending" for r in grid),
        segments=segments,
        comparisons=comparisons,
        days=rows,
    )


def forward(receipts, calendar, asof, output, decisions=None, registration=None):
    cutoff = clock(asof)
    if cutoff > datetime.now(TZ):
        raise ValueError("future cutoff")
    if not Path(receipts).is_dir():
        raise ValueError("missing receipt directory")
    records = [json.loads(p.read_text()) for p in sorted(Path(receipts).glob("*.json"))]
    info = json.loads(Path(registration).read_text()) if registration else None
    if info:
        expected = info.pop("digest")
        if fingerprint(info) != expected:
            raise ValueError("modified registration")
    result = score(
        records,
        Path(calendar).read_text().split(),
        cutoff,
        load_rows(decisions) if decisions else [],
        info,
    )
    with Path(output).open("x") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    return {k: v for k, v in result.items() if k != "days"}


def register(source, store):
    """Append a candidate definition. Each trial has a single immutable local file."""
    import re

    definition = json.loads(Path(source).read_text())
    required = (
        "trial",
        "hypothesis",
        "direction",
        "universe",
        "baseline",
        "availability",
        "primary_metric",
        "exit_rule",
        "sample",
    )
    if set(definition) != set(required) or not all(
        isinstance(definition[k], str) and definition[k].strip() for k in required
    ):
        raise ValueError("incomplete registration")
    trial = definition["trial"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", trial):
        raise ValueError("bad trial name")
    root = Path(store)
    root.mkdir(exist_ok=True, parents=True)
    definition["registered_at"] = datetime.now(TZ).isoformat()
    definition["digest"] = fingerprint(definition)
    with (root / (trial + ".json")).open("x") as f:
        json.dump(definition, f, ensure_ascii=False, indent=2)
    return definition
