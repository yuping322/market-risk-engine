"""Run one local session. Can emit a launchd descriptor without installing or loading it."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import plistlib
import sys
from zoneinfo import ZoneInfo
from market_risk.ops import ingest_ready, log


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--inbox", type=Path, required=True)
    p.add_argument("--store", type=Path, required=True)
    p.add_argument("--plist", type=Path, help="write a launchd template only")
    p.add_argument("--expected", help="simulate an explicit session, YYYY-MM-DD")
    a = p.parse_args()
    if a.plist:
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--inbox",
            str(a.inbox.resolve()),
            "--store",
            str(a.store.resolve()),
        ]
        with a.plist.open("xb") as f:
            plistlib.dump(
                {
                    "Label": "local.market-risk-engine.research",
                    "ProgramArguments": command,
                    "StartCalendarInterval": [{"Hour": h, "Minute": 10} for h in (20, 21, 22)],
                    "ProcessType": "Background",
                },
                f,
            )
        return 0
    session = a.expected or datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    a.store.mkdir(parents=True, exist_ok=True)
    try:
        # A missing calendar is a fault. Holidays must be marked closed explicitly.
        calendar = json.loads((a.inbox / "calendar.json").read_text())
        if calendar[session] == "closed":
            log(a.store, "closed_session", session=session)
            return 0
        if calendar[session] != "open":
            raise ValueError("unknown calendar status")
        print(json.dumps(ingest_ready(a.inbox, a.store, session)))
        return 0
    except Exception as exc:
        log(a.store, "scheduler_alarm", session=session, reason=str(exc)[:350])
        print(f"Job blocked: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
