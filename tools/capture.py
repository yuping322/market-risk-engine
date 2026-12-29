"""Capture a public index report as actually received. No private datasets."""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def capture(root, output, mode):
    root = Path(root)
    data = json.loads((root / "latest/market.json").read_text())
    status = json.loads((root / "latest/status.json").read_text())
    at = datetime.now(timezone.utc)
    if data["status"] != "index_only" or any(
        status.get(k) != data.get(k) for k in ("day", "status", "checked_at", "source")
    ):
        raise ValueError("unverified report")
    body = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    digest = hashlib.sha256(body.encode()).hexdigest()
    receipt = dict(mode=mode, observed_at=at.isoformat(), digest=digest, report=data)
    path = Path(output)
    path.mkdir(exist_ok=True, parents=True)
    with (path / (at.strftime("%Y%m%dT%H%M%S%f") + "-" + digest[:12] + ".json")).open("x") as f:
        json.dump(receipt, f, ensure_ascii=False, indent=2)
    return receipt


if __name__ == "__main__":
    capture("reports", "local/receipts", os.environ["GITHUB_EVENT_NAME"])
