"""Local research scheduling, history and recovery. Never contacts a broker."""

import fcntl
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
import tempfile
import pandas as pd
from .release import digest, dump, run, verify


def assemble(panel, output, append=None):
    """Choose the last observable revision of each session at its own cutoff."""
    target = Path(output)
    if target.exists() or target.with_suffix(".source.json").exists():
        raise FileExistsError(target)
    sources = [Path(panel)] + ([Path(append)] if append else [])
    ids = [digest(p) for p in sources]
    raw = pd.concat([pd.read_parquet(p) for p in sources], ignore_index=True)
    raw["date"] = pd.to_datetime(raw.date)
    keys = ["date", "symbol"]
    if raw[keys].isna().any().any() or (raw.date.dt.normalize() != raw.date).any():
        raise ValueError("invalid keys")
    times = []
    for col in ["published_at", "observed_at"]:
        if col not in raw:
            raise ValueError("two dated receipts required")
        text = raw[col].astype(str)
        if not text.str.contains(r"(?:Z|[+-]\d\d:?\d\d)$").all():
            raise ValueError("missing receipt timezone")
        raw[col] = pd.to_datetime(raw[col], utc=True, format="mixed")
        times.append(col)
    raw["known_at"] = raw[times].max(axis=1)
    cutoff = raw.date.dt.tz_localize("Asia/Shanghai") + timedelta(hours=20)
    usable = raw[raw.known_at <= cutoff].drop_duplicates()
    if usable.duplicated(keys + ["known_at"]).any():
        raise ValueError("contradictory simultaneous revisions")
    final = usable.sort_values("known_at").drop_duplicates(keys, keep="last").sort_values(keys)
    if len(final) != len(raw[keys].drop_duplicates()):
        raise ValueError("no timely revision for a required row")
    if ids != [digest(p) for p in sources]:
        raise ValueError("input changed")
    target.parent.mkdir(exist_ok=True, parents=True)
    final.to_parquet(target, index=False, compression="zstd")
    info = {
        "source_hashes": ids,
        "rows": len(final),
        "rejected_late": int((raw.known_at > cutoff).sum()),
        "sha256": digest(target),
        "clock": "supplied_dual_timestamps",
    }
    dump(target.with_suffix(".source.json"), info)
    return info


@contextmanager
def locked(store):
    store.mkdir(parents=True, exist_ok=True)
    with (store / ".lock").open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("daily writer already active") from exc
        yield


def atomic(path, record):
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        p = Path(temp) / "entry.json"
        dump(p, record)
        os.replace(p, path)


def log(store, event, **values):
    with (store / "events.jsonl").open("a", encoding="utf8") as f:
        f.write(json.dumps(dict(event=event, at=datetime.now(timezone.utc).isoformat(), **values)) + "\n")


def resolve(store, key):
    if not key or Path(key).name != key or key in (".", ".."):
        raise ValueError("invalid run name")
    path = store / "history" / key
    if path.is_symlink():
        raise ValueError("symlink run")
    manifest = verify(path)
    if key != manifest["asof"] + "-" + manifest["run_id"] or manifest["status"] != "ok":
        raise ValueError("invalid release")
    if not {"risk_model.json", "report.html", "market_snapshot.json"} <= set(manifest["files"]):
        raise ValueError("missing required output")
    return manifest


def check_quality(path, minimum):
    m = json.loads((path / "market_snapshot.json").read_text())
    if m["coverage"]["weight_covered"] < minimum:
        raise ValueError("benchmark coverage below threshold")
    if len(m["indicators"]) != 6:
        raise ValueError("incomplete market indicators")
    return m


def point(store, key, minimum):
    manifest = resolve(store, key)
    folder = store / "history" / key
    check_quality(folder, minimum)
    info = {
        "key": key,
        "manifest": digest(folder / "manifest.json"),
        "asof": manifest["asof"],
        "min_coverage": minimum,
        "research_only": True,
    }
    atomic(store / "CURRENT.json", info)
    return info


def daily(
    panel,
    store,
    asof,
    days=120,
    min_coverage=0.95,
    positions=None,
    theme=None,
    scenarios=None,
    expected_digest=None,
):
    store = Path(store)
    if not 0 < min_coverage <= 1:
        raise ValueError("invalid coverage policy")
    if pd.Timestamp(asof).strftime("%Y-%m-%d") != asof:
        raise ValueError("expected YYYY-MM-DD")
    with locked(store):
        try:
            archive = store / "history"
            archive.mkdir(exist_ok=True)
            files = {"panel": panel, "positions": positions, "theme": theme, "scenarios": scenarios}
            inputs = {k: digest(v) for k, v in files.items() if v}
            if expected_digest and inputs["panel"] != expected_digest:
                raise ValueError("receipt changed")
            code = {p.name: digest(p) for p in Path(__file__).parent.glob("*.py")}
            key = None
            for candidate in archive.glob(asof + "-*"):
                manifest = resolve(store, candidate.name)
                if manifest["inputs"] == inputs and manifest["source"] == code and manifest["days"] == days:
                    key = candidate.name
                    break
            reused = key is not None
            if key is None:
                with tempfile.TemporaryDirectory(dir=store) as tmp:
                    result = run(panel, Path(tmp) / "session", asof, days, positions, theme, scenarios)
                    if result["status"] != "ok":
                        raise ValueError(f"partial run {result['issues'][:2]}")
                    if result["inputs"] != inputs:
                        raise ValueError("source changed during job")
                    check_quality(Path(tmp) / "session", min_coverage)
                    key = asof + "-" + result["run_id"]
                    (Path(tmp) / "session").rename(archive / key)
            check_quality(archive / key, min_coverage)
            current = store / "CURRENT.json"
            promote = not current.exists() or asof >= json.loads(current.read_text())["asof"]
            if promote:
                point(store, key, min_coverage)
            log(store, "reused" if reused else "published", key=key, promoted=promote)
            return {"key": key, "reused": reused, "current": promote}
        except Exception as exc:
            log(store, "failed", asof=asof, reason=str(exc)[:500])
            raise


def recover(store, key):
    store = Path(store)
    with locked(store):
        current = store / "CURRENT.json"
        policy = json.loads(current.read_text())["min_coverage"] if current.exists() else 0.95
        result = point(store, key, policy)
        log(store, "manual_recovery", key=key)
        return result


def status(store, expected=None):
    store = Path(store)
    current = json.loads((store / "CURRENT.json").read_text())
    key = current["key"]
    manifest = resolve(store, key)
    folder = store / "history" / key
    if digest(folder / "manifest.json") != current["manifest"] or current["asof"] != manifest["asof"]:
        raise ValueError("manifest or pointer changed")
    check_quality(folder, current["min_coverage"])
    stale = expected is not None and pd.Timestamp(manifest["asof"]) != pd.Timestamp(expected)
    return {
        **current,
        "status": "stale" if stale else "ok",
        "history": sorted(p.name for p in (store / "history").glob("*") if p.is_dir()),
    }


def backfill(panel, store, end, count, days=120):
    if count < 1:
        raise ValueError("positive session count required")
    sessions = pd.to_datetime(pd.read_parquet(panel, columns=["date"]).date.drop_duplicates()).sort_values()
    dates = sessions[sessions <= pd.Timestamp(end)].tail(count)
    if len(dates) != count or dates.iloc[-1] != pd.Timestamp(end):
        raise ValueError("calendar or range incomplete")
    return {"sessions": [daily(panel, store, str(d.date()), days) for d in dates]}


def ingest_ready(inbox, store, expected, days=120):
    """Process a sealed session receipt, never fall back to yesterday or pick an arbitrary file."""
    root = Path(inbox).resolve()
    if pd.Timestamp(expected).strftime("%Y-%m-%d") != expected:
        raise ValueError("bad expected date")
    receipt = root / (expected + ".ready.json")
    document = json.loads(receipt.read_text())
    if document["session"] != expected:
        raise ValueError("wrong session")
    path = (root / document["panel"]).resolve()
    if not path.is_relative_to(root) or path.suffix != ".parquet" or digest(path) != document["sha256"]:
        raise ValueError("bad panel path or receipt")
    dates = pd.to_datetime(pd.read_parquet(path, columns=["date"]).date)
    if dates.max() != pd.Timestamp(expected):
        raise ValueError("stale panel")
    if document.get("clock") != "dual":
        raise ValueError("scheduled jobs require dual timestamps")
    times = pd.read_parquet(path, columns=["date", "published_at", "observed_at", "known_at"])
    observed = []
    for name in ["published_at", "observed_at", "known_at"]:
        if not times[name].astype(str).str.contains(r"(?:Z|[+-]\d\d:?\d\d)$").all():
            raise ValueError("timezone required")
        observed.append(pd.to_datetime(times[name], utc=True, format="mixed"))
    if not (pd.concat(observed[:2], axis=1).max(axis=1) == observed[2]).all():
        raise ValueError("clock mismatch")
    return daily(path, store, expected, days, expected_digest=document["sha256"])
