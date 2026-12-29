"""Capture a public index report as actually received. No private datasets."""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from .brief import read_public


def capture(root, output, mode):
    at = datetime.now(timezone.utc)
    data = read_public(root, at)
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
