"""Read-only release check. Local, transactional incident journal; no external delivery."""

import json
import sqlite3
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path
from market_risk_client import open_joint
from .checks import validate_risk
from .context import fingerprint


def inspect(root, expected, asof=None):
    date.fromisoformat(expected)
    stamp = asof or datetime.now(timezone.utc).isoformat()
    result = {}
    for pool, client in open_joint(root, expected_day=expected, as_of=stamp).items():
        m = client.market.latest()
        risk = client.risk.latest()
        checks = validate_risk(risk)
        if risk["extensions"]["run_id"] != m["run_id"]:
            raise ValueError("mixed runs")
        if checks["self_active"]["variance"] != 0:
            raise ValueError("benchmark self mismatch")
        metrics = m["metrics"]
        result[pool] = {
            "release": client.record["id"],
            "run": m["run_id"],
            "axis": fingerprint([risk["symbols"], risk["factor_names"]]),
            "benchmark_variance": checks["benchmark"]["variance"],
            "quality": metrics.get("quality_alert", "未知"),
            "risk": metrics.get("risk_alert", "未知"),
        }
    if result["broad"]["release"] != result["csi1000"]["release"]:
        raise ValueError("mixed releases")
    return result


def journal(path, day, states, fail=False):
    date.fromisoformat(day)
    with sqlite3.connect(path, isolation_level="IMMEDIATE") as db:
        db.execute("CREATE TABLE IF NOT EXISTS history(channel TEXT PRIMARY KEY, day TEXT, state TEXT)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY,day TEXT,channel TEXT,state TEXT,attempts INTEGER DEFAULT 0,sent INTEGER DEFAULT 0)"
        )
        db.execute("BEGIN IMMEDIATE")
        for key, state in states.items():
            prev = db.execute("SELECT day,state FROM history WHERE channel=?", (key,)).fetchone()
            if prev and day < prev[0]:
                raise ValueError("older observation")
            if state == "未知":
                continue
            if (not prev and state != "ok") or (prev and state != prev[1]):
                db.execute("INSERT INTO outbox(day,channel,state) VALUES(?,?,?)", (day, key, state))
            db.execute("INSERT OR REPLACE INTO history VALUES(?,?,?)", (key, day, state))
        pending = db.execute("SELECT id,day,channel,state FROM outbox WHERE sent=0 ORDER BY id").fetchall()
        db.execute("UPDATE outbox SET attempts=attempts+1,sent=? WHERE sent=0", (0 if fail else 1,))
        return {
            "channel": "local_simulation",
            "delivered": [] if fail else pending,
            "pending": len(pending) if fail else 0,
        }


def watch(root, expected, store, brief=None, simulate_failure=False):
    states = {}
    checks = {}
    try:
        checks = inspect(root, expected)
        states["release"] = "ok"
    except (KeyError, LookupError, ValueError, OSError, subprocess.SubprocessError) as exc:
        states["release"] = type(exc).__name__
    if brief:
        try:
            b = json.loads(Path(brief).read_text())
            states["index"] = "ok" if b["day"] == expected and b["status"] == "index_only" else "stale"
        except (OSError, ValueError, KeyError):
            states["index"] = "unavailable"
    for pool, result in checks.items():
        for key, ok in (("risk", "未触发"), ("quality", "完整")):
            states[pool + "." + key] = "ok" if result[key] == ok else result[key]
    status = (
        "ok"
        if states["release"] == "ok" and states.get("index", "ok") == "ok" and not simulate_failure
        else "partial"
    )
    return dict(
        status=status,
        states=states,
        checks=checks,
        journal=journal(store, expected, states, simulate_failure),
    )
