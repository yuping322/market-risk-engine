"""Synthetic event times for exercising the local scheduler without a network."""

import argparse
import json
from pathlib import Path
from generate import fixture
from market_risk.ops import assemble


def main():
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    root = p.parse_args().folder
    root.mkdir(parents=True, exist_ok=False)
    panel = fixture()
    days = panel.date.dt.strftime("%Y-%m-%d")
    panel["published_at"] = days + "T17:00:00+08:00"
    panel["observed_at"] = days + "T17:15:00+08:00"
    panel.to_parquet(root / "example.parquet", index=False)
    path = root / "daily.parquet"
    info = assemble(root / "example.parquet", path)
    session = days.max()
    (root / "calendar.json").write_text(json.dumps({session: "open"}))
    (root / (session + ".ready.json")).write_text(
        json.dumps(dict(session=session, clock="dual", panel=path.name, sha256=info["sha256"]))
    )
    print(session)


if __name__ == "__main__":
    main()
