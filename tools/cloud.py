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
    from market_risk_client import open_joint
    from .delivery import report_check

    clients = open_joint(store.root, expected_day=expected["day"], cache=store.cache)
    record = clients["broad"].record
    if any(record[k] != expected[k] for k in ("id", "day", "sha256", "revision", "source")):
        raise ValueError("unexpected current release")
    report_check(store, record)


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
    from .fulla import Lake, PendingSource
    from market_risk_client import CorruptObject
    from .publish import current, publish, bundle, transfer

    cache = Path("local/cache")
    lake = Lake(os.environ["LAKE"], cache)
    store = Store(os.environ["OUTPUT"], cache)
    if store.root == lake.store.root or store.root.startswith(lake.store.root + "/"):
        raise ValueError("output must be separate from the source")
    closed, next_day = lake.calendar(now)
    days = targets(mode, closed, os.environ.get("START"), os.environ.get("END"), manual)
    if days and mode != "backfill":
        try:
            lake.confirm(days[0], datetime.now(TZ))
        except PendingSource:
            if mode == "daily" and os.environ.get("EARLY") == "true" and not preview:
                return "waiting_upstream"
            raise
    # A delayed daily retry can land after the 15:00 expiry but before the
    # 16:00 data cutoff. It cannot verify or reissue yesterday's release.
    if (
        mode == "daily"
        and not preview
        and os.getenv("GITHUB_EVENT_NAME") == "schedule"
        and now >= datetime.fromisoformat(next_day + "T15:00:00").replace(tzinfo=TZ)
    ):
        return "waiting_upstream"
    revision = os.environ["GITHUB_SHA"]
    from market_risk.provenance import runtime, tree
    from .products import promote
    from market_risk.release import verify, dump

    common = dict(
        runtime=runtime(),
        tools=tree(Path(__file__).parent),
        snapshot=lake.id,
        automatic=os.environ.get("GITHUB_EVENT_NAME") in ("schedule", "repository_dispatch"),
        manifest=getattr(lake, "doc", None),
        history=getattr(lake, "history", None),
    )
    observed_only = False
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
                try:
                    verify_current(store, latest)
                except (CorruptObject, FileNotFoundError):
                    # Rebuild under a new immutable run ID. Never edit the broken object.
                    pass
                else:
                    return "verified_existing"
        with tempfile.TemporaryDirectory(dir="local") as temp:
            work = Path(temp)
            panels = lake.panels(closed[: closed.index(day) + 1], work)
            ident = f"{mode}-{day}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
            runs = {}
            failures = dict(getattr(lake, "pool_errors", {}))
            limited_panels = {}
            last_cause = None
            for key, (panel, _) in panels.items():
                valuation_gap = getattr(lake, "panel_quality", {}).get(key, {}).get("valuation_gaps")
                if valuation_gap or getattr(lake, "short_industry_by_pool", {}).get(
                    key, lake.short_industry
                ):
                    limited_panels[key] = panels[key]
                    failures[key] = "valuation_history" if valuation_gap else "sector_history"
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
                        for issue in result.get("issues", []):
                            for stage in ("fit", "candidate", "risk", "report"):
                                if stage in issue:
                                    failures[key] = "partial_" + stage
                                    break
                except (OSError, KeyError, ValueError, ArithmeticError, RuntimeError) as exc:
                    failures[key] = type(exc).__name__
                    last_cause = exc
            known = datetime.now(TZ)
            deadline = (
                datetime.fromisoformat(next_day + "T15:00:00").replace(tzinfo=TZ)
                if mode != "backfill"
                else None
            )
            if mode != "backfill":
                lake.confirm(day, known)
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
                        md, summary = limited(
                            limited_panels, lake.id, known, day, quality=getattr(lake, "panel_quality", {})
                        )
                        save(folder / "reports" / mode / day.replace("-", "/") / ident / "market.md", md)
                        save(
                            folder / "reports" / mode / day.replace("-", "/") / ident / "market.json",
                            summary,
                        )
                    except (KeyError, ValueError):
                        if preview:
                            raise
                        failures["limited"] = "insufficient"
                observation_ok = (
                    mode != "backfill"
                    and set(limited_panels) == {"broad", "csi1000"}
                    and set(failures) == set(limited_panels)
                    and set(failures.values()) <= {"sector_history", "valuation_history"}
                )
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
                            observation_only=observation_ok,
                            revision=revision,
                            failures=failures,
                            quality=getattr(lake, "panel_quality", {}),
                            checked_at=known.isoformat(),
                            source=lake.id,
                            research_only=True,
                        ),
                    )
                    if not observation_ok:
                        lines = [f"# {day} 数据检查", ""]
                        for pool, quality in getattr(lake, "panel_quality", {}).items():
                            rows = list(quality["coverage_by_session"].values())[-181:]
                            lines.append(f"## {pool}")
                            lines.append(
                                f"估值缺口 {len(quality['valuation_gaps'])} 日。连续行业覆盖 {quality['analysis_days']} 日。"
                            )
                            for field in ("industry", "valuation", "financial", "turnover", "benchmark"):
                                lines.append(f"- {field} 最低权重 {min(r[field] for r in rows):.2%}")
                            lines.append(f"- {str(failures.get(pool, 'ok'))[:120]}")
                        save(path.with_suffix(".md"), "\n".join(lines))
                    transfer(store, folder)
                if observation_ok:
                    observed_only = True
                    continue
                raise ValueError("incomplete research release, joint CURRENT unchanged") from last_cause
            stage = work / "out"
            item, _, _ = bundle(
                runs, stage, mode, lake.id, known, deadline, ident, revision, render_pdf=True
            )
            item["identity"] = identity
            if preview:
                continue
            if mode == "daily":
                publish(
                    store,
                    stage,
                    item,
                    raw,
                    index,
                    before_advance=lambda: lake.confirm(day, datetime.now(TZ)),
                )
                verify_current(store, item)
            else:
                transfer(store, stage)

    if observed_only:
        return "preview_observation_only" if preview else "verified_observation_only"
    if not days:
        return "not_due"
    if preview:
        return "preview_only"
    return "verified_current" if mode == "daily" else "archive_only"


def category(error):
    """Only fixed categories can leave the isolated runner, never input strings."""
    import traceback

    if error.__cause__ is not None:
        error = error.__cause__
    frames = traceback.extract_tb(error.__traceback__)
    for frame in reversed(frames):
        key = (Path(frame.filename).name, frame.name)
        name = {
            ("revisions.py", "pin"): "revision",
            ("revisions.py", "load_history"): "revision_data",
            ("products.py", "gate"): "gate",
            ("model.py", "features"): "features",
            ("model.py", "snapshot"): "model",
            ("release.py", "run"): "research",
            ("research.py", "estimate"): "estimate",
            ("checks.py", "validate_risk"): "risk",
            ("coverage.py", "limited"): "observation",
            ("qdata_panel.py", "normalize"): "normalization",
            ("qdata_panel.py", "unique"): "duplicate_keys",
            ("fulla.py", "__init__"): "snapshot",
            ("fulla.py", "calendar"): "calendar",
            ("fulla.py", "confirm"): "receipt",
            ("fulla.py", "read"): "partition",
            ("fulla.py", "panels"): "panel",
            ("publish.py", "transfer"): "transfer",
            ("publish.py", "bundle"): "bundle",
            ("cloud.py", "verify_current"): "readback",
        }.get(key)
        if name:
            return f"{name}_L{frame.lineno}"
    return "incomplete" if str(error) == "incomplete research release, joint CURRENT unchanged" else "other"


if __name__ == "__main__":
    try:
        outcome = main()
    except Exception as err:
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                print(f"result=failed_{category(err)}", file=f)
        raise
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            print(f"result={outcome}", file=f)
