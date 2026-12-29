"""Entry point for scheduled, manual and upstream-triggered research."""

from datetime import date, datetime
from pathlib import Path
import os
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
    for day in days:
        raw, index = current(store)
        if mode == "daily" and index["releases"]:
            latest = index["releases"][-1]
            if latest["day"] > day:
                raise ValueError("newer release exists")
            if (
                latest["day"] == day
                and latest["source"] == lake.id
                and latest["revision"] == revision
                and not preview
            ):
                from market_risk_client import open_client

                for universe in ("broad", "csi1000"):
                    client = open_client(
                        store.root, release_id=latest["id"], cache=cache, universe=universe
                    )
                    client.market.latest()
                    client.risk.latest()
                return
        with tempfile.TemporaryDirectory(dir="local") as temp:
            work = Path(temp)
            panels = lake.panels(closed[: closed.index(day) + 1], work)
            ident = f"{mode}-{day}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
            if lake.short_industry and mode != "backfill":
                from .coverage import limited

                md, data = limited(panels, lake.id, datetime.now(TZ), day)
                if not preview:
                    folder = work / "partial"
                    save(folder / "reports" / mode / day.replace("-", "/") / ident / "market.md", md)
                    save(folder / "operations" / (ident + ".json"), data)
                    transfer(store, folder)
                raise ValueError("partial observation only: insufficient sector history")
            runs = {}
            for key, (panel, _) in panels.items():
                runs[key] = work / key
                run(panel, runs[key], day, shared=True)
            known = datetime.now(TZ)
            deadline = (
                datetime.fromisoformat(next_day + "T15:00:00").replace(tzinfo=TZ)
                if mode != "backfill"
                else None
            )
            stage = work / "out"
            item, _, _ = bundle(
                runs, stage, mode, lake.id, known, deadline, ident, revision, render_pdf=True
            )
            if preview:
                continue
            if mode == "daily":
                publish(store, stage, item, raw, index)
            else:
                transfer(store, stage)


if __name__ == "__main__":
    main()
