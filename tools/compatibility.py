"""Run this module from the checkout, with one dependency environment per replay."""

import argparse
import json
import tempfile
from pathlib import Path

import numpy as np

from market_risk.release import run, verify
from examples.generate import fixture


def diff(old, new):
    old, new = Path(old), Path(new)
    a, b = verify(old), verify(new)
    same_inputs = all(a[k] == b[k] for k in ("inputs", "days", "asof", "shared", "capital", "market_only"))
    left, right = (json.loads((p / "risk_model.json").read_text()) for p in (old, new))
    axes = all(
        left[k] == right[k]
        for k in (
            "schema_version",
            "as_of",
            "known_at",
            "valid_until",
            "symbols",
            "covered_symbols",
            "factor_names",
            "factor_categories",
        )
    )
    limits = {}
    for key in ("exposures", "factor_covariance", "specific_variance"):
        x, y = np.asarray(left[key], dtype=float), np.asarray(right[key], dtype=float)
        limits[key] = (
            float(np.abs(x - y).max())
            if axes and x.shape == y.shape and np.isfinite(x).all() and np.isfinite(y).all()
            else None
        )
    for row in (left, right):
        row["extensions"].pop("run_id")
    meta = left["extensions"] == right["extensions"]
    changed = sorted(
        k
        for k in set(a["files"]) | set(b["files"])
        if k.endswith(".csv") and a["files"].get(k) != b["files"].get(k)
    )
    market = []
    for key in ("market_snapshot.json", "research_diagnostics.json"):
        pair = [json.loads((p / key).read_text()) for p in (old, new)]
        for value in pair:
            value.pop("run_id", None)
        if pair[0] != pair[1]:
            market.append(key)
    passed = (
        same_inputs
        and axes
        and meta
        and all(v is not None and v <= 1e-12 for v in limits.values())
        and not changed
        and not market
        and a["status"] == b["status"] == "ok"
    )
    return dict(
        status="pass" if passed else "review",
        research_only=True,
        auto_promote=False,
        same_inputs=same_inputs,
        ordered_axes=axes,
        contract=meta,
        max_abs=limits,
        changed_tables=changed,
        changed_observations=market,
        runtimes=[a["runtime"], b["runtime"]],
        runs=[a["run_id"], b["run_id"]],
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path)
    p.add_argument("--compare", nargs=2)
    args = p.parse_args()
    if args.compare:
        report = diff(*args.compare)
        print(json.dumps(report, indent=2))
        return int(report["status"] != "pass")
    if not args.out:
        p.error("use --out or --compare")
    with tempfile.TemporaryDirectory() as work:
        panel = Path(work) / "test.parquet"
        frame = fixture(days=515)
        frame.to_parquet(panel, index=False)
        manifest = run(panel, args.out, str(frame.date.max().date()), days=256, shared=True)
        print(json.dumps(manifest["runtime"]))
        return int(manifest["status"] != "ok" or "risk_model.json" not in manifest["files"])


if __name__ == "__main__":
    raise SystemExit(main())
