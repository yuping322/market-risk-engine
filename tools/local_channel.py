"""Local routing rehearsal with per-audience allowlists, quiet hours and retry history."""

import argparse
from datetime import datetime, time
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

CHANNELS = {
    "operations": {"index", "release", "broad.quality", "csi1000.quality"},
    "research": {"broad.risk", "csi1000.risk"},
}
STATES = {"ok", "待核", "未知", "下跌扩散", "上涨背离", "stale", "unavailable", "未触发"}


def route(path, role, at, quiet, timeout=False):
    if role not in CHANNELS or at.tzinfo is None:
        raise ValueError("invalid route")
    begin, end = map(time.fromisoformat, quiet)
    now = at.astimezone(ZoneInfo("Asia/Shanghai")).time()
    muted = begin <= now < end if begin <= end else now >= begin or now < end
    status = "quiet" if muted else "timeout" if timeout else "simulated"
    delivered = []
    with sqlite3.connect(Path(path).resolve().as_uri() + "?mode=rw", uri=True) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS routing(event_id INTEGER, role TEXT, attempted_at TEXT, outcome TEXT)"
        )
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            "SELECT id,day,channel,state FROM outbox WHERE sent=1 AND id NOT IN (SELECT event_id FROM routing WHERE role=? AND outcome='simulated') ORDER BY id",
            (role,),
        ).fetchall()
        for event_id, day, key, state in rows:
            if key not in CHANNELS[role]:
                continue
            db.execute("INSERT INTO routing VALUES(?,?,?,?)", (event_id, role, at.isoformat(), status))
            if status == "simulated":
                delivered.append(
                    {
                        "id": event_id,
                        "date": day,
                        "key": key,
                        "state": state if state in STATES else "unavailable",
                    }
                )
    return {"role": role, "mode": status, "local_only": True, "events": delivered}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--store", required=True)
    p.add_argument("--role", choices=CHANNELS, required=True)
    p.add_argument("--quiet", nargs=2, default=["22:00", "07:00"])
    p.add_argument("--timeout", action="store_true")
    a = p.parse_args()
    print(
        json.dumps(
            route(a.store, a.role, datetime.now().astimezone(), a.quiet, a.timeout), ensure_ascii=False
        )
    )
