"""Entry point for scheduled, manual and upstream-triggered research."""

from datetime import date, datetime
from pathlib import Path
import os
import subprocess
import hashlib
import json
import tempfile
from .brief import TZ, save


def targets(mode, closed, start, end, manual):
    if mode == "backfill":
        date.fromisoformat(start)
        date.fromisoformat(end)
        if start not in closed or end not in closed or end < start:
            raise ValueError("use completed trading days in ascending order")
        days = [d for d in closed if start <= d <= end]
        if len(days) > 20:
            raise ValueError("split replay into <=20 sessions per run")
        return days
    if mode == "monthly" and not manual and closed[-1][:7] == closed[-2][:7]:
        return []
    return [closed[-1]]


def verify_current(store, expected):
    from market_risk_client import open_client

    for universe in ("broad", "csi1000"):
        client = open_client(store.root, universe=universe)
        if any(client.record[k] != expected[k] for k in ("id", "day", "sha256", "revision", "source")):
            raise ValueError("unexpected current release")
        client.market.latest()
        client.risk.latest()


def main():
    mode = os.environ["MODE"]
    if mode not in ("daily", "weekly", "monthly", "backfill"):
        raise ValueError("unknown action")
    preview = os.environ.get("PREVIEW") == "true"
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    now = datetime.now(TZ)
    if not Path(os.environ["RCLONE_CONFIG"]).is_file():
        raise ValueError("Drive required")
    Path("local").mkdir(exist_ok=True)
    from market_risk.release import run
    from market_risk_client import Store
    from .fulla import Lake
    from .publish import current, publish, bundle, transfer

    cache = Path("local/cache")
    lake = Lake(os.environ["LAKE"], cache)
    store = Store(os.environ["OUTPUT"], cache)
    if store.root == lake.store.root or store.root.startswith(lake.store.root + "/"):
        raise ValueError("output must be separate from the source")
    closed, next_day = lake.calendar(now)
    days = targets(mode, closed, os.environ.get("START"), os.environ.get("END"), manual)
    revision = os.environ["GITHUB_SHA"]
    from market_risk.provenance import runtime, tree
    from .products import promote
    from market_risk.release import verify, dump

    common = dict(
        runtime=runtime(),
        tools=tree(Path(__file__).parent),
        snapshot=lake.id,
        manifest=getattr(lake, "doc", None),
    )
    for day in days:
        raw, index = current(store)
        sessions = closed[: closed.index(day) + 1]
        identity = hashlib.sha256(
            json.dumps(
                dict(common, sessions=sessions[-509:], next_session=next_day), sort_keys=True
            ).encode()
        ).hexdigest()
        if mode == "daily" and index["releases"]:
            latest = index["releases"][-1]
            if latest["day"] > day:
                raise ValueError("newer release exists")
            if (
                latest["day"] == day
                and latest["source"] == lake.id
                and latest.get("identity") == identity
                and not preview
            ):
                verify_current(store, latest)
                return "verified_existing"
        with tempfile.TemporaryDirectory(dir="local") as temp:
            work = Path(temp)
            panels = lake.panels(closed[: closed.index(day) + 1], work)
            ident = f"{mode}-{day}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
            runs = {}
            failures = dict(getattr(lake, "pool_errors", {}))
            limited_panels = {}
            for key, (panel, _) in panels.items():
                if getattr(lake, "short_industry_by_pool", {}).get(key, lake.short_industry):
                    limited_panels[key] = panels[key]
                    failures[key] = "sector_history"
                    continue
                try:
                    options = (
                        {
                            "days": min(
                                180, getattr(lake, "analysis_days_by_pool", {}).get(key, lake.analysis_days)
                            )
                        }
                        if hasattr(lake, "analysis_days")
                        else {}
                    )
                    run(panel, work / key, day, shared=True, **options)
                    result = verify(work / key)
                    if result["asof"] != day:
                        raise ValueError("session mismatch")
                    runs[key] = work / key
                    if result["status"] != "ok":
                        failures[key] = "partial"
                except (OSError, KeyError, ValueError, ArithmeticError, RuntimeError) as exc:
                    failures[key] = type(exc).__name__
            known = datetime.now(TZ)
            deadline = (
                datetime.fromisoformat(next_day + "T15:00:00").replace(tzinfo=TZ)
                if mode != "backfill"
                else None
            )
            products = {}
            if mode == "daily" and not preview:
                for key, source in runs.items():
                    for kind in ("market", "risk"):
                        label = f"{key}/{kind}"
                        try:
                            products[label] = promote(
                                store,
                                key,
                                kind,
                                source,
                                lake.id,
                                known,
                                deadline,
                                ident,
                                revision,
                                identity,
                            )
                        except (
                            OSError,
                            ValueError,
                            KeyError,
                            RuntimeError,
                            subprocess.SubprocessError,
                        ) as exc:
                            failures[label] = type(exc).__name__
            if failures or set(runs) != {"broad", "csi1000"}:
                folder = work / "partial"
                if limited_panels:
                    from .coverage import limited

                    try:
                        md, summary = limited(limited_panels, lake.id, known, day)
                        save(folder / "reports" / mode / day.replace("-", "/") / ident / "market.md", md)
                        save(
                            folder / "reports" / mode / day.replace("-", "/") / ident / "market.json",
                            summary,
                        )
                    except (KeyError, ValueError):
                        failures["limited"] = "insufficient"
                if not preview:
                    path = folder / "operations" / (ident + ".json")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    dump(
                        path,
                        dict(
                            id=ident,
                            status="partial",
                            mode=mode,
                            day=day,
                            products=products,
                            failures=failures,
                            quality=getattr(lake, "panel_quality", {}),
                            checked_at=known.isoformat(),
                            source=lake.id,
                            research_only=True,
                        ),
                    )
                    transfer(store, folder)
                raise ValueError("incomplete research release, joint CURRENT unchanged")
            stage = work / "out"
            item, _, _ = bundle(
                runs, stage, mode, lake.id, known, deadline, ident, revision, render_pdf=True
            )
            item["identity"] = identity
            if preview:
                continue
            if mode == "daily":
                publish(store, stage, item, raw, index)
                verify_current(store, item)
            else:
                transfer(store, stage)

    if not days:
        return "not_due"
    if preview:
        return "preview_only"
    return "verified_current" if mode == "daily" else "archive_only"


if __name__ == "__main__":
    outcome = main()
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            print(f"result={outcome}", file=f)
