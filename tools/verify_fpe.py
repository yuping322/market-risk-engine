"""Offline contract probe. Run with Python 3.11+ and FPE installed or on PYTHONPATH.

Replay at the snapshot's known_at. This verifies the input reader and time
gates only. No optimizer, order or release is run.
"""

import argparse
import hashlib
import inspect
import json
import math
import platform
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from importlib.util import find_spec
from pathlib import Path


def verify(path: Path, report: dict) -> None:
    if find_spec("fpe.live") is not None:
        from fpe.core.contracts import DecisionLevel, RunContext, Severity
        from fpe.core.errors import DataBlocked
        from fpe.core.provider_base import InputRef
        from fpe.core.temporal import assert_admissible
        from fpe.live.providers.risk_factor import RiskModelProvider
    else:
        # Exercise the older reader too, without rewriting or downgrading the file.
        from fpe.kernel.contracts import DecisionLevel, RunContext, Severity
        from fpe.kernel.errors import DataBlocked
        from fpe.kernel.temporal import assert_admissible
        from fpe.providers.base import InputRef
        from fpe.providers.risk.factor_model import RiskModelProvider

    provider = RiskModelProvider()
    report["runtime"] = {
        "python": platform.python_version(),
        **{
            name: getattr(sys.modules[name], "__version__", "unknown")
            for name in ("fpe", "quant_core", "numpy")
            if name in sys.modules
        },
    }
    report["reader"] = RiskModelProvider.__module__
    report["reader_sha256"] = hashlib.sha256(
        Path(inspect.getfile(RiskModelProvider)).read_bytes()
    ).hexdigest()
    payload = path.read_bytes()
    report["snapshot_sha256"] = hashlib.sha256(payload).hexdigest()
    raw = json.loads(payload)
    report["schema"] = raw["schema_version"]
    if raw["schema_version"] != "risk_model/2.0":
        raise ValueError("Expected risk_model/2.0")
    as_of, known, expiry = (datetime.fromisoformat(raw[k]) for k in ("as_of", "known_at", "valid_until"))
    if any(t.utcoffset() is None for t in (as_of, known, expiry)) or not as_of <= known <= expiry:
        raise ValueError("Expected timezone-aware as_of <= known_at <= valid_until")
    context = RunContext(
        run_id="offline-probe",
        decision_at=known,
        known_at_cutoff=known,
        decision_level=DecisionLevel.STOCK_TARGET,
        policy_sha256="0" * 64,
        seed=0,
        publish_root=path.parent,
    )
    ref = InputRef(
        name="risk_model",
        kind=provider.kind,
        provider_id=provider.provider_id,
        paths={"primary": path},
    )
    head = provider.header(ref, context, None)
    model = provider.load(ref, context, None)
    report.update(
        symbols=len(model.symbols),
        factors=len(model.factor_names),
        coverage=model.coverage_ratio,
    )

    def blocked(header, run):
        try:
            diagnostics = assert_admissible(header, run, component_id=provider.provider_id)
        except DataBlocked:
            return True
        return any(d.severity == Severity.BLOCK for d in diagnostics)

    step = timedelta(microseconds=1)
    checks = {
        "schema_preserved": head.schema_version == raw["schema_version"],
        "same_file": head.sha256
        == report["snapshot_sha256"]
        == hashlib.sha256(path.read_bytes()).hexdigest(),
        "times_preserved": head.as_of == model.as_of == as_of and head.known_at == model.known_at == known,
        "expiry_preserved": head.valid_until == expiry,
        "accepted_at_publication": not blocked(head, context),
        "rejects_late_data": blocked(head, replace(context, known_at_cutoff=known - step)),
        "rejects_future_as_of": blocked(replace(head, as_of=known + step), context),
        "blocks_after_expiry": blocked(head, replace(context, decision_at=expiry + step)),
    }
    # FPE live/model.py takes its optional benchmark vector from extensions.
    # A top-level vector alone would be silently lost by the risk reader.
    if "benchmark_weights" in raw or "benchmark_weights" in (raw.get("extensions") or {}):
        weights = model.extensions.get("benchmark_weights")
        checks["benchmark_preserved"] = (
            isinstance(weights, list)
            and len(weights) == len(model.symbols)
            and tuple(raw["symbols"]) == model.symbols
            and weights == (raw.get("extensions") or {}).get("benchmark_weights")
            and all(type(w) in (int, float) and math.isfinite(w) for w in weights)
        )
    import numpy as np

    checks["axes_preserved"] = model.symbols == tuple(raw["symbols"]) and model.factor_names == tuple(
        raw["factor_names"]
    )
    for key in ("factor_covariance", "specific_variance", "exposures"):
        checks[key + "_preserved"] = np.array_equal(np.asarray(getattr(model, key)), np.asarray(raw[key]))
    if checks.get("benchmark_preserved"):

        def variance(b, f, d, w):
            w = np.asarray(w, dtype=float)
            v = np.asarray(b).T @ w
            return float(v @ np.asarray(f) @ v + (w * w) @ np.asarray(d))

        loaded = variance(
            model.exposures,
            model.factor_covariance,
            model.specific_variance,
            model.extensions["benchmark_weights"],
        )
        expected = variance(
            raw["exposures"],
            raw["factor_covariance"],
            raw["specific_variance"],
            raw["extensions"]["benchmark_weights"],
        )
        checks["variance_preserved"] = (
            math.isfinite(loaded) and loaded >= 0 and abs(loaded - expected) <= 1e-12
        )
        report["benchmark_variance"] = loaded
    report["checks"] = checks
    report["status"] = "PASS" if all(checks.values()) else "FAIL"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("risk_model", type=Path)
    report = {"status": "FAIL", "scope": "FPE risk provider and temporal checks"}
    try:
        verify(parser.parse_args().risk_model, report)
    except Exception as exc:  # noqa: BLE001 - CLI reports even import and reader errors as JSON, exit 1
        report["error"] = f"{type(exc).__name__}: {exc}"
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
